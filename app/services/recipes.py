import asyncio
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, Field

from app.core.normalize import MONEY_STEP, name_key, scaled_nutrition
from app.schemas.catalog import Context, NutritionValues, ProductInput, Unit
from app.services.purchasing import pantry_stock, take_from_home
from app.services.ingredients import package_quantity
from app.services.recipe_nutrition import nutrition_for_item, summarize_nutrition


class Ingredient(BaseModel):
    name: str
    amount: Decimal = Field(gt=0, le=100000)
    unit: Unit = "g"
    sku: str | None = Field(default=None, max_length=80)
    expected_title: str | None = None
    part: Literal["yolk", "white"] | None = None


class Recipe(BaseModel):
    id: str
    name: str
    category: str
    minutes: int
    photo: int
    ingredients: list[Ingredient]
    instructions: list[str]


RECIPES = [
    Recipe(
        id="buckwheat", name="Гречка с курицей", category="Обед", minutes=25, photo=0,
        ingredients=[
            Ingredient(name="Куриное филе", amount=140),
            Ingredient(name="Зелёная гречка", amount=75),
            Ingredient(name="Морковь", amount=80),
        ],
        instructions=[
            "Промойте гречку, залейте водой в соотношении 1 к 2 и варите под крышкой 15–20 минут.",
            "Нарежьте филе и морковь. Потушите их под крышкой с небольшим количеством воды до готовности курицы.",
            "Подавайте курицу и морковь вместе с гречкой.",
        ],
    ),
    Recipe(
        id="oats", name="Овсянка с бананом и голубикой", category="Завтрак", minutes=15, photo=1,
        ingredients=[
            Ingredient(name="Овсяные хлопья", amount=65),
            Ingredient(name="Банан", amount=100),
            Ingredient(name="Голубика", amount=35),
        ],
        instructions=[
            "Варите хлопья в воде по инструкции на пачке, помешивая.",
            "Нарежьте банан и добавьте его в кашу вместе с голубикой.",
        ],
    ),
    Recipe(
        id="pasta", name="Паста с белой фасолью", category="Ужин", minutes=20, photo=2,
        ingredients=[
            Ingredient(name="Паста фузилли", amount=85),
            Ingredient(name="Томаты", amount=130),
            Ingredient(name="Белая фасоль", amount=110),
        ],
        instructions=[
            "Отварите пасту. Сохраните несколько ложек воды от варки.",
            "Потушите нарезанные томаты до мягкости, затем добавьте фасоль, пасту и немного воды от варки.",
        ],
    ),
    Recipe(
        id="stew", name="Картофельное рагу с нутом", category="Ужин", minutes=30, photo=3,
        ingredients=[
            Ingredient(name="Картофель", amount=220),
            Ingredient(name="Нут", amount=130),
            Ingredient(name="Морковь", amount=85),
        ],
        instructions=[
            "Нарежьте картофель и морковь кубиками. Залейте водой до половины овощей и тушите под крышкой.",
            "Когда картофель станет мягким, добавьте нут и прогрейте несколько минут.",
        ],
    ),
]

# Sample prices and nutrition are used only by the explicit demo mode.
# Values are price and (kcal, protein, fat, carbs) per 100 g.
DEMO = {
    "Куриное филе": ("43", (120, 22, 3, 0)),
    "Зелёная гречка": ("18", (345, 13, 3, 66)),
    "Морковь": ("6", (41, 1, 0.2, 9)),
    "Овсяные хлопья": ("16", (370, 13, 7, 62)),
    "Банан": ("13", (89, 1, 0.3, 23)),
    "Голубика": ("68", (57, 1, 0.3, 14)),
    "Паста фузилли": ("19", (359, 14, 2, 70)),
    "Томаты": ("21", (18, 1, 0.2, 4)),
    "Белая фасоль": ("25", (88, 6, 0.5, 15)),
    "Картофель": ("7", (77, 2, 0.1, 17)),
    "Нут": ("26", (126, 9, 2, 18)),
}


def sale_terms(item: Ingredient, product: ProductInput, offer, *, allow_unavailable=False):
    if offer.currency != "RUB" or (offer.available is False and not allow_unavailable):
        return None
    if offer.price_type == "loyalty":
        price = offer.regular
    else:
        price = offer.current
    if price is None:
        return None
    if offer.price_basis == "pack":
        divisor = package_quantity(product, item.unit)
    elif offer.price_basis == "pc" and item.unit == "pc":
        divisor = package_quantity(product, "pc") or 1
    else:
        divisor = {("kg", "g"): 1000, ("l", "ml"): 1000, ("pc", "pc"): 1}.get((offer.price_basis, item.unit))
    return (price, Decimal(divisor)) if divisor else None


def per_ingredient_cost(item: Ingredient, product: ProductInput, offer):
    terms = sale_terms(item, product, offer)
    return terms[0] * item.amount / terms[1] if terms else None


