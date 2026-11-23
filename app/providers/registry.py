from contextlib import AsyncExitStack

import httpx

from app.providers.dixy import DixyProvider
from app.providers.edadeal import EdadealProvider
from app.providers.lenta import LentaProvider
from app.providers.magnit import MagnitProvider
from app.providers.openfoodfacts import OpenFoodFactsProvider
from app.providers.perekrestok import PerekrestokProvider
from app.providers.pyaterochka import PyaterochkaProvider
from app.providers.samokat import SamokatProvider
from app.providers.vkusvill import VkusVillProvider


async def make_registry(stack: AsyncExitStack, settings):
    disabled = {name.strip() for name in settings.disabled_providers.split(",")}

    def blocked(name):
        return "Провайдер выключен настройками" if name in disabled else None

    async def client(url, user_agent="MealSwipe/0.1"):
        return await stack.enter_async_context(httpx.AsyncClient(
            base_url=url,
            timeout=httpx.Timeout(8, connect=4),
            limits=httpx.Limits(max_connections=5, max_keepalive_connections=3),
            headers={"User-Agent": user_agent},
        ))

    contact = settings.off_contact.strip()
    off_agent = f"MealSwipe/0.1 ({contact})" if contact else "MealSwipe/0.1 (local-development)"
    providers = [
        VkusVillProvider(await client("https://mcp.vkusvill.ru"), blocked("vkusvill")),
        LentaProvider(await client("https://integration.api.lenta.com"), blocked("lenta")),
        OpenFoodFactsProvider(
            await client("https://world.openfoodfacts.org", off_agent),
            await client("https://search.openfoodfacts.org", off_agent),
            blocked("openfoodfacts"),
        ),
        MagnitProvider(await client("https://magnit.ru"), blocked("magnit")),
        PyaterochkaProvider(), DixyProvider(), PerekrestokProvider(), SamokatProvider(), EdadealProvider(),
    ]
    return {provider.id: provider for provider in providers}
