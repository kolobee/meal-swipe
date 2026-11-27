import asyncio
import re
from dataclasses import dataclass
from decimal import Decimal

from app.core.normalize import name_key
from app.providers.base import ProviderError
from app.recipe_sources.base import RecommendationCursor
from app.recipe_sources.stored import StoredRecipes
from app.schemas.catalog import Context, NutritionValues
from app.services.ingredient_ai import AnalysisLine, catalog_references, grocery_rule, is_plantain
from app.services.ingredients import PANTRY, RULES, WATER, IngredientRule, parse_measure
from app.services.purchasing import allocate, pantry_stock, rubles
from app.services.recipe_nutrition import load_nutrition_for_choices, nutrition_for_item, summarize_nutrition
from app.services.recipes import Ingredient, priced_item, sale_terms

DECK_SIZE = 8
SOURCE_PAGES_PER_REQUEST = 2
EGG_PARTS = {"egg yolks": "yolk", "egg yolk": "yolk", "egg whites": "white", "egg white": "white"}
DEEP_FRY = re.compile(r"\bdeep[ -]fr(?:y|ied|ying)\b|фритюр", re.I)
FOR_FRYING = re.compile(r"\b(?:for (?:deep[ -])?frying|to (?:deep[ -])?fry)\b|для (?:жарки|фритюра)", re.I)


@dataclass(frozen=True)
class RecipeLine:
    name: str
    quantity: str | None
    rule: IngredientRule | None
    amount: Ingredient | None
    included: bool
    estimated: bool
    frying_oil: bool
    profile: AnalysisLine | None = None


def prepare(recipe, profiles=()):
    lines = []
    deep_fried = bool(DEEP_FRY.search(recipe.get("instructions") or ""))
    for index, row in enumerate(recipe["ingredients"]):
        profile = profiles[index] if len(profiles) == len(recipe["ingredients"]) else None
        name, quantity = row["name"], row["quantity"]
        key = name_key(name)
        measure = (quantity or "").lower()
        plain_name = FOR_FRYING.split(key, maxsplit=1)[0].strip()
        if profile and is_plantain(recipe, name):
            profile = profile.model_copy(update={"query": "плантан", "searchable": True,
                "note": "В инструкции указан плантан — кулинарный банан."})
        rule = RULES.get(plain_name) or (grocery_rule(profile) if profile else None)
        if key in {"shredded meat", "ground meat", "minced meat"} and not re.search(
            r"\b(beef|pork|chicken|lamb|turkey)\b", recipe.get("instructions") or "", re.I
        ):
            rule = None
        included = key not in WATER and measure not in ("to serve", "to garnish", "garnish")
        plain_measure = FOR_FRYING.split(measure, maxsplit=1)[0].strip(" ,(")
        parsed = parse_measure(plain_measure, rule) if included and rule else None
        if key in PANTRY and not parsed and not re.search(r"\d\s*[a-z]", measure):
            included = False
        trace_seasoning = key in PANTRY or re.fullmatch(r"(?:ground |black |white )?(?:pepper|spices?|seasoning)", key)
        if profile and profile.role == "minor" and trace_seasoning:
            if (parsed and parsed[0] <= 2) or (not parsed and not re.search(r"\d", measure)):
                included = False
        if profile and included and not parsed:
            # Prefer explicit quantities even when the item is too vague for an SKU match.
            measure_rule = rule or IngredientRule(profile.query, (profile.query,), liquid=profile.unit == "ml")
            parsed = parse_measure(plain_measure, measure_rule)
            ambiguous_sauce = "sauce" in key and re.fullmatch(r"\s*\d+\s*", measure)
            bare_count = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", measure)
            copied_count = bare_count and profile.amount and Decimal(str(profile.amount)) <= Decimal(bare_count[1])
            if (not parsed and not ambiguous_sauce and not copied_count and profile.amount
                    and re.search(r"[0-9¼½¾⅓⅔]", measure)):
                parsed = (Decimal(str(profile.amount)), profile.unit, True)
        part = EGG_PARTS.get(key)
        ingredient = Ingredient(name=rule.query if rule else name, amount=parsed[0], unit=parsed[1], part=part) if parsed else None
        is_oil = any(part in plain_name.split() for part in ("oil", "масло")) and bool(rule and rule.liquid)
        frying_oil = row.get("usage") == "frying_oil" or bool(is_oil and (
            FOR_FRYING.search(f"{key} {measure}") or (deep_fried and parsed and parsed[0] >= 200)
        ))
        if profile and profile.role == "frying_oil" and re.search(r"oil|масло|жир", key + " " + profile.query):
            frying_oil = True
        lines.append(RecipeLine(name, quantity, rule, ingredient, included, bool(parsed and parsed[2]), frying_oil, profile))
    return lines


