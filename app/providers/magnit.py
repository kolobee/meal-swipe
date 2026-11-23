import re
from urllib.parse import urlencode

from app.core.geo import distance_m
from app.core.normalize import gtin, money, name_key, number, pack_label, text, url
from app.providers.base import Provider, ProviderError
from app.providers.http import Transport, object_json, observed_at
from app.schemas.catalog import NutritionInput, OfferInput, ProductInput, StoreInput

BASE = "https://magnit.ru"
STORE_CODE = re.compile(r"[0-9]{4,12}")
PRODUCT_ID = re.compile(r"[0-9]{1,14}")
PACK_SIZE = re.compile(r"(?<![\d.,])(?:\d+\s*[xх×*]\s*)?\d+(?:[.,]\d+)?\s*(?:кг|мл|шт|г|л)\b", re.I)
NUTRIENTS = {"ккал": "kcal", "белки": "protein", "жиры": "fat", "углеводы": "carbs"}


def rub(value):
    kopecks = number(value)
    return money(kopecks / 100) if kopecks is not None else None


def pack_from_name(name):
    normalized = re.sub(r"(\d+)\s*шт\.?\s*([xх×*])", r"\1\2", name, flags=re.I)
    sizes = PACK_SIZE.findall(normalized)
    return pack_label(sizes[-1]) if sizes else (None, None, None)


def magnit_nutrition(details):
    for group in details:
        if group.get("type") != "nutritionFactsType":
            continue
        label = name_key(group.get("name") or "")
        basis = "100ml" if re.search(r"\b100\s*(?:мл|миллилитр\w*)\b", label) else (
            "100g" if re.search(r"\b100\s*(?:г|грамм\w*)\b", label) else None
        )
        values = {}
        for entry in group.get("parameters") or []:
            field = NUTRIENTS.get(name_key(entry.get("name") or ""))
            value = number(entry.get("value"))
            if field and value is not None:
                values[field] = value
        if basis and values:
            return NutritionInput(basis=basis, confidence="label", **values)
    return None


def magnit_product(raw, context, stamp):
    sku = str(raw.get("productId") or raw.get("id") or "")
    name = text(raw.get("name"))
    if not name or not PRODUCT_ID.fullmatch(sku) or raw.get("isForAdults") is True:
        return None
    if str(raw.get("storeCode", "")).lstrip("0") != context.store_id.lstrip("0"):
        return None

    weighted = raw.get("weighted") or {}
    loose = weighted.get("isWeighted")
    amount, unit, count = pack_from_name(name) if loose is False else (None, None, None)
    promo = raw.get("promotion") or {}
    old = rub(promo.get("oldPrice")) if loose is False else None
    labels = {name_key(badge.get("text") or "") for badge in raw.get("badges") or []}
    loyalty = bool(labels & {"по карте", "цена по карте", "с картой магнит плюс"})
    stock = number(raw.get("quantity"))
    available = False if raw.get("isMissing") is True else stock > 0 if stock is not None else None
    basis, current = None, None
    if loose is True and name_key(weighted.get("unitLabel") or "") in {"кг", "1 кг"}:
        basis, current = "kg", rub(weighted.get("unitPrice"))
    elif loose is False:
        basis, current = ("pack" if amount is not None else None), rub(raw.get("price"))
    offers = []
    if current is not None and current > 0:
        discounted = old is not None and old > current
        offers.append(OfferInput(
            store_id=context.store_id, city=context.city, channel="catalog",
            current=current, regular=None if loyalty else (old if discounted else current),
            old=old if discounted else None,
            discount=current if discounted and not loyalty else None,
            loyalty=current if loyalty else None, available=available, quantity_available=stock,
            price_basis=basis, fetched_at=stamp,
            price_type="loyalty" if loyalty else "discount" if discounted else "unspecified",
        ))

    details = raw.get("details") or []
    fields = {group.get("name"): text(group.get("value")) for group in details}
    for group in details:
        for param in group.get("parameters") or []:
            if param.get("name") == "Бренд":
                fields["Бренд"] = text(param.get("value"))
    photo = next((url(entry.get("url")) for entry in raw.get("gallery") or [] if entry.get("type") == "IMAGE"), None)
    barcodes = raw.get("barcodes")
    barcodes = barcodes if isinstance(barcodes, list) else [raw.get("barcode")]
    params = urlencode({"shopCode": context.store_id, "shopType": 1, "catalogType": 1})
    return ProductInput(
        external_id=sku, name=name, brand=fields.get("Бренд"), description=fields.get("Описание"),
        ingredients=fields.get("Состав"), image_url=photo, url=f"{BASE}/product/{sku}?{params}",
        quantity=amount, unit=unit, pack_count=count, offers=offers, nutrition=magnit_nutrition(details),
        barcodes=[code for raw_code in barcodes if (code := gtin(raw_code))],
        attributes={"in_stock": available, "is_weight": loose}, fetched_at=stamp,
    )


