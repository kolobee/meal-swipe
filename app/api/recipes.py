from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from app.api.catalog import context_for, error_code, get_catalog, select_providers
from app.providers.base import ProviderError
from app.providers.lenta import LentaProvider
from app.recipe_sources.base import RecipeSource, RecommendationCursor
from app.recipe_sources.stored import StoredRecipes
from app.recipe_sources.registry import DEFAULT_SOURCE
from app.schemas.catalog import Channel
from app.schemas.planning import ComparisonResponse, PlanResponse, RecipeCard
from app.services.recipe_comparison import compare_recipes, live_plan
from app.services.recipes import RECIPES, Ingredient, demo_plan, load_products, quote_rows, total_quote
from app.services.ingredients import RULES
from app.services.purchasing import pantry_key
from app.services.translation import recipe_steps

router = APIRouter(prefix="/api/v1", tags=["Рецепты и бюджет"])


RecipeId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")]
SourceId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,39}$")]
StoreId = Annotated[str, StringConstraints(min_length=1, max_length=40)]
PhotoName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,100}\.(?:jpg|jpeg|png|webp)$")]


class PantryItem(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    amount: Decimal = Field(gt=0, le=100000, decimal_places=3)
    unit: Literal["g", "ml", "pc"]


@router.get("/pantry/ingredients", summary="Продукты для домашних запасов")
async def pantry_ingredients():
    items = {rule.query: "pc" if rule.sold_by_piece else "ml" if rule.liquid else "g" for rule in RULES.values()}
    for recipe in RECIPES:
        for ingredient in recipe.ingredients:
            name, unit = pantry_key(ingredient.name, ingredient.unit)
            items.setdefault(name, unit)
    return [{"name": name, "unit": items[name]} for name in sorted(items)]


class StoreScope(BaseModel):
    pantry: list[PantryItem] = Field(default_factory=list, max_length=120)
    store_ids: dict[SourceId, StoreId] = Field(default_factory=lambda: {LentaProvider.id: LentaProvider.default_store_id}, max_length=12)
    channel: Literal["pickup", "delivery"] = "pickup"
    retailers: list[SourceId] | None = Field(default=None, min_length=1, max_length=12)


class PlanRequest(StoreScope):
    saved_prices: bool = False
    compact: bool = False
    budget: Decimal = Field(gt=0, le=1000000, decimal_places=2)
    period: Literal["day", "week"] = "day"
    mode: Literal["demo", "catalog"] = "demo"
    recipe_source: SourceId = DEFAULT_SOURCE
    cursor: RecommendationCursor | None = None
    recipe_ids: list[RecipeId] | None = Field(default=None, min_length=1, max_length=6)
    accepted: list[RecipeId] = Field(default_factory=list, max_length=20)
    skipped: list[RecipeId] = Field(default_factory=list, max_length=100)
    seen: list[RecipeId] = Field(default_factory=list, max_length=100)

    @field_validator("mode", mode="before")
    @classmethod
    def migrate_previous_mode(cls, value):
        return "catalog" if value == "vkusvill" else value

    @model_validator(mode="after")
    def valid_selections(self):
        accepted, skipped = set(self.accepted), set(self.skipped)
        selection = accepted | skipped
        valid = self.mode != "demo" or selection <= {recipe.id for recipe in RECIPES}
        if accepted & skipped or not valid:
            raise ValueError("Каждый ID блюда должен быть известен и иметь одно решение")
        return self


class QuoteRequest(BaseModel):
    retailer: SourceId
    store_id: str | None = Field(default=None, max_length=80)
    channel: Channel = "pickup"
    ingredients: list[Ingredient] = Field(min_length=1, max_length=12)


def get_source(request: Request, source: str) -> RecipeSource:
    adapter = request.app.state.recipe_sources.get(source)
    if adapter is None:
        raise HTTPException(404, "Источник рецептов не подключён")
    return adapter


async def localize(request, source, items, *, detail=False):
    if source.language == "en":
        return await request.app.state.translator.recipes(items, detail=detail,
            store=source if isinstance(source, StoredRecipes) else None)
    if detail:
        return [{**item, "instruction_steps": recipe_steps(item), "translation_status": "original"} for item in items]
    return items


def check_retailers(catalog, names):
    providers = select_providers(catalog, names)
    if names and any(not provider.is_store for provider in providers):
        raise HTTPException(422, "Укажите розничные сети")
    return providers


@router.post("/plans/recommendations", summary="Подбор блюд на остаток бюджета",
             response_model=PlanResponse, response_model_exclude_unset=True)
async def recommendations(request: Request, body: PlanRequest):
    catalog = get_catalog(request)
    if body.mode == "catalog":
        check_retailers(catalog, body.retailers)
        source = get_source(request, body.recipe_source)
        result = await live_plan(catalog, source, body)
        result["source_name"] = source.name
        result["source_language"] = source.language
        for key in ("accepted", "recommendations"):
            cards = result[key]
            if body.compact:
                cards = [{k: v for k, v in card.items() if k not in ("instructions", "ingredients")}
                         for card in cards]
            result[key] = await localize(request, source, cards, detail=not body.compact)
        result["missing_prices"] = await localize(request, source,
            [{"name": name} for name in result["missing_prices"]]
        )
        result["missing_prices"] = [item["name"] for item in result["missing_prices"]]
        return result
    return demo_plan(body)


@router.get("/recipes/sources", summary="Подключённые библиотеки рецептов")
async def recipe_sources(request: Request):
    sources = request.app.state.recipe_sources.values()
    return {
        "default": DEFAULT_SOURCE,
        "items": [{"id": source.id, "name": source.name, "language": source.language} for source in sources],
    }


@router.get("/recipes/import-status")
async def import_status(request: Request, source: SourceId = DEFAULT_SOURCE):
    return {"cursor": await get_source(request, source).progress()}


@router.post("/recipes/import")
async def import_more(request: Request, cursor: Annotated[str, Query(max_length=100)], source: SourceId = DEFAULT_SOURCE):
    try:
        return await get_source(request, source).import_page(cursor)
    except ProviderError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/recipes/categories", summary="Категории библиотеки рецептов")
async def recipe_categories(request: Request, source: SourceId = DEFAULT_SOURCE):
    adapter = get_source(request, source)
    try:
        categories = await adapter.categories()
    except ProviderError as exc:
        status = {"status": exc.status, "detail": str(exc)}
        raise HTTPException(error_code(status), status) from exc
    return {"items": await localize(request, adapter, categories), "source": adapter.id}


@router.get("/recipes/search", summary="Поиск готовых рецептов из внешних источников")
async def recipes(
    request: Request, q: Annotated[str, Query(min_length=1, max_length=120)],
    source: SourceId = DEFAULT_SOURCE, limit: Annotated[int, Query(ge=1, le=10)] = 5,
):
    adapter = get_source(request, source)
    try:
        translated_query = await request.app.state.translator.search_term(q) if adapter.language == "en" else q
        items = await adapter.search(translated_query, limit)
    except ProviderError as exc:
        status = {"status": exc.status, "detail": str(exc)}
        raise HTTPException(error_code(status), status) from exc
    return {"items": await localize(request, adapter, items, detail=True), "source": adapter.id}


@router.get("/recipes/library", summary="Каталог рецептов по категории или названию")
async def recipe_library(
    request: Request,
    q: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
    category: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=30)] = 12,
    source: SourceId = DEFAULT_SOURCE,
):
    adapter = get_source(request, source)
    try:
        if q:
            translated_query = await request.app.state.translator.search_term(q) if adapter.language == "en" else q
            items = await adapter.search(translated_query, offset + limit + 1)
        else:
            if isinstance(adapter, StoredRecipes):
                items = await adapter.category(category)
            else:
                categories = await adapter.categories() if not category else []
                category = category or (categories[0]["id"] if categories else None)
                items = await adapter.category(category) if category else []
    except ProviderError as exc:
        status = {"status": exc.status, "detail": str(exc)}
        raise HTTPException(error_code(status), status) from exc
    return {
        "items": await localize(request, adapter, items[offset:offset + limit]), "offset": offset, "limit": limit,
        "has_more": len(items) > offset + limit, "source": adapter.id,
    }


