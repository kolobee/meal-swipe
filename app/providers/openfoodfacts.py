import re

import httpx

from app.core.normalize import gtin, number, pack_label, quantity, text, url
from app.providers.base import Provider, ProviderError
from app.providers.http import Transport, object_json, observed_at
from app.schemas.catalog import Context, NutritionInput, ProductInput

FIELDS = ("code,product_name,product_name_ru,brands,categories,quantity,product_quantity,"
          "product_quantity_unit,nutrition_data_per,nutriments,ingredients_text,ingredients_text_ru,image_url")
NUTRIENTS = {"kcal": "energy-kcal", "protein": "proteins", "fat": "fat", "carbs": "carbohydrates"}


def normalize_product(raw: dict, fetched_at) -> ProductInput | None:
    code = gtin(raw.get("code"))
    name = text(raw.get("product_name_ru")) or text(raw.get("product_name"))
    if not code or not name:
        return None
    amount, unit, pack_count = pack_label(raw.get("quantity"))
    if amount is None:
        amount, unit = quantity(raw.get("product_quantity"), raw.get("product_quantity_unit"))
    nutriments = raw.get("nutriments") or {}
    basis = raw.get("nutrition_data_per")
    if basis not in ("100g", "100ml"):
        basis = None
    values = {field: number(nutriments.get(f"{key}_100g")) for field, key in NUTRIENTS.items()}
    nutrition = NutritionInput(basis=basis, confidence="community", **values) if basis and any(
        val is not None for val in values.values()
    ) else None
    return ProductInput(
        external_id=code, name=name, brand=text(raw.get("brands")), category=text(raw.get("categories")),
        ingredients=text(raw.get("ingredients_text_ru")) or text(raw.get("ingredients_text")),
        image_url=url(raw.get("image_url")), url=f"https://world.openfoodfacts.org/product/{code}",
        quantity=amount, unit=unit, pack_count=pack_count, barcodes=[code],
        nutrition=nutrition, fetched_at=fetched_at, attributes={"quantity_label": raw.get("quantity")},
    )


class OpenFoodFactsProvider(Provider):
    id, name, is_store = "openfoodfacts", "Open Food Facts", False
    capabilities = frozenset({"search", "product", "barcode", "nutrition"})

    def __init__(self, client: httpx.AsyncClient, search_client: httpx.AsyncClient, blocked=None):
        super().__init__(blocked)
        self.lookup = Transport(client, interval=4.1)
        self.search = Transport(search_client, interval=6.1)

    async def get_barcode(self, barcode: str, context: Context) -> ProductInput | None:
        self.require("barcode")
        if not gtin(barcode):
            return None
        response = await self.lookup.request("GET", f"/api/v3/product/{barcode}", params={"fields": FIELDS}, ttl=300)
        if response.status_code == 404:
            return None
        payload = object_json(response)
        if not isinstance(payload.get("product"), dict):
            raise ProviderError("degraded", "Ответ OFF не содержит карточку")
        return normalize_product(payload["product"], observed_at(response))

    async def get_product(self, product_id: str, context: Context) -> ProductInput | None:
        return await self.get_barcode(product_id, context)

    async def search_products(self, query: str, context: Context, limit: int) -> list[ProductInput]:
        self.require("search")
        if gtin(query):
            product = await self.get_barcode(query, context)
            return [product] if product else []
        params = {
            "q": query, "page_size": limit, "fields": FIELDS,
        }
        if re.search(r"[\u0400-\u04ff]", query):
            params["langs"] = "ru"
        response = await self.search.request("GET", "/search", params=params, ttl=300)
        items = object_json(response).get("hits")
        if not isinstance(items, list):
            raise ProviderError("degraded", "Ответ поиска OFF не содержит hits")
        stamp = observed_at(response)
        return [product for row in items if isinstance(row, dict) if (product := normalize_product(row, stamp))]