def magnit_store(row, stamp):
    external, position = row.get("externalId") or {}, row.get("coordinates") or {}
    code = str(external.get("storeCode") or "")
    latitude, longitude = position.get("latitude"), position.get("longitude")
    if (external.get("owner") != "OWNER_MAGNIT" or row.get("storeTypeV2") not in ("MM", "MH", "ME", "GM")
            or row.get("isActive") is not True or not STORE_CODE.fullmatch(code)):
        return None
    if not isinstance(latitude, (int, float)) or not isinstance(longitude, (int, float)):
        return None
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        return None
    return StoreInput(
        external_id=code, code=code, address=text(row.get("address")),
        latitude=latitude, longitude=longitude, store_type=row.get("storeTypeV2"), fetched_at=stamp,
    )


class MagnitProvider(Provider):
    id, name = "magnit", "Магнит"
    requires_store = True
    price_channels = ("catalog",)
    capabilities = frozenset({"search", "product", "offers", "nutrition", "nearby"})

    def __init__(self, client, blocked=None):
        super().__init__(blocked)
        self.transport = Transport(client, interval=0.35)

    @staticmethod
    def store_code(context):
        if not context.store_id or not STORE_CODE.fullmatch(context.store_id):
            raise ProviderError("degraded", "Укажите числовой код магазина Магнит")
        return context.store_id

    async def search_products(self, query, context, limit):
        self.require("search")
        code = self.store_code(context)
        if not query.strip():
            return []
        response = await self.transport.request("POST", "/webgate/v2/goods/search", json={
            "term": query, "pagination": {"limit": min(limit, 30), "offset": 0},
            "sort": {"order": "desc", "type": "popularity"}, "includeAdultGoods": False,
            "storeCode": code, "storeType": "1", "catalogType": "1",
        }, ttl=180, attempts=2)
        rows = object_json(response).get("items")
        if not isinstance(rows, list):
            raise ProviderError("degraded", "В ответе Магнита отсутствует список товаров")
        if any(str(row.get("storeCode", "")).lstrip("0") != code.lstrip("0") for row in rows):
            raise ProviderError("degraded", "Ответ Магнита относится к другому магазину")
        return [item for row in rows if (item := magnit_product(row, context, observed_at(response)))]

    async def get_product(self, product_id, context):
        self.require("product")
        code = self.store_code(context)
        if not PRODUCT_ID.fullmatch(product_id):
            return None
        response = await self.transport.request("GET", f"/webgate/v2/goods/{product_id}/stores/{code}",
                                                params={"storetype": "1", "catalogtype": "1"}, ttl=180, attempts=2)
        if response.status_code == 404:
            return None
        item = magnit_product(object_json(response), context, observed_at(response))
        if item is None or item.external_id != product_id:
            raise ProviderError("degraded", "Карточка Магнита не совпадает с выбранным товаром и филиалом")
        return item

    async def nearby_stores(self, latitude, longitude):
        self.require("nearby")
        stores = {}
        for lat_delta, lon_delta in ((0.016, 0.025), (0.07, 0.11)):
            geo = {
                "typeName": "box",
                "leftTopPoint": {"latitude": min(90, latitude + lat_delta), "longitude": max(-180, longitude - lon_delta)},
                "rightBottomPoint": {"latitude": max(-90, latitude - lat_delta), "longitude": min(180, longitude + lon_delta)},
            }
            payload = {"pagination": {"size": 100, "offset": 0}, "filters": {"geo": geo}}
            try:
                response = await self.transport.request("POST", "/webgate/v1/stores-facade/search/detail",
                                                        json=payload, ttl=300, attempts=1)
                rows = object_json(response).get("data")
                if not isinstance(rows, list):
                    raise ProviderError("degraded", "В ответе Магнита отсутствует список магазинов")
            except ProviderError:
                if stores:
                    break
                raise
            for row in rows:
                if store := magnit_store(row, observed_at(response)):
                    stores[store.external_id] = (store, distance_m(latitude, longitude, store.latitude, store.longitude))
            if len(stores) >= 4:
                break
        return sorted(stores.values(), key=lambda pair: (pair[1], pair[0].external_id))
