import re
from dataclasses import dataclass
from decimal import Decimal

from app.core.normalize import name_key, pack_label
from app.schemas.catalog import Unit


@dataclass(frozen=True)
class IngredientRule:
    query: str
    prefixes: tuple[str, ...]
    exclude: tuple[str, ...] = ()
    count_weight: int | None = None
    liquid: bool = False
    sold_by_piece: bool = False
    grams_per_cup: int | None = None
    grams_per_tablespoon: int | None = None
    require_head: bool = False

    def matches(self, title):
        words = name_key(title).split()
        if self.require_head and (not words or not words[0].startswith(self.prefixes)):
            return False
        return all(any(word.startswith(prefix) for word in words) for prefix in self.prefixes) and not any(
            word.startswith(self.exclude) for word in words
        )


EGGS = IngredientRule("яйца куриные", ("яйц", "курин"), ("перепел", "меланж", "порош"), sold_by_piece=True)
MILK = IngredientRule(
    "молоко", ("молок",), ("сгущ", "соев", "овсян", "кокос", "коз", "сух", "шоколад", "клубник"), liquid=True,
)
FLOUR = IngredientRule(
    "мука пшеничная", ("мук", "пшенич"), ("блин", "смес", "темпур", "самоподним"),
    grams_per_cup=120, grams_per_tablespoon=8,
)
SUNFLOWER_OIL = IngredientRule("масло подсолнечное", ("масл", "подсолнеч"), ("спрей",), liquid=True)
BUTTER = IngredientRule(
    "масло сливочное", ("масл", "сливоч"), ("спред", "шоколад", "топлен"),
    grams_per_cup=227, grams_per_tablespoon=14,
)
POTATOES = IngredientRule("картофель", ("картоф",), ("чипс", "фри", "пюре", "крахмал", "суш", "заморож"), count_weight=160)
SOUR_CREAM = IngredientRule("сметана 20%", ("сметан",), ("соус", "сметанн", "десерт"))
SUGAR = IngredientRule(
    "сахар белый", ("сахар",), ("ваниль", "тростник", "пудр", "заменител"), grams_per_cup=198, grams_per_tablespoon=12,
)
ONION = IngredientRule("лук репчатый", ("лук", "репчат"), ("маринов", "суш"), count_weight=100)
GARLIC = IngredientRule("чеснок", ("чеснок",), ("суш", "маринов"), count_weight=4)
SALT = IngredientRule("соль поваренная", ("соль",), ("нитрит", "снижен", "ванн"), grams_per_tablespoon=18)
RULES = {
    "flour": FLOUR, "plain flour": FLOUR, "all purpose flour": FLOUR,
    "eggs": EGGS, "egg": EGGS, "egg yolks": EGGS, "egg yolk": EGGS, "egg whites": EGGS, "egg white": EGGS,
    "milk": MILK,
    "whole milk": IngredientRule("молоко 3.2%", ("молок",), MILK.exclude, liquid=True),
    "sunflower oil": SUNFLOWER_OIL, "oil": SUNFLOWER_OIL,
    "vegetable oil": SUNFLOWER_OIL,
    "olive oil": IngredientRule("масло оливковое", ("масл", "оливков"), ("спрей", "подсолнеч"), liquid=True),
    "butter": BUTTER, "melted butter": BUTTER,
    "unsalted butter": BUTTER,
    "banana": IngredientRule("банан", ("банан",), ("чипс", "суш", "пюре", "батон", "молок", "коктейл", "шоколад", "глазур", "вялен"), count_weight=120, require_head=True),
    "pecan nuts": IngredientRule("пекан", ("пекан",), ("шоколад", "торт", "смес", "карамел")),
    "rice": IngredientRule("рис", ("рис",), ("мук", "молок", "хлоп", "лапш", "чипс"), grams_per_cup=185),
    "sushi rice": IngredientRule("рис для суши", ("рис",), ("мук", "молок", "хлоп", "лапш", "чипс")),
    "bread": IngredientRule("хлеб тостовый", ("хлеб",), ("хлебц", "сухар", "смес"), count_weight=30),
    "potato": POTATOES, "potatoes": POTATOES,
    "full fat sour cream": SOUR_CREAM, "sour cream": SOUR_CREAM,
    "sugar": SUGAR, "caster sugar": SUGAR, "granulated sugar": SUGAR,
    "salt": SALT, "sea salt": SALT,
    "onion": ONION, "onions": ONION,
    "garlic": GARLIC, "garlic clove": GARLIC,
    "tomato": IngredientRule("томаты", ("томат",), ("паст", "соус", "сок", "суш", "кетчуп", "маринов", "салат", "резан"), count_weight=120, require_head=True),
    "vine tomatoes": IngredientRule("томаты на ветке", ("томат", "ветк"), ("суш", "паст", "соус"), count_weight=90),
    "baguette": IngredientRule("багет", ("багет",), ("сухар", "чипс", "сэндвич"), sold_by_piece=True),
    "parsley": IngredientRule("петрушка свежая", ("петруш",), ("суш", "семен")),
    "carrots": IngredientRule("морковь", ("морков",), ("сок", "корей", "готов", "суш"), count_weight=70),
    "raspberries": IngredientRule("малина", ("малин",), ("джем", "варень", "сок", "йогурт", "пюре")),
    "blueberries": IngredientRule("голубика", ("голубик",), ("джем", "варень", "йогурт", "пюре")),
    "baking powder": IngredientRule("разрыхлитель теста", ("разрыхлит",), ("мук", "смес"), grams_per_tablespoon=12),
    "cornmeal": IngredientRule("мука кукурузная", ("мук", "кукуруз"), ("смес", "паниров"), grams_per_cup=138),
    "white cornmeal": IngredientRule("белая кукурузная мука", ("мук", "кукуруз", "бел"), ("смес",), grams_per_cup=138),
    "instant yeast": IngredientRule("дрожжи сухие", ("дрожж", "сух"), ("пивн", "пищев"), grams_per_tablespoon=9),
    "cream cheese": IngredientRule("сыр сливочный творожный", ("сыр", "творож"), ("плавлен", "шоколад", "зелень")),
    "lemon juice": IngredientRule("сок лимонный", ("сок", "лимон"), ("нектар", "напит"), liquid=True),
    "chicken breasts": IngredientRule(
        "филе грудки курицы", ("филе", "грудк"), ("индей", "копч", "варен", "маринов", "нарезк"), count_weight=170,
    ),
    "porridge oats": IngredientRule("хлопья овсяные", ("хлоп", "овсян"), ("смес", "шоколад", "яблок", "мюсли")),
    "cornstarch": IngredientRule("крахмал кукурузный", ("крахмал", "кукуруз"), (), grams_per_tablespoon=8),
    "bicarbonate of soda": IngredientRule("сода пищевая", ("сод", "пищев"), ("кальцинир",), grams_per_tablespoon=14),
}
RULES["tomatoes"] = RULES["tomato"]
RULES["помидор"] = RULES["помидоры"] = RULES["tomato"]
RULES["бананы"] = RULES["banana"]
RULES.update({name_key(rule.query): rule for rule in list(RULES.values())})
WATER = {"water", "warm water", "cold water", "hot water", "boiling water", "вода", "кипяток"}
PANTRY = {
    "water", "salt", "sea salt", "pepper", "black pepper", "ground cinnamon", "cinnamon",
    "baking powder", "vanilla extract", "vanilla", "bay leaf",
}
COUNT_WORDS = re.compile(r"(?:(?:large|medium|small|cloves?|sliced|finely|chopped|diced|peeled|crushed|beaten) *)*")
FRACTIONS = str.maketrans({"¼": " 1/4", "½": " 1/2", "¾": " 3/4", "⅓": " 1/3", "⅔": " 2/3", "⁄": "/"})
METRIC = {
    "g": ("g", 1), "gram": ("g", 1), "grams": ("g", 1), "kg": ("g", 1000),
    "ml": ("ml", 1), "l": ("ml", 1000), "litre": ("ml", 1000), "litres": ("ml", 1000),
    "oz": ("g", "28.3495"), "ounce": ("g", "28.3495"), "ounces": ("g", "28.3495"),
    "lb": ("g", "453.592"), "lbs": ("g", "453.592"), "pound": ("g", "453.592"),
}
SPOONS = {
    "tsp": 5, "teaspoon": 5, "teaspoons": 5, "tablespoon": 15, "tablespoons": 15,
    "tbs": 15, "tbsp": 15, "tbls": 15, "tblsp": 15, "cup": 240, "cups": 240,
}


