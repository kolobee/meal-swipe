from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

Unit = Literal["g", "ml", "pc"]
Channel = Literal["pickup", "delivery", "catalog"]
Status = Literal["available", "unavailable", "auth_required", "rate_limited", "degraded"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Context(BaseModel):
    city: str | None = None
    store_id: str | None = None
    channel: Channel = "pickup"


class NutritionValues(BaseModel):
    kcal: Decimal | None = None
    protein: Decimal | None = None
    fat: Decimal | None = None
    carbs: Decimal | None = None


class NutritionInput(NutritionValues):
    basis: Literal["100g", "100ml"]
    confidence: Literal["label", "community", "demo"]


class OfferInput(BaseModel):
    store_id: str = ""
    city: str | None = None
    channel: Channel
    currency: str = "RUB"
    price_type: Literal["regular", "discount", "loyalty", "unspecified"] = "unspecified"
    current: Decimal
    regular: Decimal | None = None
    old: Decimal | None = None
    discount: Decimal | None = None
    loyalty: Decimal | None = None
    available: bool | None = None
    quantity_available: Decimal | None = None
    price_basis: Literal["pack", "kg", "l", "pc"] | None = None
    fetched_at: datetime = Field(default_factory=utcnow)


class StoreInput(BaseModel):
    external_id: str
    code: str | None = None
    city: str | None = None
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    store_type: str | None = None
    fetched_at: datetime = Field(default_factory=utcnow)


class ProductInput(BaseModel):
    external_id: str
    name: str
    brand: str | None = None
    category: str | None = None
    description: str | None = None
    ingredients: str | None = None
    image_url: str | None = None
    url: str | None = None
    quantity: Decimal | None = None
    unit: Unit | None = None
    pack_count: int | None = None
    barcodes: list[str] = Field(default_factory=list)
    nutrition: NutritionInput | None = None
    offers: list[OfferInput] = Field(default_factory=list)
    attributes: dict = Field(default_factory=dict)
    fetched_at: datetime = Field(default_factory=utcnow)
