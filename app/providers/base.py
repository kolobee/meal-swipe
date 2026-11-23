from app.schemas.catalog import Context, OfferInput, ProductInput, Status, StoreInput, utcnow


class ProviderError(Exception):
    def __init__(self, status: Status, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class Provider:
    id = ""
    name = ""
    is_store = True
    requires_store = False
    global_catalog_only = False
    default_store_id: str | None = None
    default_store_label: str | None = None
    price_channels: tuple[str, ...] | None = None
    capabilities: frozenset[str] = frozenset()

    def __init__(self, blocked: str | None = None):
        self.blocked = blocked
        self.status: Status = "unavailable"
        self.detail = blocked or "Ожидается первый запрос"
        self.checked_at = None
        self.checks = {}

    def mark(self, status: Status, detail: str, operation: str):
        self.status, self.detail, self.checked_at = status, detail, utcnow()
        self.checks[operation] = {"status": status, "detail": detail, "checked_at": self.checked_at}

    def require(self, method: str):
        if self.blocked or method not in self.capabilities:
            raise ProviderError("unavailable", self.blocked or f"Метод {method} недоступен")

    async def search_products(self, query: str, context: Context, limit: int) -> list[ProductInput]:
        self.require("search")
        raise NotImplementedError

    async def get_product(self, product_id: str, context: Context) -> ProductInput | None:
        self.require("product")
        raise NotImplementedError

    async def get_barcode(self, barcode: str, context: Context) -> ProductInput | None:
        self.require("barcode")
        raise NotImplementedError

    async def get_offers(self, product_id: str, context: Context) -> list[OfferInput]:
        self.require("offers")
        product = await self.get_product(product_id, context)
        return product.offers if product else []

    async def get_stores(self, region: str | None) -> list[StoreInput]:
        self.require("stores")
        raise NotImplementedError

    async def nearby_stores(self, latitude: float, longitude: float) -> list[tuple[StoreInput, int]]:
        self.require("nearby")
        raise NotImplementedError

    def price_channel(self, channel):
        return "catalog" if self.price_channels == ("catalog",) else channel

    def retailer_info(self):
        return {
            "pricing_enabled": not self.blocked and "search" in self.capabilities,
            "requires_store": self.requires_store,
            "default_store_id": self.default_store_id, "default_store_label": self.default_store_label,
            "channels": self.price_channels or (["pickup", "delivery"] if self.requires_store else ["catalog"]),
            "unavailable_reason": self.blocked if self.blocked else None,
        }

    async def health_check(self) -> dict:
        return {
            "id": self.id, "name": self.name, "is_store": self.is_store,
            "status": self.status, "detail": self.detail, "checked_at": self.checked_at,
            "operations": self.checks.copy(),
            "capabilities": sorted(self.capabilities) if not self.blocked else [],
        }
