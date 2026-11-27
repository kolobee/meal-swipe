import asyncio
import re
from decimal import Decimal, ROUND_HALF_UP

from app.core.normalize import gtin, gtin_key, name_key, scaled_nutrition
from app.db.catalog import exact_pack, packaging_conflict
from app.schemas.catalog import Context, NutritionValues
from app.services.ingredients import BUTTER, EGGS, FLOUR, MILK, RULES, SALT, SUGAR, SUNFLOWER_OIL

FIELDS = tuple(NutritionValues.model_fields)
USDA = "usda_fdc"

# USDA FoodData Central SR Legacy amounts per 100 g of edible food.
# Table values apply only after matching the selected retail product and its form.
REFERENCE = {
    "flour": (169761, "364", "10.33", "0.98", "76.31"),
    "egg": (171287, "143", "12.56", "9.51", "0.72"),
    "egg_white": (172183, "52", "10.9", "0.17", "0.73"),
    "egg_yolk": (172184, "322", "15.86", "26.54", "3.59"),
    "oil": (171025, "884", "0", "100", "0"),
    "milk1": (170872, "42", "3.37", "0.97", "4.99"),
    "milk2": (171267, "50", "3.3", "1.98", "4.8"),
    "milk3": (172217, "61", "3.15", "3.27", "4.78"),
    "bread": (174924, "266", "8.85", "3.33", "49.42"),
    "banana": (173944, "89", "1.09", "0.33", "22.84"),
    "pecan": (170182, "691", "9.17", "71.97", "13.86"),
    "pecan_roasted": (170183, "710", "9.5", "74.27", "13.55"),
    "raspberry": (167755, "52", "1.2", "0.65", "11.94"),
    "sugar": (169655, "387", "0", "0", "99.98"),
    "butter": (173430, "717", "0.85", "81.11", "0.06"),
    "salt": (173468, "0", "0", "0", "0"),
    "potato": (170026, "77", "2.05", "0.09", "17.49"),
    "onion": (170000, "40", "1.1", "0.1", "9.34"),
    "carrot": (170393, "41", "0.93", "0.24", "9.58"),
    "garlic": (169230, "149", "6.36", "0.5", "33.06"),
    "short_grain_rice": (168931, "358", "6.5", "0.52", "79.15"),
    "long_grain_rice": (169756, "365", "7.13", "0.66", "79.95"),
    "blueberry": (171711, "57", "0.74", "0.33", "14.49"),
    "oats": (173904, "379", "13.15", "6.52", "67.7"),
    "cornstarch": (169698, "381", "0.26", "0.05", "91.27"),
}


OTHER_RULES = {
    "banana": "banana", "pecan nuts": "pecan", "raspberries": "raspberry", "blueberries": "blueberry",
    "potatoes": "potato", "onion": "onion", "carrots": "carrot", "garlic": "garlic",
}
EGG_MASSES = {"в": 63, "b": 63, "0": 56, "о": 56, "o": 56, "1": 50, "2": 44, "3": 38}
PERCENT = re.compile(r"(\d{1,2}(?:[.,]\d+)?)\s*%")
EGG_GRADE = re.compile(r"(?<!\w)[сдcd]\s*([0-3oоbв])(?!\w)")


