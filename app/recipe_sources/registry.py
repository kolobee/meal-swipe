from contextlib import AsyncExitStack

import httpx

from app.recipe_sources.base import RecipeSource
from app.recipe_sources.themealdb import MealDbProvider

DEFAULT_SOURCE = "themealdb"


async def make_recipe_registry(stack: AsyncExitStack, settings) -> dict[str, RecipeSource]:
    client = await stack.enter_async_context(httpx.AsyncClient(
        base_url="https://www.themealdb.com",
        timeout=httpx.Timeout(8, connect=4),
        limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        headers={"User-Agent": "MealSwipe/0.1"},
    ))
    source = MealDbProvider(client, settings.mealdb_api_key.get_secret_value())
    return {source.id: source}
