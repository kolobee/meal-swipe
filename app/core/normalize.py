import re
import unicodedata
from decimal import Decimal, InvalidOperation
from html import unescape

from app.schemas.catalog import NutritionValues, Unit

UNITS = {
    "г": ("g", 1), "гр": ("g", 1), "g": ("g", 1), "кг": ("g", 1000), "kg": ("g", 1000),
    "мл": ("ml", 1), "ml": ("ml", 1), "cl": ("ml", 10), "л": ("ml", 1000), "l": ("ml", 1000),
    "шт": ("pc", 1), "pc": ("pc", 1),
}
NUMBER = r"\d+(?:[.,]\d+)?"
MONEY_STEP = Decimal("0.01")


def name_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    return " ".join(re.findall(r"[^\W_]+", normalized))


def text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", value)).split()) or None


def url(value: object) -> str | None:
    return value if isinstance(value, str) and value.startswith(("https://", "http://")) else None


def number(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    try:
        result = Decimal(str(value).replace(",", ".").strip())
    except InvalidOperation:
        return None
    return result if result.is_finite() and 0 <= result < 10000000 else None


def money(value: object) -> Decimal | None:
    if isinstance(value, str):
        value = re.sub(r"(?i)\s*(?:руб\.?|rub|₽)\s*$", "", value)
        value = re.sub(r"\s+", "", value)
    result = number(value)
    return result.quantize(MONEY_STEP) if result is not None else None


def gtin(value: object) -> str | None:
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9]{8}|[0-9]{12,14})", value):
        return None
    if not int(value):
        return None
    checksum = sum(int(digit) * (3 if i % 2 else 1) for i, digit in enumerate(reversed(value)))
    return value if checksum % 10 == 0 else None


def gtin_key(value: str) -> str:
    return value.zfill(14)


def quantity(value: object, unit: object) -> tuple[Decimal | None, Unit | None]:
    amount = number(value)
    normalized = UNITS.get(unit.casefold().strip().rstrip(".")) if isinstance(unit, str) else None
    if not amount or not normalized:
        return None, None
    unit, factor = normalized
    return amount * factor, unit


def pack_label(value: object) -> tuple[Decimal | None, Unit | None, int | None]:
    if not isinstance(value, str):
        return None, None, None
    units = "|".join(sorted(UNITS, key=len, reverse=True))
    value = value.strip().lower()
    multi = re.fullmatch(rf"([0-9]{{1,4}})\s*[xх×*]\s*({NUMBER})\s*({units})\.?", value)
    if multi:
        count = int(multi[1])
        amount, unit = quantity(multi[2], multi[3])
        if count and amount is not None:
            return amount * count, unit, count
    single = re.fullmatch(rf"({NUMBER})\s*({units})\.?", value)
    if single:
        amount, unit = quantity(single[1], single[2])
        return amount, unit, None
    return None, None, None


def scaled_nutrition(values: NutritionValues, basis: str, amount: Decimal | None, unit: str | None):
    if amount is None or unit is None or basis != f"100{unit}":
        return None
    return NutritionValues(**{
        field: val * amount / 100 if val is not None else None
        for field, val in values.model_dump(include=set(NutritionValues.model_fields)).items()
    })