def food_reference(title):
    normalized = name_key(title)
    words = normalized.split()

    def has_prefix(*prefixes):
        return any(word.startswith(prefixes) for word in words)

    if FLOUR.matches(title) and normalized.startswith("мука ") and not has_prefix("цельнозерн", "обойн", "обдир"):
        return "flour"
    if EGGS.matches(title) and normalized.startswith(("яйц", "куриное яйцо", "куриные яйца")) and not has_prefix("варен", "маринов", "копчен"):
        return "egg"
    if SUNFLOWER_OIL.matches(title) and normalized.startswith("масло ") and not has_prefix("смес", "купаж"):
        return "oil"
    if MILK.matches(title) and normalized.startswith("молоко ") and not has_prefix("напит", "сгущ", "высокобелк"):
        fat = PERCENT.search(title)
        if fat and not re.search(r"\d\s*[-–—]\s*\d", title.replace(",", ".")):
            rate = Decimal(fat[1].replace(",", "."))
            return next((key for maximum, key in ((Decimal("1.3"), "milk1"), (Decimal("2.5"), "milk2"),
                                                   (Decimal("3.5"), "milk3")) if Decimal("0.7") <= rate <= maximum), None)
    if normalized.startswith("хлеб ") and has_prefix("тостов", "бел", "пшенич") and not has_prefix(
        "ржан", "цельнозерн", "отруб", "семен", "многозерн", "безглют", "сухар",
    ):
        return "bread"
    if normalized.startswith("сахар ") and SUGAR.matches(title) and not has_prefix("аромат", "кокос"):
        return "sugar"
    if normalized.startswith("масло ") and BUTTER.matches(title):
        fat = PERCENT.search(title)
        if not fat or Decimal(fat[1].replace(",", ".")) >= Decimal(80):
            return "butter"
    if normalized.startswith("соль ") and SALT.matches(title) and not has_prefix("аромат", "приправ", "спец"):
        return "salt"
    if normalized.startswith("рис ") and has_prefix("круглозерн", "суши") and not has_prefix("бур", "черн", "варен"):
        return "short_grain_rice"
    if normalized.startswith("рис ") and has_prefix("длиннозерн") and not has_prefix("бур", "черн", "варен"):
        return "long_grain_rice"
    if RULES["porridge oats"].matches(title) and not has_prefix("быстр", "обжар"):
        return "oats"
    if RULES["cornstarch"].matches(title) and normalized.startswith("крахмал "):
        return "cornstarch"
    for name, reference in OTHER_RULES.items():
        rule = RULES[name]
        if normalized.startswith(rule.prefixes[0]) and rule.matches(title) and not has_prefix("готов", "маринов"):
            if reference == "pecan" and has_prefix("жарен", "обжар"):
                return "pecan_roasted"
            return reference
    if RULES["pecan nuts"].matches(title) and normalized.startswith(("орех пекан", "орехи пекан")):
        return "pecan_roasted" if has_prefix("жарен", "обжар") else "pecan"
    return None


def quantity_for_basis(item, product, reference, basis):
    basis_unit = basis.removeprefix("100")
    if item.unit == basis_unit:
        return item.amount, basis_unit, False
    if item.unit == "pc" and basis_unit == "g" and reference in ("egg", "egg_white", "egg_yolk"):
        grade = EGG_GRADE.search(product.name.lower())
        if grade:
            mass = Decimal(EGG_MASSES[grade[1]])
            if reference != "egg":
                mass *= Decimal(33 if reference == "egg_white" else 17) / 50
            return item.amount * mass, "g", True

    density_reference = None
    if reference in ("milk1", "milk2", "milk3"):
        density_reference = (Decimal(244), Decimal(240))
    if reference == "oil":
        density_reference = (Decimal("13.6"), Decimal(15))
    if density_reference:
        mass, volume = density_reference
        if (item.unit, basis_unit) == ("ml", "g"):
            return item.amount * mass / volume, "g", True
        if (item.unit, basis_unit) == ("g", "ml"):
            return item.amount * volume / mass, "ml", True
    return None, basis_unit, False


def nutrition_for_item(item, product, retailer, profiles=()):
    reference = food_reference(product.name)
    exact = product.nutrition
    if item.part:
        reference = "egg_" + item.part if reference == "egg" else None
        exact, profiles = None, ()
    values, estimated, measures, sources = {}, False, {}, {}
    for profile, basis, source, link in (
        (exact, exact.basis if exact else None, product.attributes.get("nutrition_source", retailer), None),
        *((profile, profile.basis, source, None) for source, profile in profiles),
        (
            NutritionValues(**dict(zip(FIELDS, map(Decimal, REFERENCE[reference][1:])))) if reference else None,
            "100g", USDA,
            f"https://fdc.nal.usda.gov/food-details/{REFERENCE[reference][0]}/nutrients" if reference else None,
        ),
    ):
        if not profile or not basis:
            continue
        amount, unit, approximated = quantity_for_basis(item, product, reference, basis)
        computed = scaled_nutrition(profile, basis, amount, unit)
        if computed is None:
            continue
        for field, value in computed.model_dump().items():
            if field not in values and value is not None:
                values[field] = value
                sources[field] = source
                measures[source] = {"amount": amount, "unit": unit, "reference_url": link}
                estimated |= approximated or source == USDA
    return {
        "nutrition": NutritionValues(**values) if values else None,
        "nutrition_estimated": estimated,
        "nutrition_sources": sources,
        "nutrition_measures": measures,
    }


