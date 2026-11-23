import re

import httpx

from app.core.normalize import gtin, money, name_key, number, pack_label, text, url
from app.providers.base import Provider, ProviderError
from app.providers.http import Transport, object_json, observed_at
from app.schemas.catalog import Context, OfferInput, ProductInput, StoreInput


def rub(value):
    kopecks = number(value)
    return money(kopecks / 100) if kopecks is not None else None


def normalize_product(raw: dict, context: Context, stamp) -> ProductInput | None:
    item_id, name = raw.get("id"), text(raw.get("name"))
    if not item_id or not name:
        return None
    price = raw.get("prices") or {}
    current, regular = rub(price.get("price")), rub(price.get("priceRegular"))
    loyalty = price.get("isLoyaltyCardPrice") is True
    amount, unit, count = pack_label((raw.get("weight") or {}).get("package"))
    in_stock = number(raw.get("count"))
    weighted = raw.get("isWeight", (raw.get("features") or {}).get("isWeight"))
    offers = []
    if current is not None:
        lower = regular is not None and regular > current
        offers.append(OfferInput(
            store_id=context.store_id or "", city=context.city, channel=context.channel,
            current=current, regular=regular, old=regular if lower else None,
            discount=current if lower and not loyalty else None, loyalty=current if loyalty else None,
            price_type="loyalty" if loyalty else "discount" if lower else "regular" if regular == current else "unspecified",
            available=in_stock > 0 if in_stock is not None else None, quantity_available=in_stock,
            price_basis="pack" if amount and weighted is False else None, fetched_at=stamp,
        ))
    slug = raw.get("slug")
    images = raw.get("images") or []
    photo = images[0].get("pathLarge") or images[0].get("pathMedium") if images else None
    barcodes = raw.get("barcodes")
    if not isinstance(barcodes, list):
        barcodes = [raw.get("barcode")]
    return ProductInput(
        external_id=str(item_id), name=name, brand=text(raw.get("brand")),
        category=str(raw["categoryId"]) if raw.get("categoryId") else None,
        description=text(raw.get("description")), image_url=url(photo),
        url=f"https://lenta.com/product/{slug}-{item_id}/" if slug else None,
        quantity=amount, unit=unit, pack_count=count, offers=offers,
        barcodes=[code for value in barcodes if (code := gtin(value))],
        attributes={"weight": raw.get("weight"), "is_weight": weighted,
                    "in_stock": in_stock > 0 if in_stock is not None else None}, fetched_at=stamp,
    )


class LentaProvider(Provider):
    id, name = "lenta", "Лента"
    requires_store = True
    default_store_id = "525"
    default_store_label = "525 — Москва, Овчинниковская наб. Самовывоз."
    capabilities = frozenset({"search", "product", "offers", "stores", "hubs", "nearby"})

    def __init__(self, client: httpx.AsyncClient, blocked=None):
        super().__init__(blocked)
        self.transport = Transport(client, interval=0.4)

    @staticmethod
    def params(context):
        if not context.store_id or not re.fullmatch("[0-9]{1,12}", context.store_id):
            raise ProviderError("degraded", "Для каталога Ленты укажите числовой ID магазина")
        channel = {"pickup": "locc", "delivery": "lo"}.get(context.channel)
        if not channel:
            raise ProviderError("degraded", "Укажите доставку или самовывоз")
        return {"stores": context.store_id, "channel": channel, "retailBrand": "lo"}

    async def search_products(self, query: str, context: Context, limit: int) -> list[ProductInput]:
        self.require("search")
        response = await self.transport.request("GET", "/catalog/v1/items", params={
            **self.params(context), "query": query, "limit": limit, "offset": 0,
        }, ttl=180, attempts=2)
        data = object_json(response)
        if not isinstance(data.get("items"), list):
            raise ProviderError("degraded", "Неожиданный ответ магазина")
        return [
            item for row in data["items"]
            if str(row.get("storeId", context.store_id)).lstrip("0") == context.store_id.lstrip("0")
            if (item := normalize_product(row, context, observed_at(response)))
        ]

    async def get_product(self, product_id: str, context: Context) -> ProductInput | None:
        self.require("product")
        if not re.fullmatch("[0-9]{1,15}", product_id):
            return None
        response = await self.transport.request("GET", f"/catalog/v1/items/{product_id}", params=self.params(context), ttl=180, attempts=2)
        if response.status_code == 404:
            return None
        data = object_json(response)
        if data.get("storeId") is not None and str(data["storeId"]).lstrip("0") != context.store_id.lstrip("0"):
            raise ProviderError("degraded", "Ответ относится к другому магазину")
        item = normalize_product(data, context, observed_at(response))
        if item is None:
            raise ProviderError("degraded", "Неожиданный формат карточки Ленты")
        return item

    async def get_stores(self, region: str | None) -> list[StoreInput]:
        self.require("stores")
        response = await self.transport.request("GET", "/v1/stores", params={"retailBrand": "lo"}, ttl=3600)
        rows = object_json(response).get("stores")
        if not isinstance(rows, list):
            raise ProviderError("degraded", "Ответ Ленты не содержит список магазинов")
        return [
            StoreInput(
                external_id=str(row["id"]), code=str(row["id"]), address=text(row.get("address")),
                city=text(row.get("cityName")), latitude=row.get("lat"), longitude=row.get("long"),
                store_type=text(row.get("type")), fetched_at=observed_at(response),
            )
            for row in rows
            if row.get("id") and (not region or name_key(region) == name_key(row.get("cityName") or ""))
        ]

    async def get_hubs(self, latitude, longitude):
        self.require("hubs")
        response = await self.transport.request("GET", "/v1/stores/nearest/hub", params={
            "retailBrand": "lo", "latitude": latitude, "longitude": longitude,
        }, ttl=300)
        rows = object_json(response).get("hubs")
        if not isinstance(rows, list):
            raise ProviderError("degraded", "Ответ Ленты не содержит список хабов")
        return [
            (StoreInput(
                external_id=str(row["id"]), code=str(row["aliasId"]) if row.get("aliasId") is not None else None,
                address=text(row.get("address")), city=text(row.get("city")),
                store_type=text(row.get("shopType")), fetched_at=observed_at(response),
            ), row.get("distance"))
            for row in rows if row.get("id")
        ]

    async def nearby_stores(self, latitude, longitude):
        return [(store, int(meters)) for store, distance in await self.get_hubs(latitude, longitude)
                if (meters := number(distance)) is not None and meters <= 50000]