async def search_stores(catalog, lines, request):
    eligible = {}
    statuses = {}
    for provider in catalog.providers.values():
        if not provider.is_store or (request.retailers and provider.id not in request.retailers):
            continue
        if provider.blocked or "search" not in provider.capabilities:
            statuses[provider.id] = {"status": "unavailable", "name": provider.name, "detail": provider.detail}
            continue
        store_id = request.store_ids.get(provider.id)
        if provider.requires_store and not store_id:
            statuses[provider.id] = {"status": "unavailable", "name": provider.name, "detail": "Укажите магазин для этой сети"}
            continue
        channel = provider.price_channel(request.channel) if store_id else "catalog"
        context = Context(store_id=store_id, channel=channel)
        eligible[provider.id] = (provider, context)
        statuses[provider.id] = {"status": "available", "store_id": store_id, "name": provider.name, "channel": channel}

    async def find(provider, term, context):
        return await catalog.request(provider, "ingredient_search", provider.search_products(term, context, 8))

    requirements = {}
    for line in lines:
        if line.included and line.amount and line.rule:
            requirements.setdefault(line.rule.query, []).append(line)
    terms = list(requirements)
    search = [(key, term) for key in eligible for term in terms]
    if getattr(request, "saved_prices", False):
        lookups = [(key, eligible[key][1], requirements[term][0].rule) for key, term in search]
        saved = await catalog.saved_ingredient_products(lookups)
        offers = {term: {key: ([], saved.get((key, term), [])) for key in eligible} for term in terms}
        return offers, statuses, []
    results = await asyncio.gather(*(find(eligible[key][0], term, eligible[key][1]) for key, term in search))
    by_term = {}
    errors = []
    lookups = []
    fresh_batches = {}
    for (retailer, term), (products, status) in zip(search, results):
        if status["status"] != "available":
            statuses[retailer]["status"] = "degraded"
            errors.append({"retailer": retailer, "ingredient": term, **status})
        lines = requirements[term]
        rule = lines[0].rule
        fresh = [product for product in products or [] if rule.matches(product.name)]
        by_term.setdefault(term, {})[retailer] = (fresh, [])
        if fresh:
            fresh_batches.setdefault(retailer, {}).update((product.external_id, product) for product in fresh)
        if any(not any(product.attributes.get("in_stock") is not False and product.offers and sale_terms(line.amount, product, product.offers[0]) for product in fresh)
               for line in lines):
            lookups.append((retailer, eligible[retailer][1], rule))
    saved = await catalog.saved_ingredient_products(lookups)
    for (retailer, term), products in saved.items():
        fresh, _ = by_term[term][retailer]
        by_term[term][retailer] = (fresh, products)
    await catalog.import_batches([(retailer, list(products.values())) for retailer, products in fresh_batches.items()])
    return by_term, statuses, errors


def options_for(line, offers):
    if line.amount is None or line.rule is None:
        return []
    choices = []
    candidates_by_store = offers.get(line.rule.query, {})
    for retailer, (fresh, saved) in candidates_by_store.items():
        matched = [priced_item(line.amount, retailer, product) for product in fresh]
        current = [row for row, product in zip(matched, fresh) if row["cost"] is not None
                   and product.attributes.get("in_stock") is not False]
        if current:
            selected_products = {product.external_id: product for product in fresh}
            choices.extend({**row, "stale": False, "_product": selected_products[row["sku"]]} for row in current)
            continue
        unavailable = {
            product.external_id for product in fresh if product.attributes.get("in_stock") is False or
            (product.offers and product.offers[0].available is False)
        }
        historical = {}
        for product in [*saved, *fresh]:
            row = priced_item(line.amount, retailer, product, allow_unavailable=True)
            if row["cost"] is None:
                continue
            if product.external_id in unavailable:
                row["available"] = False
            previous = historical.get(product.external_id)
            if previous is None or row["fetched_at"] >= previous["fetched_at"]:
                historical[product.external_id] = {**row, "stale": True, "_product": product}
        choices.extend(historical.values())
    return choices


