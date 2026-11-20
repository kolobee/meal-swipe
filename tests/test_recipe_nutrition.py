from decimal import Decimal

from app.schemas.catalog import NutritionInput, ProductInput
from app.services.recipe_nutrition import nutrition_for_item, summarize_nutrition
from app.services.recipes import Ingredient


def test_product_label_is_scaled_to_consumed_grams_and_precedes_reference():
    product = ProductInput(
        external_id="one", name="Мука пшеничная, 500 г", quantity=500, unit="g",
        nutrition=NutritionInput(basis="100g", confidence="label", kcal=310, protein=9, fat=2, carbs=63),
    )
    result = nutrition_for_item(Ingredient(name="мука", amount=75), product, "lenta")
    assert result["nutrition"].model_dump() == {
        "kcal": Decimal("232.5"), "protein": Decimal("6.75"), "fat": Decimal("1.5"), "carbs": Decimal("47.25"),
    }
    assert result["nutrition_estimated"] is False
    assert result["nutrition_sources"]["kcal"] == "lenta"
    assert result["nutrition_measures"]["lenta"]["amount"] == 75


def test_item_liquid_and_egg_count_have_declared_conversion_sources():
    eggs = ProductInput(external_id="egg", name="Яйцо куриное СО, 6 шт")
    result = nutrition_for_item(Ingredient(name="яйца", amount=2, unit="pc"), eggs, "vkusvill")
    assert result["nutrition_measures"]["usda_fdc"]["amount"] == 112
    assert result["nutrition"].kcal == Decimal("160.16")
    whites = nutrition_for_item(Ingredient(name="белки", amount=2, unit="pc", part="white"), eggs, "vkusvill")
    assert whites["nutrition"].fat < result["nutrition"].fat
    milk = ProductInput(external_id="milk", name="Молоко 3,2%, 1 л")
    result = nutrition_for_item(Ingredient(name="молоко", amount=300, unit="ml"), milk, "lenta")
    assert result["nutrition_estimated"] is True
    assert result["nutrition_measures"]["usda_fdc"]["amount"] == 305


def test_missing_portions_are_neither_guessed_nor_added_as_zero():
    name = Ingredient(name="сыр", amount=75, unit="g")
    unknown = nutrition_for_item(name, ProductInput(external_id="cheese", name="Сыр ореховый"), "lenta")
    assert unknown["nutrition"] is None
    flour = nutrition_for_item(
        name, ProductInput(external_id="flour", name="Мука пшеничная, 500 г"), "lenta",
    )
    total = summarize_nutrition([flour, unknown])
    assert total["nutrition"]["kcal"] is None
    assert total["partial_nutrition"]["kcal"] == 273
    assert total["nutrition_coverage"] == {"ingredients": 2, "fields": {key: 1 for key in total["nutrition"]}}
