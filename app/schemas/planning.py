from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.recipe_sources.base import RecommendationCursor
from app.schemas.catalog import Channel, NutritionValues, Status, StoreInput, Unit


class RetailerInfo(BaseModel):
    id: str
    name: str
    pricing_enabled: bool
    requires_store: bool
    capabilities: list[str]
    channels: list[Channel]
    default_store_id: str | None
    default_store_label: str | None
    unavailable_reason: str | None
    is_store: bool
    status: Status
    detail: str
    checked_at: datetime | None
    operations: dict[str, "PricingStatus"]


class RetailersResponse(BaseModel):
    items: list[RetailerInfo]


class PricingStatus(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: Status
    detail: str | None = None
    name: str | None = None
    store_id: str | None = None
    channel: Channel | None = None
    source: str | None = None
    retailer: str | None = None
    recipe_id: str | None = None
    checked_at: datetime | None = None
    retry_after: float | None = None


class NearbyRequest(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    limit: int = Field(default=5, ge=1, le=10)


class NearbyStore(StoreInput):
    distance_m: int = Field(ge=0)


class NearbyRetailer(BaseModel):
    retailer: str
    name: str
    status: PricingStatus
    items: list[NearbyStore]


class NearbyResponse(BaseModel):
    retailers: list[NearbyRetailer]


class NutritionCoverage(BaseModel):
    ingredients: int
    fields: dict[str, int]


class IngredientOffer(BaseModel):
    model_config = ConfigDict(extra="allow")

    source: str | None = None
    sku: str | None = None
    product_name: str | None = None
    cost: Decimal | None = None
    purchase_cost: Decimal | None = None
    stale: bool = False
    fetched_at: datetime | None = None
    nutrition: NutritionValues | None = None


class RecipeIngredientInfo(IngredientOffer):
    analysis_note: str | None = None
    search_name: str | None = None
    price_estimated: bool = False
    estimate_source: Literal["local_model", "catalog_average"] | None = None
    estimate_samples: int = 0
    estimate_per_100: Decimal | None = None
    reference_unit: Literal["g", "ml"] | None = None
    home_amount: Decimal = Decimal(0)
    needed_amount: Decimal | None = None
    incremental_purchase_cost: Decimal | None = None
    name: str
    original_name: str | None = None
    quantity: str | None = None
    original_quantity: str | None = None
    amount: Decimal | None = None
    unit: Unit | None = None
    included: bool = True
    usage: Literal["ingredient", "frying_oil"] = "ingredient"
    reason: str | None = None
    offers: list[IngredientOffer] = Field(default_factory=list)


class RecipeCard(BaseModel):
    analysis_status: Literal["pending", "ready"] | None = None
    price_estimated: bool = False
    partial_price: bool = False
    over_budget: bool = False
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    source: str | None = None
    original_name: str | None = None
    category: str | None = None
    image_url: str | None = None
    original_image_url: str | None = None
    url: str | None = None
    instruction_steps: list[str] = Field(default_factory=list)
    original_instruction_steps: list[str] = Field(default_factory=list)
    translation_status: Literal["original", "machine", "partial", "reviewed"] | None = None
    ingredients: list[RecipeIngredientInfo] = Field(default_factory=list)
    currency: str | None = None
    servings: int | None = Field(default=None, gt=0)
    price: Decimal | None = None
    price_scope: Literal["recipe", "serving"] | None = None
    used_cost: Decimal | None = None
    purchase_cost: Decimal | None = None
    incremental_purchase_cost: Decimal | None = None
    nutrition: NutritionValues | None = None
    partial_nutrition: NutritionValues | None = None
    nutrition_scope: Literal["recipe", "serving"] | None = None
    nutrition_coverage: NutritionCoverage | None = None
    nutrition_estimated: bool = False
    nutrition_notes: list[str] = Field(default_factory=list)
    store_totals: dict[str, Decimal | None] = Field(default_factory=dict)
    store_purchase_totals: dict[str, Decimal | None] = Field(default_factory=dict)
    stale: bool = False


class ComparisonResponse(RecipeCard):
    stores: dict[str, PricingStatus]
    errors: list[PricingStatus]


class PlanResponse(BaseModel):
    mode: Literal["demo", "catalog"]
    period: Literal["day", "week"]
    budget: Decimal
    spent: Decimal | None
    used_cost: Decimal | None = None
    remaining: Decimal | None
    accepted: list[RecipeCard]
    recommendations: list[RecipeCard]
    missing_prices: list[str]
    errors: list[PricingStatus]
    stores: dict[str, PricingStatus]
    source: str | None = None
    source_name: str | None = None
    source_language: str | None = None
    next_cursor: RecommendationCursor | None = None