def is_complete(profile):
    return profile is not None and all(getattr(profile, field) is not None for field in FIELDS)


async def load_nutrition_for_choices(catalog, choices, *, saved_only=False):
    pending = {
        (option["source"], option["sku"]): option
        for option in choices if option and not is_complete(option["_product"].nutrition)
    }
    profiles = await catalog.saved_product_nutrition(list(pending))
    if saved_only:
        return profiles
    need_api = [(key, option) for key, option in pending.items() if not any(
        is_complete(profile) for _, profile in profiles.get(key, ())
    )]
    barcode_jobs = {}
    detail_jobs = []
    off = catalog.providers.get("openfoodfacts")
    for (retailer, sku), option in need_api:
        product = option["_product"]
        if off and not off.blocked and (code := next((c for c in product.barcodes if gtin(c)), None)):
            barcode_jobs.setdefault(code, []).append((retailer, sku))
        provider = catalog.providers[retailer]
        if "nutrition" in provider.capabilities and "product" in provider.capabilities and len(detail_jobs) < 4:
            context = Context(store_id=option["store_id"], channel=option["channel"])
            detail_jobs.append(((retailer, sku), provider, context))

    barcode_keys = list(barcode_jobs)[:3]
    results = await asyncio.gather(
        *(catalog.request(provider, "recipe_nutrition", provider.get_product(key[1], context))
          for key, provider, context in detail_jobs),
        *(catalog.request(off, "recipe_nutrition_barcode", off.get_barcode(code, Context()))
          for code in barcode_keys),
    )
    updates = {}
    for ((retailer, sku), _, _), (detail, _) in zip(detail_jobs, results):
        key = (retailer, sku)
        if detail and detail.nutrition and detail.external_id == sku and not packaging_conflict(
            pending[key]["_product"], detail,
        ):
            profiles.setdefault(key, []).insert(0, (retailer, detail.nutrition))
            updates.setdefault(retailer, {})[sku] = detail.model_copy(update={"offers": []})
    for code, (detail, _) in zip(barcode_keys, results[len(detail_jobs):]):
        if not detail or not detail.nutrition or gtin_key(code) not in {gtin_key(c) for c in detail.barcodes if gtin(c)}:
            continue
        for key in barcode_jobs[code]:
            if exact_pack(pending[key]["_product"], detail):
                profiles.setdefault(key, []).append(("openfoodfacts", detail.nutrition))
                updates.setdefault("openfoodfacts", {})[detail.external_id] = detail
    if updates:
        await catalog.import_batches([(provider, list(items.values())) for provider, items in updates.items()])
    return profiles


def summarize_nutrition(rows):
    included = [row for row in rows if row.get("included", True)]
    known = {field: [] for field in FIELDS}
    for row in included:
        if nutrient := row.get("nutrition"):
            for field in FIELDS:
                value = getattr(nutrient, field)
                if value is not None:
                    known[field].append(value)
    total = len(included)
    coverage = {field: len(values) for field, values in known.items()}
    sums = {
        field: sum(values).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) if values else None
        for field, values in known.items()
    }
    return {
        "nutrition": {field: value if coverage[field] == total else None for field, value in sums.items()},
        "partial_nutrition": sums,
        "nutrition_coverage": {"ingredients": total, "fields": coverage},
        "nutrition_estimated": any(row.get("nutrition_estimated") for row in included),
    }
