import asyncio
import logging
from collections.abc import Coroutine

from app.db.catalog import import_product, lock_import
from app.db.ingredient_prices import saved_ingredient_products, saved_product_nutrition
from app.providers.base import Provider, ProviderError
from app.schemas.catalog import Context

logger = logging.getLogger(__name__)


class Catalog:
    def __init__(self, providers, sessions, settings):
        self.providers = providers
        self.analyzer = None
        self.sessions = sessions
        self.settings = settings

    async def saved_ingredient_products(self, lookups):
        if not lookups:
            return {}
        async with self.sessions() as db:
            return {
                (retailer, rule.query): await saved_ingredient_products(db, retailer, context, rule)
                for retailer, context, rule in lookups
            }

    async def saved_product_nutrition(self, keys):
        if not keys:
            return {}
        async with self.sessions() as db:
            return await saved_product_nutrition(db, keys)

    async def request(self, provider: Provider, operation: str, call: Coroutine):
        if provider.blocked:
            call.close()
            return None, {"status": "unavailable", "detail": provider.blocked}
        try:
            result = await asyncio.wait_for(call, timeout=24)
        except ProviderError as exc:
            provider.mark(exc.status, str(exc), operation)
            logger.warning("Provider %s %s: %s", provider.id, operation, exc)
            return None, {"status": exc.status, "detail": str(exc), "retry_after": exc.retry_after}
        except TimeoutError:
            provider.mark("degraded", "Время ожидания запроса превышено", operation)
            return None, {"status": "degraded", "detail": provider.detail}
        except Exception:
            logger.exception("Unexpected provider response %s %s", provider.id, operation)
            provider.mark("degraded", "Не удалось разобрать ответ источника", operation)
            return None, {"status": "degraded", "detail": provider.detail}
        provider.mark("available", f"Последний успешный запрос: {operation}", operation)
        return result, {"status": "available"}

    async def import_batches(self, batches):
        imported = set()
        if not any(items for _, items in batches):
            return imported
        async with self.sessions.begin() as db:
            await lock_import(db)
            for retailer, items in batches:
                for item in items:
                    if product := await import_product(db, retailer, item):
                        imported.add(product.id)
        return imported

    async def search(self, query, context: Context, providers, limit=10, *, scoped_retailer=""):
        eligible = []
        statuses = {}
        for provider in providers:
            if provider.blocked or "search" not in provider.capabilities:
                statuses[provider.id] = {"status": "unavailable", "detail": provider.detail}
            elif provider.requires_store and (not context.store_id or (scoped_retailer and provider.id != scoped_retailer)):
                statuses[provider.id] = {"status": "unavailable", "detail": "Укажите ID магазина для этой сети"}
            elif provider.global_catalog_only and (context.store_id or context.city):
                statuses[provider.id] = {"status": "auth_required", "detail": "Публичный каталог не привязан к магазину или городу"}
            else:
                eligible.append(provider)
        outcomes = await asyncio.gather(*[
            self.request(p, "search", p.search_products(query, context, limit)) for p in eligible
        ])
        batches = []
        for provider, (items, status) in zip(eligible, outcomes):
            statuses[provider.id] = status
            if items:
                batches.append((provider.id, items))
        return await self.import_batches(batches), statuses

    async def barcode(self, barcode, providers, context):
        eligible = [p for p in providers if not p.blocked and "barcode" in p.capabilities]
        outcomes = await asyncio.gather(*[
            self.request(p, "barcode", p.get_barcode(barcode, context)) for p in eligible
        ])
        await self.import_batches([(p.id, [item]) for p, (item, _) in zip(eligible, outcomes) if item])
        statuses = {
            p.id: {"status": "unavailable", "detail": p.blocked or "Источник не поддерживает поиск по GTIN"}
            for p in providers if p not in eligible
        }
        statuses.update((p.id, status) for p, (_, status) in zip(eligible, outcomes))
        return statuses
