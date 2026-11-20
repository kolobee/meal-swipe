import re

import httpx

from app.core.normalize import NUMBER, gtin, money, name_key, number, quantity, text, url
from app.providers.base import Provider, ProviderError
from app.providers.http import Transport
from app.providers.mcp_http import McpClient
from app.schemas.catalog import Context, NutritionInput, OfferInput, ProductInput, StoreInput


def parse_nutrition(properties: dict) -> NutritionInput | None:
    for key, raw in properties.items():
        basis = re.search(r"100\s*(г|мл)\b", key.lower())
        if not basis or "ценность" not in key.lower() or not isinstance(raw, str):
            continue
        rows = [text(line) for line in re.split(r"<br\s*/?>|\r?\n", raw, flags=re.I)]
        profiles = []
        for row in filter(None, rows):
            values = {}
            for field, keyword in {"protein": "белки", "fat": "жиры", "carbs": "углеводы"}.items():
                match = re.search(rf"{keyword}\s*[:\-]?\s*({NUMBER})\s*г\b", row, flags=re.I)
                values[field] = number(match[1]) if match else None
            kcal = re.search(rf"({NUMBER})\s*ккал", row, flags=re.I)
            values["kcal"] = number(kcal[1]) if kcal else None
            if any(value is not None for value in values.values()):
                profiles.append(values)
        if profiles and all(profile == profiles[0] for profile in profiles):
            return NutritionInput(basis={"г": "100g", "мл": "100ml"}[basis[1]], confidence="label", **profiles[0])
    return None


def normalize_product(raw: dict, stamp, known_barcode=None) -> ProductInput | None:
    identifier, name = raw.get("id"), text(raw.get("name"))
    if not identifier or not name:
        return None
    properties = {prop["name"]: prop.get("value") for prop in raw.get("properties") or []
                  if isinstance(prop, dict) and isinstance(prop.get("name"), str)}
    weight = raw.get("weight") or {}
    amount, unit = quantity(weight.get("value"), weight.get("unit"))
    sale_unit = name_key(raw.get("unit") or "")
    categories = raw.get("category") or []
    images = raw.get("images") or []
    price = raw.get("price") or {}
    old, current = money(price.get("old")), money(price.get("current"))
    discount_info = name_key(price.get("discount_info") or "")
    is_loyalty = "карт" in discount_info or "лояльн" in discount_info
    offers = []
    if current is not None:
        discounted = old is not None and old > current
        price_type = "loyalty" if is_loyalty else "discount" if discounted else "unspecified"
        price_basis = {"шт": "pack" if amount else "pc", "кг": "kg", "л": "l"}.get(sale_unit)
        offers.append(OfferInput(
            channel="catalog", currency=price.get("currency") or "RUB", price_type=price_type,
            current=current, old=old, discount=current if discounted and not is_loyalty else None,
            regular=old if is_loyalty and discounted else None, loyalty=current if is_loyalty else None,
            price_basis=price_basis, fetched_at=stamp,
        ))
    return ProductInput(
        external_id=str(identifier), name=name, brand=text(raw.get("brand")),
        category=text(categories[0].get("name")) if categories else None,
        description=text(raw.get("description")), ingredients=text(properties.get("Состав")),
        image_url=url(images[0].get("large") or images[0].get("medium")) if images else None,
        url=url(raw.get("url")), quantity=amount, unit=unit,
        barcodes=list(dict.fromkeys(code for val in (known_barcode, raw.get("barcode")) if (code := gtin(val)))),
        nutrition=parse_nutrition(properties), offers=offers,
        attributes={"properties": properties, "catalog_sale_unit": raw.get("unit"), "discount_info": price.get("discount_info")},
        fetched_at=stamp,
    )


class VkusVillProvider(Provider):
    id, name = "vkusvill", "ВкусВилл"
    global_catalog_only = True
    capabilities = frozenset({"search", "product", "offers", "discounts", "barcode", "nutrition", "stores"})

    def __init__(self, client: httpx.AsyncClient, blocked=None):
        super().__init__(blocked)
        self.mcp = McpClient(Transport(client, interval=1.05))

    async def read(self, tool, arguments, *, missing=False):
        payload, stamp = await self.mcp.call(tool, arguments)
        if payload.get("ok") is True and isinstance(payload.get("data"), dict):
            return payload["data"], stamp
        error = payload.get("error") or {}
        status = error.get("http_status")
        message = error.get("message") or ""
        if missing and (status == 404 or (status == 400 and "не найден" in message.lower())):
            return None, stamp
        if status in (401, 403):
            raise ProviderError("auth_required", f"MCP HTTP {status}")
        if status == 429:
            raise ProviderError("rate_limited", "MCP HTTP 429")
        raise ProviderError("degraded", f"ВкусВилл MCP: {error.get('code', 'неизвестный формат')}")

    @staticmethod
    def public_context(context):
        if context.city or context.store_id:
            raise ProviderError("auth_required", "Публичный каталог ВкусВилла не привязан к адресу или магазину")

    async def search_products(self, query: str, context: Context, limit: int) -> list[ProductInput]:
        self.require("search")
        self.public_context(context)
        data, stamp = await self.read("vkusvill_products_search", {"q": query, "limit": min(limit, 10), "mode": "full", "vvonly": 0})
        return [item for row in data["items"] if (item := normalize_product(row, stamp))]

    async def get_product(self, product_id: str, context: Context) -> ProductInput | None:
        self.require("product")
        self.public_context(context)
        if not re.fullmatch(r"[1-9][0-9]{0,8}", product_id):
            return None
        data, stamp = await self.read("vkusvill_product_details", {"id": int(product_id)}, missing=True)
        return normalize_product(data.get("product", data), stamp) if data else None

    async def get_barcode(self, barcode: str, context: Context) -> ProductInput | None:
        self.require("barcode")
        self.public_context(context)
        if not gtin(barcode) or len(barcode) != 13:
            return None
        data, stamp = await self.read("vkusvill_product_barcode", {"barcode": barcode}, missing=True)
        return normalize_product(data.get("product", data), stamp, barcode) if data else None

    async def get_stores(self, region: str | None) -> list[StoreInput]:
        self.require("stores")
        data, stamp = await self.read("vkusvill_shops", {"page": 1})
        rows = data["items"]
        if region:
            key = name_key(region)
            rows = [row for row in rows if any(key == name_key(str(row.get(field) or "")) for field in ("city", "region"))]
        return [StoreInput(
            external_id=str(row["id"]), code=str(row["id"]), city=text(row.get("city")),
            address=text(row.get("address")), latitude=number(row.get("lat")),
            longitude=row.get("lon"), fetched_at=stamp,
        ) for row in rows]

    async def discounts(self, query, page=1):
        self.require("discounts")
        data, stamp = await self.read("vkusvill_products_discount", {"q": query, "page": page})
        return [item for row in data["items"] if (item := normalize_product(row, stamp))]

