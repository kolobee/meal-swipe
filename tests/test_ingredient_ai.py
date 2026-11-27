from decimal import Decimal
import json

import httpx
import pytest

from app.schemas.catalog import ProductInput, OfferInput, NutritionInput
from app.services.ingredient_ai import AnalysisLine, IngredientAnalyzer, infer
from app.services.purchasing import allocate
from app.services.recipe_comparison import prepare, recipe_rows, recipe_quote


def analyze(query, role="ingredient", **values):
    data = dict(index=0, query=query, searchable=True, note="", role=role, amount=120,
                unit="g", rub_per_100=15, kcal=89, fat=0.3, protein=1.1, carbs=23)
    return AnalysisLine.model_validate(data | values)


def test_ai_price_fills_only_missing_amount_and_keeps_nutrition_for_full_recipe():
    recipe = {"instructions": "Fry bananas", "ingredients": [{"name": "Fried bananas", "quantity": "2"}]}
    profile = analyze("банан", note="Обжарить перед подачей.")
    lines = prepare(recipe, [profile])
    assert lines[0].rule.matches("Бананы спелые") and not lines[0].rule.matches("Чипсы банановые")
    assert not lines[0].rule.matches("Банан в шоколаде")
    assert not lines[0].rule.matches("Конфеты со вкусом банана")
    rows = recipe_rows(lines, {}, {("банан", "g"): {"rate": Decimal(12), "price_samples": 3,
                                                "nutrition": {}, "nutrition_samples": 0}})
    choice = allocate(rows, pantry={("банан", "g"): 40})
    card = recipe_quote(recipe, rows, [], choice, {})
    assert card["incremental_purchase_cost"] == 24 and card["used_cost"] == Decimal("28.80")
    banana, = card["ingredients"]
    assert banana["estimate_source"] == "catalog_average" and banana["estimate_samples"] == 3
    assert card["price_estimated"] and card["nutrition_estimated"]
    assert card["nutrition"]["kcal"] == Decimal("213.6")
    assert banana["nutrition_sources"]["kcal"] == "local_model"


def test_minor_salt_and_frying_oil_are_handled_separately():
    recipe = {"instructions": "Deep fry in hot oil.", "ingredients": [
        {"name": "Salt", "quantity": "Pinch"}, {"name": "Vegetable oil", "quantity": "500 ml"}]}
    profiles = [analyze("соль", "minor"), analyze("масло подсолнечное", "frying_oil", unit="ml")]
    rows = recipe_rows(prepare(recipe, profiles), {})
    card = recipe_quote(recipe, rows, [], allocate(rows), {})
    assert not card["ingredients"][0]["included"]
    assert card["purchase_cost"] == 75 and card["used_cost"] is None
    assert card["nutrition"]["kcal"] is None
    assert card["nutrition_notes"] == ["frying_oil_absorption_unknown"]


def test_no_guessed_serving_for_ambiguous_sauce():
    recipe = {"instructions": "", "ingredients": [{"name": "Pico de Gallo Sauce", "quantity": "1"}]}
    rows = recipe_rows(prepare(recipe, [analyze("соус пико де галло")]), {})
    assert rows[0]["amount"] is None and rows[0]["reason"] == "unsupported_measure"
    assert "estimate_per_unit" not in rows[0]

def test_label_and_observed_price_win_even_if_model_disagrees():
    recipe = {"instructions": "", "ingredients": [{"name": "Black Beans", "quantity": "100 g"}]}
    profile = analyze("фасоль черная", rub_per_100=999, kcal=120, protein=9, fat=1, carbs=18)
    product = ProductInput(external_id="beans", name="Фасоль черная", quantity=400, unit="g",
                           offers=[OfferInput(current=80, price_basis="pack", channel="catalog")],
                           nutrition=NutritionInput(basis="100g", confidence="label", protein=7))
    rows = recipe_rows(prepare(recipe, [profile]), {"фасоль черная": {"lenta": ([product], [])}})
    card = recipe_quote(recipe, rows, ["lenta"], allocate(rows), {})
    row, = card["ingredients"]
    assert card["purchase_cost"] == 80 and not card["price_estimated"]
    assert row["nutrition"].protein == 7 and row["nutrition_sources"]["protein"] == "lenta"
    assert row["nutrition"].kcal == 120 and row["nutrition_sources"]["kcal"] == "local_model"


async def test_model_output_is_bound_to_original_ingredients_even_when_reordered():
    def handler(request):
        schema = json.loads(request.content)["response_format"]["json_schema"]["schema"]
        banana, salt = schema["required"]
        assert banana.startswith("Fried bananas |") and salt.startswith("Salt |")
        response = {salt: analyze("соль", role="minor").model_dump(exclude={"index"}),
                    banana: analyze("банан").model_dump(exclude={"index"})}
        response[salt]["rub_per_100"] = 0
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(response)}}]})

    recipe = {"name": "Test", "ingredients": [{"name": "Fried bananas", "quantity": "1"},
                                               {"name": "Salt", "quantity": "pinch"}]}
    async with httpx.AsyncClient(base_url="http://model", transport=httpx.MockTransport(handler)) as client:
        first, second = await infer(client, "test", recipe)
    assert first["query"] == "банан" and second["query"] == "соль"
    assert second["rub_per_100"] is None


def test_piece_count_cannot_be_copied_as_a_weight_for_filled_arepas():
    recipe = {"ingredients": [{"name": "Stuffed arepas", "quantity": "2"}]}
    rows = recipe_rows(prepare(recipe, [analyze("арепа с сыром", amount=2)]), {})
    assert rows[0]["amount"] is None and rows[0]["reason"] == "unsupported_measure"


async def test_model_release_retries_until_router_confirms_shutdown():
    state = "sleeping"
    attempts = []

    def router(request):
        if request.method == "GET" and request.url.path == "/models":
            return httpx.Response(200, json={"data": [{"id": "test", "status": {"value": state}}]})
        assert request.method == "POST" and request.url.path == "/models/unload"
        attempts.append(json.loads(request.content))
        return httpx.Response(503 if len(attempts) == 1 else 200, json={"success": True})

    async with httpx.AsyncClient(base_url="http://router", transport=httpx.MockTransport(router)) as client:
        analyzer = IngredientAnalyzer(None, client, "test", manage_lifecycle=True)
        with pytest.raises(httpx.HTTPStatusError):
            await analyzer.release_model()
        assert analyzer.release_pending
        await analyzer.release_model()
        assert not analyzer.release_pending
        assert attempts == [{"model": "test"}, {"model": "test"}]
        state = "unloaded"
        restarted = IngredientAnalyzer(None, client, "test", manage_lifecycle=True)
        await restarted.release_model()
        assert not restarted.release_pending and len(attempts) == 2
