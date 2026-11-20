from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.recipes import PlanRequest
from app.main import create_app
from app.providers.base import Provider
from app.schemas.catalog import OfferInput, ProductInput
from app.services.recipe_translations import REVIEWED_STEPS
from app.services.recipes import Ingredient, demo_plan, per_ingredient_cost, quote_rows, total_quote
from app.services.translation import Translator


def test_cumulative_budget_selection_and_skip():
    initial = demo_plan(PlanRequest(budget=100, period="week"))
    assert initial["period"] == "week"
    meal = initial["recommendations"][0]
    remaining = demo_plan(PlanRequest(budget=100, period="week", accepted=[meal["id"]], skipped=["oats"]))
    assert remaining["spent"] == meal["price"]
    assert remaining["remaining"] == 100 - meal["price"]
    assert all(row["id"] not in [meal["id"], "oats"] and row["price"] <= remaining["remaining"]
               for row in remaining["recommendations"])
    assert all(amount is not None for amount in meal["nutrition"].values())


def test_quote_never_uses_loyalty_or_converts_mass_to_volume():
    product = ProductInput(external_id="1", name="Молоко", quantity=1000, unit="ml")
    ml = Ingredient(name="Молоко", amount=250, unit="ml")
    g = ml.model_copy(update={"unit": "g"})
    offer = OfferInput(channel="pickup", current=80, regular=100, price_type="loyalty", price_basis="pack")
    assert per_ingredient_cost(ml, product, offer) == Decimal("25")
    assert per_ingredient_cost(g, product, offer) is None
    assert per_ingredient_cost(ml, product, offer.model_copy(update={"regular": None})) is None
    assert per_ingredient_cost(ml, product, offer.model_copy(update={"available": False})) is None


def test_unknown_price_is_not_zero_and_blocks_quote():
    ingredient = Ingredient(name="Неизвестно", amount=200, sku="missing")
    quote = total_quote(quote_rows([ingredient], {}, "vkusvill"))
    assert quote["price"] is None and quote["nutrition"]["kcal"] is None


def test_clients_discover_store_settings_through_existing_retailers_route():
    class RegionalStore(Provider):
        id, name = "test-retailer", "Новая сеть"
        requires_store = True
        capabilities = frozenset({"search", "stores"})

    app = create_app()
    provider = RegionalStore()
    app.state.catalog = SimpleNamespace(providers={provider.id: provider})
    client = TestClient(app)
    retailer, = client.get("/api/v1/retailers").json()["items"]
    assert retailer["name"] == "Новая сеть" and retailer["pricing_enabled"]
    assert retailer["requires_store"] and retailer["channels"] == ["pickup", "delivery"]
    assert retailer["operations"] == {} and "status" in retailer
    response = client.post("/api/v1/plans/recommendations", json={"budget": "1000", "mode": "demo"})
    recipe = response.json()["recommendations"][0]
    assert recipe["instruction_steps"] == recipe["instructions"]
    assert recipe["nutrition_scope"] == "serving" and isinstance(recipe["nutrition"]["kcal"], str)


async def test_reviewed_recipe_keeps_localized_quantities_and_original_steps(tmp_path, monkeypatch):
    original = "Combine dry ingredients.\nMix to a dough."
    revision = sha256(" ".join(original.split()).encode()).hexdigest()
    steps = ["Смешайте сухие ингредиенты.", "Замесите тесто."]
    monkeypatch.setitem(REVIEWED_STEPS, ("themealdb", "53567"), (revision, steps))
    recipe = {
        "id": "53567", "source": "themealdb", "name": "Dominican Bakes",
        "instructions": original,
        "ingredients": [{"name": "Baking Powder", "quantity": "1 tablespoon"}],
    }
    result, = await Translator(tmp_path).recipes([recipe], detail=True)
    assert result["name"] == "Жареные лепёшки с Доминики"
    assert result["translation_status"] == "reviewed"
    assert result["instruction_steps"] == steps
    assert result["original_instruction_steps"] == original.splitlines()
    row, = result["ingredients"]
    assert row["name"] == "Разрыхлитель теста"
    assert row["quantity"] == "1 ст. л." and row["original_quantity"] == "1 tablespoon"
    changed, = await Translator(tmp_path).recipes([{**recipe, "instructions": "Knead by hand."}], detail=True)
    assert changed["instruction_steps"] == ["Knead by hand."]
    assert changed["translation_status"] == "original"