def recipe_rows(lines, offers, references=None):
    rows = []
    for line in lines:
        amount = line.amount
        row = {
            "name": line.rule.query if line.rule else line.name,
            "original_name": line.name, "original_quantity": line.quantity,
            "amount": amount.amount if amount else None, "unit": amount.unit if amount else None,
            "estimated": line.estimated, "included": line.included, "cost": None, "nutrition": None,
            "usage": "frying_oil" if line.frying_oil else "ingredient",
        }
        row["offers"] = options_for(line, offers) if line.included else []
        if line.included and not row["offers"]:
            row["reason"] = (
                "unmapped_ingredient" if line.rule is None
                else "unsupported_measure" if amount is None
                else "no_priced_offer"
            )
        if profile := line.profile:
            row.update(analysis_note=profile.note, search_name=line.rule.query if line.rule else None)
            if not line.rule:
                row["name"] = "мясо" if name_key(line.name) in {"shredded meat", "ground meat", "minced meat"} else profile.query
            row["reference_unit"] = profile.unit
            row["model_rub_per_100"] = profile.rub_per_100
            if amount and line.included:
                basis_amount = amount.amount if amount.unit == profile.unit else (
                    Decimal(str(profile.amount)) if amount.unit == "pc" and profile.amount else None)
                if basis_amount:
                    ref = (references or {}).get((row["name"], profile.unit), {})
                    rate = ref.get("rate") or (Decimal(str(profile.rub_per_100)) if profile.rub_per_100 else None)
                    if rate and not row["offers"]:
                        row.update(estimate_per_unit=rate * basis_amount / (100 * amount.amount), estimate_per_100=rubles(rate),
                                   estimate_source="catalog_average" if ref.get("rate") else "local_model",
                                   estimate_samples=ref.get("price_samples", 0))
                        row.pop("reason", None)
                    if not line.frying_oil:
                        values = ref.get("nutrition") or profile.reference()
                        row["_fallback_nutrition"] = {k: v * basis_amount / 100 for k, v in values.items()}
                        row["_fallback_measure"] = (basis_amount, profile.unit, "catalog_average" if ref.get("nutrition") else "local_model")
        rows.append(row)
    return rows


def display_price(option, row):
    amount = row["amount"]
    separate = allocate([{"amount": amount, "offers": [option]}])
    public = {key: val for key, val in option.items() if key != "_product"}
    if row["usage"] == "frying_oil":
        public.update(nutrition=None, nutrition_sources={}, nutrition_measures={}, nutrition_estimated=False)
    return {**public, "cost": None if row["usage"] == "frying_oil" else rubles(option["cost"]),
            "purchase_cost": rubles(separate.purchase_cost)}