@router.get("/recipes/photo/{filename}", summary="Миниатюра рецепта")
async def recipe_photo(request: Request, filename: PhotoName, source: SourceId = DEFAULT_SOURCE):
    adapter = get_source(request, source)
    fetch_photo = getattr(adapter, "photo", None)
    if fetch_photo is None:
        raise HTTPException(404, "Источник отдаёт фото напрямую")
    try:
        photo = await fetch_photo(filename)
    except ProviderError as exc:
        status = {"status": exc.status, "detail": str(exc)}
        raise HTTPException(error_code(status), status) from exc
    if not photo:
        raise HTTPException(404, "Фото отсутствует")
    content, media_type = photo
    return Response(content, media_type=media_type, headers={"Cache-Control": "public, max-age=3600"})


@router.get("/recipes/{recipe_id}", summary="Состав и шаги рецепта", response_model=RecipeCard,
            response_model_exclude_unset=True)
async def recipe_details(request: Request, recipe_id: RecipeId, source: SourceId = DEFAULT_SOURCE):
    adapter = get_source(request, source)
    try:
        recipe = await adapter.lookup(recipe_id)
    except ProviderError as exc:
        status = {"status": exc.status, "detail": str(exc)}
        raise HTTPException(error_code(status), status) from exc
    if not recipe:
        raise HTTPException(404, "Рецепт не найден")
    localized, = await localize(request, adapter, [recipe], detail=True)
    return localized


@router.post("/recipes/quote", summary="Расчёт блюда по привязанным SKU и количеству ингредиентов")
async def recipe_quote(request: Request, body: QuoteRequest):
    catalog = get_catalog(request)
    provider, = check_retailers(catalog, [body.retailer])
    context = await context_for(catalog, body.retailer, None, body.store_id, body.channel)
    data, errors = await load_products(catalog, provider, body.ingredients, context)
    return {**total_quote(quote_rows(body.ingredients, data, body.retailer)), "errors": errors}


@router.post("/recipes/{recipe_id}/compare", summary="Сравнение цен и КБЖУ по рецепту",
             response_model=ComparisonResponse, response_model_exclude_unset=True)
async def compare(request: Request, recipe_id: RecipeId, body: StoreScope, source: SourceId = DEFAULT_SOURCE):
    adapter = get_source(request, source)
    catalog = get_catalog(request)
    check_retailers(catalog, body.retailers)
    quotes, errors, stores = await compare_recipes(catalog, adapter, [recipe_id], body)
    if recipe_id not in quotes:
        failure = errors[0]
        code = 404 if failure["status"] == "unavailable" else error_code(failure)
        raise HTTPException(code, failure)
    localized, = await localize(request, adapter, [quotes[recipe_id]], detail=True)
    return {**localized, "stores": stores, "errors": errors}