def parse_measure(value: str, rule: IngredientRule) -> tuple[Decimal, Unit, bool] | None:
    """Return amount, unit and whether a counted ingredient uses estimated mass."""
    if len(value) > 80:
        return None
    normalized = " ".join(value.casefold().translate(FRACTIONS).split()).replace(",", ".")
    match = re.fullmatch(r"(?:(\d+(?:\.\d+)?)\s+)?(\d+/\d+|\d+(?:\.\d+)?)\s*([a-z ]*)", normalized)
    if not match:
        return None
    whole, quantity, suffix = match.groups()
    amount = Decimal(whole or 0)
    if "/" in quantity:
        numerator, denominator = map(int, quantity.split("/"))
        if not denominator:
            return None
        amount += Decimal(numerator) / denominator
    elif whole:
        return None
    else:
        amount = Decimal(quantity)
    if not 0 < amount <= 100000:
        return None
    if suffix in METRIC:
        unit, multiplier = METRIC[suffix]
        converted = amount * Decimal(multiplier)
        return (converted, unit, False) if converted <= 100000 else None
    if rule.liquid and suffix in SPOONS:
        converted = amount * SPOONS[suffix]
        return (converted, "ml", False) if converted <= 100000 else None
    if suffix in ("cup", "cups") and rule.grams_per_cup:
        converted = amount * rule.grams_per_cup
        return (converted, "g", True) if converted <= 100000 else None
    if suffix in SPOONS and suffix not in ("cup", "cups") and rule.grams_per_tablespoon:
        converted = amount * SPOONS[suffix] * rule.grams_per_tablespoon / 15
        return (converted, "g", True) if converted <= 100000 else None
    if COUNT_WORDS.fullmatch(suffix):
        if rule.sold_by_piece:
            return amount, "pc", False
        if rule.count_weight:
            converted = amount * rule.count_weight
            return (converted, "g", True) if converted <= 100000 else None
    return None


def package_quantity(product, expected_unit):
    if product.unit == expected_unit and product.quantity:
        return product.quantity
    # A title can explicitly list the count or volume alongside a different source field.
    match = re.search(r"(?<![0-9.,])(\d+(?:[.,]\d+)?\s*(?:шт|мл|л|кг|г))\.?\s*$", product.name, re.I)
    if not match:
        return None
    amount, unit, _ = pack_label(match[1])
    return amount if unit == expected_unit else None
