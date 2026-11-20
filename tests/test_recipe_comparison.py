from decimal import Decimal

import pytest

from app.api.recipes import PlanRequest, StoreScope
from app.providers.base import Provider, ProviderError
from app.recipe_sources.base import RecipeBatch
from app.schemas.catalog import OfferInput, ProductInput, utcnow
from app.services.catalog import Catalog
from app.services.ingredients import FLOUR, MILK, RULES, parse_measure
from app.services.recipe_comparison import compare_recipes, discover_recipes, live_plan, prepare


class RecipeSource:
    id = "themealdb"

    def __init__(self, events, ingredients):
        self.events = events
        self.ingredients = ingredients

    async def lookup(self, recipe_id):
        self.events.append(("recipe", recipe_id))
        return {
            "id": recipe_id, "name": "Pancakes", "source": "themealdb", "instructions": "Mix ingredients.",
            "ingredients": [{"name": name, "quantity": measure} for name, measure in self.ingredients],
        }


class StoreProvider(Provider):
    capabilities = frozenset({"search"})

    def __init__(self, key, events, price, requires_store=False):
        super().__init__()
        self.id = self.name = key
        self.events = events
        self.price = price
        self.requires_store = requires_store

    async def search_products(self, query, context, limit):
        self.events.append((self.id, query, context.store_id, context.channel))
        if self.price is None:
            raise ProviderError("degraded", "Ошибка источника")
        offer = OfferInput(channel=context.channel, current=self.price, price_basis="pack")
        return [
            ProductInput(external_id="mix", name="Смесь для блинов с пшеничной мукой", quantity=1000, unit="g",
                         offers=[offer.model_copy(update={"current": Decimal(1)})]),
            ProductInput(external_id="flour", name="Мука пшеничная, 1 кг", quantity=1000, unit="g", offers=[offer]),
        ]


class RecordingCatalog(Catalog):
    async def import_batches(self, batches):
        self.batches = batches

    async def saved_ingredient_products(self, lookups):
        return {}

    async def saved_product_nutrition(self, keys):
        return {}


@pytest.mark.parametrize("lenta_price", [80, None])
async def test_recipe_is_loaded_then_ingredients_are_compared_across_stores(lenta_price):
    events = []
    mealdb = RecipeSource(events, [("Flour", "100g"), ("Flour", "50g"), ("Sugar", "to serve")])
    providers = {p.id: p for p in [
        StoreProvider("vkusvill", events, 100),
        StoreProvider("lenta", events, lenta_price, requires_store=True),
    ]}
    catalog = RecordingCatalog(providers, None, None)
    quotes, errors, stores = await compare_recipes(catalog, mealdb, ["52854"], StoreScope())
    assert events[0] == ("recipe", "52854")
    assert sorted(events[1:]) == [
        ("lenta", "мука пшеничная", "525", "pickup"), ("vkusvill", "мука пшеничная", None, "catalog"),
    ]

    dish = quotes["52854"]
    assert dish["source"] == "themealdb"
    assert dish["price"] == (Decimal(12) if lenta_price else Decimal(15))
    assert dish["purchase_cost"] == (Decimal(80) if lenta_price else Decimal(100))
    assert dish["store_totals"] == {"vkusvill": Decimal(15), "lenta": Decimal(12) if lenta_price else None}
    assert dish["ingredients"][-1]["included"] is False
    assert all(product.external_id == "flour" for _, products in catalog.batches for product in products)
    assert bool(errors) == (lenta_price is None)
    assert stores["lenta"]["status"] == ("available" if lenta_price else "degraded")


async def test_recipe_with_unmapped_ingredient_stays_unpriced():
    events = []
    mealdb = RecipeSource(events, [("Flour", "100g"), ("Seasoning Paste", "2 cloves")])
    provider = StoreProvider("vkusvill", events, 100)
    catalog = RecordingCatalog({provider.id: provider}, None, None)
    quotes, errors, _ = await compare_recipes(catalog, mealdb, ["52854"], StoreScope())
    dish = quotes["52854"]
    assert dish["price"] is None and not errors
    assert dish["ingredients"][1]["included"] is True
    assert dish["ingredients"][1]["offers"] == []