def recipe_quote(recipe, rows, eligible, chosen, profiles, pantry=None):
    alone = allocate(rows, pantry=pantry)
    ingredients = []
    for row, selected, home, delta in zip(rows, chosen.selections, chosen.home_used, chosen.line_costs):
        options = []
        for retailer in eligible:
            comparison = allocate([row], retailer=retailer).selections[0]
            if comparison:
                options.append(display_price(comparison, row))
        picked = display_price(selected, row) if selected else {}
        if selected and row["usage"] != "frying_oil":
            retailer, sku = selected["source"], selected["sku"]
            item = Ingredient(
                name=row["name"], amount=row["amount"], unit=row["unit"],
                part=EGG_PARTS.get(name_key(row["original_name"])),
            )
            picked.update(nutrition_for_item(item, selected["_product"], retailer, profiles.get((retailer, sku), ())))
        fallback = row.get("_fallback_nutrition")
        if fallback:
            existing = picked.get("nutrition")
            values = existing.model_dump(exclude_none=True) if existing else {}
            missing = {key: value for key, value in fallback.items() if key not in values}
            if missing:
                amount, unit, source = row["_fallback_measure"]
                picked.update(nutrition=NutritionValues(**(values | missing)), nutrition_estimated=True,
                              nutrition_sources=picked.get("nutrition_sources", {}) | dict.fromkeys(missing, source),
                              nutrition_measures=picked.get("nutrition_measures", {}) | {source: {"amount": amount, "unit": unit}})
        if home or (row["estimated"] and picked.get("nutrition")):
            picked["nutrition_estimated"] = True
        picked.update(home_amount=home, needed_amount=row["amount"] - home if row["amount"] is not None else None,
                      incremental_purchase_cost=rubles(delta))
        if home and home == row["amount"]:
            picked["reason"] = None
        public = {k: v for k, v in row.items() if not k.startswith("_") and k != "estimate_per_unit"}
        if "estimate_per_unit" in row:
            picked.update(cost=None if row["usage"] == "frying_oil" else rubles(row["estimate_per_unit"] * row["amount"]),
                          price_estimated=bool(delta))
        ingredients.append({**public, **picked, "offers": options})
    store_totals = {}
    store_purchase_totals = {}
    for retailer in eligible:
        subtotal = allocate(rows, retailer=retailer, pantry=pantry)
        store_totals[retailer] = rubles(subtotal.used_cost)
        store_purchase_totals[retailer] = rubles(subtotal.purchase_cost)
    return {
        **recipe, "price": rubles(chosen.used_cost), "used_cost": rubles(chosen.used_cost),
        **summarize_nutrition(ingredients), "currency": "RUB",
        "nutrition_scope": "recipe", "servings": recipe.get("servings"),
        "nutrition_notes": ["frying_oil_absorption_unknown"] if any(
            row["usage"] == "frying_oil" for row in ingredients
        ) else [],
        "price_estimated": any(row.get("price_estimated") for row in ingredients),
        "partial_price": any(row.get("reason") for row in ingredients),
        "price_scope": "recipe", "store_totals": store_totals, "store_purchase_totals": store_purchase_totals,
        "purchase_cost": rubles(alone.purchase_cost), "incremental_purchase_cost": rubles(chosen.purchase_cost),
        "stale": any(option and option["stale"] for option in chosen.selections),
        "instructions": [line.strip() for line in (recipe["instructions"] or "").splitlines() if line.strip()],
        "ingredients": ingredients,
    }


async def collect_recipes(catalog, source, ids, request, known=None):
    known = known or {}

    async def lookup(recipe_id):
        return known.get(recipe_id) or await source.lookup(recipe_id)

    results = await asyncio.gather(*(lookup(recipe_id) for recipe_id in ids), return_exceptions=True)
    recipes, errors = {}, []
    profiles = await catalog.analyzer.profiles(source.id, ids) if catalog.analyzer and ids else {}
    for recipe_id, result in zip(ids, results):
        if isinstance(result, ProviderError):
            errors.append({"recipe_id": recipe_id, "source": source.id, "status": result.status, "detail": str(result)})
        elif isinstance(result, BaseException):
            raise result
        elif result is None:
            errors.append({"recipe_id": recipe_id, "source": source.id, "status": "unavailable", "detail": "Рецепт не найден"})
        else:
            if catalog.analyzer:
                result = {**result, "analysis_status": "ready" if recipe_id in profiles else "pending"}
            recipes[recipe_id] = (result, prepare(result, profiles.get(recipe_id, ())))
    accepted = set(getattr(request, "accepted", ()))
    price_order = sorted(recipes, key=lambda key: key in accepted)
    all_lines = [line for key in price_order for line in recipes[key][1]]
    offers, stores, price_errors = await search_stores(catalog, all_lines, request)
    available = [retailer for retailer, status in stores.items() if status["status"] != "unavailable"]
    references = await catalog_references(catalog.sessions, all_lines) if profiles else {}
    bundles = {
        key: (recipe, recipe_rows(lines, offers, references))
        for key, (recipe, lines) in recipes.items()
    }
    return bundles, available, errors + price_errors, stores


async def compare_recipes(catalog, source, ids, request):
    bundles, eligible, errors, stores = await collect_recipes(catalog, source, ids, request)
    pantry = pantry_stock(request.pantry)
    selections = {key: allocate(rows, pantry=pantry) for key, (_, rows) in bundles.items()}
    profiles = await load_nutrition_for_choices(catalog, [
        option for choice in selections.values() for option in choice.selections if option
    ])
    return {
        key: recipe_quote(recipe, rows, eligible, selections[key], profiles, pantry) for key, (recipe, rows) in bundles.items()
    }, errors, stores