def quote_rows(ingredients, data, mode):
    rows = []
    for item in ingredients:
        row = item.model_dump(exclude={"expected_title"})
        if mode == "demo":
            cost, values = DEMO[item.name]
            base = NutritionValues(**{
                field: Decimal(str(value)) for field, value in zip(NutritionValues.model_fields, values)
            })
            rows.append({
                **row, "cost": Decimal(cost) * item.amount / 100, "source": "demo",
                "nutrition": scaled_nutrition(base, "100g", item.amount, item.unit),
            })
            continue
        entry = data.get(item.sku)
        if entry is None:
            rows.append({**row, "cost": None, "nutrition": None, "source": None})
            continue
        source, product = entry
        if item.expected_title and name_key(item.expected_title) not in name_key(product.name):
            rows.append({**row, "cost": None, "nutrition": None, "source": source, "title_mismatch": True})
            continue
        rows.append({**row, **priced_item(item, source, product)})
    return rows


def priced_item(item, source, product, *, allow_unavailable=False):
    offer = product.offers[0] if product.offers else None
    terms = sale_terms(item, product, offer, allow_unavailable=allow_unavailable) if offer else None
    return {
        "cost": terms[0] * item.amount / terms[1] if terms else None,
        "sale_price": terms[0] if terms else None,
        "sale_quantity": terms[1] if terms else None,
        "sale_unit": item.unit,
        **nutrition_for_item(item, product, source),
        "source": source, "sku": product.external_id,
        "product_name": product.name, "product_url": product.url,
        "fetched_at": offer.fetched_at if offer else product.fetched_at,
        "price_basis": offer.price_basis if offer else None,
        "available": offer.available if offer else None, "store_id": (offer.store_id or None) if offer else None,
        "channel": offer.channel if offer else None,
        "city": offer.city if offer else None,
    }


def total_quote(rows):
    def total(values, step):
        return sum(values).quantize(step, rounding=ROUND_HALF_UP) if values and all(value is not None for value in values) else None

    quote = total([row["cost"] for row in rows], MONEY_STEP)
    return {
        "price": quote, "currency": "RUB", "basis": "ingredients_used", **summarize_nutrition(rows),
        "ingredients": [
            {**row, "cost": row["cost"].quantize(MONEY_STEP, rounding=ROUND_HALF_UP) if row["cost"] is not None else None}
            for row in rows
        ],
    }


async def load_products(catalog, provider, ingredients, context: Context):
    if provider.blocked or "product" not in provider.capabilities:
        return {}, [{"status": "unavailable", "detail": provider.detail}]
    ids = list(dict.fromkeys(item.sku for item in ingredients if item.sku))
    outcomes = await asyncio.gather(*[
        catalog.request(provider, "product", provider.get_product(sku, context)) for sku in ids
    ])
    items = {sku: (provider.id, product) for sku, (product, _) in zip(ids, outcomes) if product}
    await catalog.import_batches([(provider.id, [product for _, product in items.values()])])
    errors = [
        {"sku": sku, **status} for sku, (product, status) in zip(ids, outcomes)
        if product is None and status["status"] != "available"
    ]
    return items, errors


def demo_plan(request):
    quotes = {}
    stock = pantry_stock(request.pantry)
    order = {key: index for index, key in enumerate(request.accepted)}
    for recipe in sorted(RECIPES, key=lambda recipe: order.get(recipe.id, len(order))):
        if recipe.id in request.skipped:
            continue
        rows = quote_rows(recipe.ingredients, {}, "demo")
        available = stock if recipe.id in order else stock.copy()
        for row in rows:
            home = take_from_home(available, row)
            needed = row["amount"] - home
            row.update(home_amount=home, needed_amount=needed, cost=row["cost"] * needed / row["amount"])
        quote = total_quote(rows)
        quotes[recipe.id] = {
            **recipe.model_dump(exclude={"ingredients"}), **quote, "instruction_steps": recipe.instructions,
            "nutrition_scope": "serving", "price_scope": "serving", "servings": 1,
        }
    return budget_result(request, quotes)


def budget_result(request, quotes, errors=(), sources=None):
    accepted = [quotes[key] for key in dict.fromkeys(request.accepted) if key in quotes]
    spent = None if len(accepted) < len(set(request.accepted)) or any(meal["price"] is None for meal in accepted) else sum(
        (meal["price"] for meal in accepted), start=Decimal(0),
    )
    remaining = request.budget - spent if spent is not None else None
    recommendations = [
        meal for key, meal in quotes.items()
        if key not in request.accepted and meal["price"] is not None and remaining is not None and meal["price"] <= remaining
    ]
    return {
        "mode": request.mode, "period": request.period, "budget": request.budget, "spent": spent,
        "remaining": remaining, "accepted": accepted, "recommendations": recommendations, "errors": errors,
        "stores": sources or {},
        "missing_prices": [meal["name"] for meal in quotes.values() if meal["price"] is None],
    }