async def test_frying_oil_counts_for_checkout_and_not_for_calculated_nutrition():
    class FriedRecipe(RecipeSource):
        async def lookup(self, recipe_id):
            return {**await super().lookup(recipe_id), "instructions": "Deep fry in a saucepan."}

    class FryingStore(StoreProvider):
        async def search_products(self, query, context, limit):
            if query == "масло подсолнечное":
                return [ProductInput(
                    external_id="oil", name="Масло подсолнечное, 1 л", quantity=1000, unit="ml",
                    offers=[OfferInput(channel=context.channel, current=100, price_basis="pack")],
                )]
            return await super().search_products(query, context, limit)

    events = []
    source = FriedRecipe(events, [("Flour", "100g"), ("Vegetable Oil", "2 cups")])
    store = FryingStore("another-store", events, 70, requires_store=True)
    excluded = FryingStore("excluded-store", events, 50)
    catalog = RecordingCatalog({provider.id: provider for provider in (store, excluded)}, None, None)
    scope = StoreScope(retailers=[store.id], store_ids={store.id: "a-1"})
    quotes, errors, stores = await compare_recipes(catalog, source, ["meal"], scope)
    quote = quotes["meal"]
    oil = quote["ingredients"][1]
    assert not errors and list(stores) == [store.id]
    assert ("another-store", "мука пшеничная", "a-1", "pickup") in events
    assert quote["purchase_cost"] == 170 and quote["used_cost"] is None
    assert oil["usage"] == "frying_oil" and oil["amount"] == 480
    assert oil["purchase_cost"] == 100 and oil["cost"] is None and oil["nutrition"] is None
    assert quote["nutrition"]["kcal"] is None and quote["partial_nutrition"]["kcal"] == 364
    assert quote["nutrition_notes"] == ["frying_oil_absorption_unknown"]
    assert not prepare({
        "instructions": "Add oil to the dough. Deep fry separately.",
        "ingredients": [{"name": "Vegetable Oil", "quantity": "1 tablespoon"}],
    })[0].frying_oil


def test_measures_need_explicit_units_and_counts():
    assert parse_measure("2 1/2 cups", MILK) == (600, "ml", False)
    assert parse_measure("1½ kg", FLOUR) == (1500, "g", False)
    assert parse_measure("1/0 cup", MILK) is None
    assert parse_measure("1 cup", FLOUR) == (120, "g", True)
    assert parse_measure("1 cup", RULES["bread"]) is None
    assert parse_measure("2 large", RULES["eggs"]) == (2, "pc", False)
    assert parse_measure("2", RULES["bread"]) == (60, "g", True)


async def test_budget_uses_purchase_and_counts_shared_pack_once():
    events = []
    mealdb = RecipeSource(events, [("Flour", "100g")])
    store = StoreProvider("lenta", events, 80, requires_store=True)
    catalog = RecordingCatalog({store.id: store}, None, None)
    options = {"mode": "catalog", "recipe_ids": ["52854", "53076"]}
    low = await live_plan(catalog, mealdb, PlanRequest(budget=50, **options))
    assert low["recommendations"] == []
    plan = await live_plan(catalog, mealdb, PlanRequest(budget=80, accepted=["52854"], **options))
    assert plan["spent"] == 80 and plan["used_cost"] == 8 and plan["remaining"] == 0
    assert plan["recommendations"][0]["incremental_purchase_cost"] == 0
    both = await live_plan(catalog, mealdb, PlanRequest(budget=80, accepted=["52854", "53076"], **options))
    assert both["spent"] == 80 and both["used_cost"] == 16


async def test_saved_quote_marks_timestamp_without_importing_it_again():
    events = []
    stamp = utcnow()
    cached = ProductInput(
        external_id="saved", name="Мука пшеничная, 1 кг", quantity=1000, unit="g",
        offers=[OfferInput(store_id="525", channel="pickup", current=80, price_basis="pack", fetched_at=stamp)],
    )

    class CachedCatalog(RecordingCatalog):
        async def saved_ingredient_products(self, lookups):
            assert [(retailer, ctx.store_id, ctx.channel) for retailer, ctx, _ in lookups] == [("lenta", "525", "pickup")]
            return {("lenta", "мука пшеничная"): [cached]}

    catalog = CachedCatalog({"lenta": StoreProvider("lenta", events, None, requires_store=True)}, None, None)
    recipes, _, _ = await compare_recipes(catalog, RecipeSource(events, [("Flour", "100g")]), ["52854"], StoreScope())
    quote = recipes["52854"]
    row = quote["ingredients"][0]
    assert quote["stale"] is True and quote["purchase_cost"] == 80
    assert row["stale"] is True and row["fetched_at"] == stamp
    assert catalog.batches == []


async def test_recommendations_continue_after_the_first_batch_for_another_source():
    class Collection:
        async def discover(self, cursor):
            ids = range(12) if cursor is None else (0, 12, 13)
            items = [
                {"id": f"dish-{number}", "name": f"Dish {number}",
                 "ingredients": [{"name": "Flour", "quantity": "100g"}]}
                for number in ids
            ]
            return RecipeBatch(items, "second" if cursor is None else None)

    initial, cursor = await discover_recipes(Collection(), set())
    assert len(initial) == 8
    assert cursor.offset == 8 and cursor.token is None
    after, cursor = await discover_recipes(Collection(), set(initial), cursor)
    assert set(after) == {f"dish-{number}" for number in range(8, 12)}
    assert cursor.token == "second"
    last, cursor = await discover_recipes(Collection(), set(after) | set(initial), cursor)
    assert set(last) == {"dish-12", "dish-13"}
    assert cursor is None
