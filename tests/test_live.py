import os

import pytest

from app.core.settings import Settings
from app.providers.registry import make_registry
from app.schemas.catalog import Context
from app.recipe_sources.registry import make_recipe_registry
from contextlib import AsyncExitStack

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.getenv("RUN_LIVE_TESTS") != "1", reason="Set RUN_LIVE_TESTS=1"),
]


async def test_openfoodfacts_search_and_barcode():
    async with AsyncExitStack() as stack:
        providers = await make_registry(stack, Settings())
        off = providers["openfoodfacts"]
        item = await off.get_barcode("3017620422003", Context())
        assert item and item.nutrition and item.nutrition.kcal
        assert await off.search_products("nutella", Context(), 2)
        russian_results = await off.search_products("молоко", Context(), 2)
        assert any("молоко" in product.name.lower() for product in russian_results)


async def test_vkusvill_catalog():
    async with AsyncExitStack() as stack:
        providers = await make_registry(stack, Settings())
        vv = providers["vkusvill"]
        rows = await vv.search_products("гречка", Context(), 2)
        assert rows and rows[0].offers
        details = await vv.get_product(rows[0].external_id, Context())
        assert details and details.name


async def test_lenta_catalog_and_store():
    async with AsyncExitStack() as stack:
        providers = await make_registry(stack, Settings())
        lenta = providers["lenta"]
        assert await lenta.get_stores("Москва")
        for channel in ("delivery", "pickup"):
            context = Context(store_id="525", channel=channel)
            rows = await lenta.search_products("rice", context, 1)
            assert rows and rows[0].offers[0].store_id == "525"
            assert rows[0].offers[0].channel == channel
            item = await lenta.get_product(rows[0].external_id, context)
            assert item and item.offers


async def test_mealdb_search():
    async with AsyncExitStack() as stack:
        source = (await make_recipe_registry(stack, Settings()))["themealdb"]
        dishes = await source.search("Arrabiata", 1)
        assert dishes and dishes[0]["ingredients"] and dishes[0]["image_url"]
        featured = await source.lookup("52854")
        assert featured and featured["source"] == "themealdb" and featured["ingredients"]