async def live_plan(catalog, source, request):
    known = {}
    next_cursor = None
    if request.recipe_ids is None and isinstance(source, StoredRecipes):
        skipped = set(request.skipped)
        known = {recipe["id"]: recipe for recipe in await source.category(None) if recipe["id"] not in skipped}
        error = None
    elif request.recipe_ids is None:
        try:
            known, next_cursor = await discover_recipes(
                source, set(request.skipped) | set(request.accepted) | set(request.seen), request.cursor,
            )
        except ProviderError as exc:
            error = {"source": source.id, "status": exc.status, "detail": str(exc)}
            next_cursor = request.cursor or RecommendationCursor()
        else:
            error = None
    else:
        error = None
    ids = list(dict.fromkeys(request.accepted + list(request.recipe_ids or known)))
    ids = [recipe_id for recipe_id in ids if recipe_id not in request.skipped]
    bundles, eligible, errors, stores = await collect_recipes(catalog, source, ids, request, known)
    accepted = {}
    contents_used = {}
    stock = pantry_stock(request.pantry)
    stock_before = {}
    spent, consumed = Decimal(0), Decimal(0)
    for recipe_id in dict.fromkeys(request.accepted):
        bundle = bundles.get(recipe_id)
        if not bundle:
            spent = consumed = None
            accepted[recipe_id] = None
            continue
        recipe, rows = bundle
        stock_before[recipe_id] = stock
        chosen = allocate(rows, contents_used, pantry=stock)
        stock = chosen.pantry_left
        contents_used = chosen.contents_used
        spent = spent + chosen.purchase_cost if spent is not None and chosen.purchase_cost is not None else None
        consumed = consumed + chosen.used_cost if consumed is not None and chosen.used_cost is not None else None
        accepted[recipe_id] = chosen
    spent = rubles(spent)
    remaining = request.budget - spent if spent is not None else None
    recommendations, missing = {}, []
    for key, (recipe, rows) in bundles.items():
        if key in request.accepted:
            continue
        chosen = allocate(rows, contents_used, pantry=stock)
        cost = rubles(chosen.purchase_cost)
        if cost is None:
            missing.append(recipe["name"])
        else:
            recommendations[key] = chosen
    profiles = await load_nutrition_for_choices(catalog, [
        option for selection in (accepted, recommendations) for choice in selection.values() if choice
        for option in choice.selections if option
    ], saved_only=request.saved_prices)

    def describe(key, chosen):
        if chosen is None:
            return {"id": key, "name": f"Рецепт {key}", "price": None, "incremental_purchase_cost": None}
        recipe, rows = bundles[key]
        card = recipe_quote(recipe, rows, eligible, chosen, profiles, stock_before.get(key, stock))
        card["over_budget"] = key not in accepted and remaining is not None and card["incremental_purchase_cost"] > remaining
        return card

    return {
        "mode": request.mode, "period": request.period, "budget": request.budget,
        "spent": spent, "used_cost": rubles(consumed), "remaining": remaining,
        "accepted": [describe(key, chosen) for key, chosen in accepted.items()],
        "recommendations": [describe(key, chosen) for key, chosen in recommendations.items()],
        "missing_prices": missing,
        "errors": ([error] if error else []) + errors, "stores": stores, "source": source.id,
        "next_cursor": next_cursor,
    }


async def discover_recipes(source, excluded, cursor=None):
    current = cursor or RecommendationCursor()
    recipes = {}
    for _ in range(SOURCE_PAGES_PER_REQUEST):
        try:
            batch = await source.discover(current.token)
        except ProviderError:
            if not recipes:
                raise
            return recipes, current
        for index in range(current.offset, len(batch.items)):
            recipe = batch.items[index]
            if recipe["id"] in excluded or recipe["id"] in recipes:
                continue
            if len(recipes) == DECK_SIZE:
                return recipes, RecommendationCursor(token=current.token, offset=index)
            recipes[recipe["id"]] = recipe
        if batch.next_cursor is None:
            return recipes, None
        current = RecommendationCursor(token=batch.next_cursor)
        if recipes:
            return recipes, current
    return recipes, current
