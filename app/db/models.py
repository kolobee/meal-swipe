from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, Text, UniqueConstraint, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Product(Base):
    __tablename__ = "products"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text)
    name_key: Mapped[str] = mapped_column(Text, index=True)
    brand: Mapped[str | None] = mapped_column(Text)
    brand_key: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    ingredients: Mapped[str | None] = mapped_column(Text)
    image_url: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    unit: Mapped[str | None] = mapped_column(Text)
    pack_count: Mapped[int | None]
    sources: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class Retailer(Base):
    __tablename__ = "retailers"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    is_store: Mapped[bool]


class ProductBarcode(Base):
    __tablename__ = "product_barcodes"

    product_id: Mapped[UUID] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    code: Mapped[str] = mapped_column(Text, primary_key=True, index=True)
    gtin14: Mapped[str] = mapped_column(Text, index=True)
    source: Mapped[str] = mapped_column(ForeignKey("retailers.id"), primary_key=True)
    barcode_type: Mapped[str] = mapped_column(Text)


class Store(Base):
    __tablename__ = "stores"

    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.id"), primary_key=True)
    external_id: Mapped[str] = mapped_column(Text, primary_key=True, index=True)
    code: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(Text, index=True)
    address: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[float | None]
    longitude: Mapped[float | None]
    store_type: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RetailerProduct(Base):
    __tablename__ = "retailer_products"

    id: Mapped[int] = mapped_column(primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.id"), index=True)
    external_id: Mapped[str] = mapped_column(Text)
    product_id: Mapped[UUID] = mapped_column(ForeignKey("products.id"), index=True)
    catalog_name: Mapped[str] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[dict] = mapped_column(JSONB)
    match_source: Mapped[str] = mapped_column(Text)
    match_confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    __table_args__ = (UniqueConstraint("retailer_id", "external_id"),)


class Nutrition(Base):
    __tablename__ = "nutrition"

    product_id: Mapped[UUID] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    source: Mapped[str] = mapped_column(ForeignKey("retailers.id"), primary_key=True)
    basis: Mapped[str] = mapped_column(Text)
    kcal: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    protein: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    fat: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    carbs: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    confidence: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Offer(Base):
    __tablename__ = "offers"

    id: Mapped[int] = mapped_column(primary_key=True)
    retailer_product_id: Mapped[int] = mapped_column(ForeignKey("retailer_products.id"), index=True)
    store_id: Mapped[str] = mapped_column(Text, index=True)
    city: Mapped[str | None] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(Text)
    price_type: Mapped[str] = mapped_column(Text)
    current: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    regular: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    old: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    discount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    loyalty: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    available: Mapped[bool | None]
    quantity_available: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    price_basis: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    __table_args__ = (UniqueConstraint("retailer_product_id", "store_id", "channel"),)


class PriceHistory(Base):
    __tablename__ = "price_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    offer_id: Mapped[int] = mapped_column(ForeignKey("offers.id"))
    prices: Mapped[dict] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index("ix_price_history_offer_time", "offer_id", "fetched_at"),)


class SyncJob(Base):
    __tablename__ = "sync_jobs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    provider: Mapped[str] = mapped_column(ForeignKey("retailers.id"))
    kind: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    target: Mapped[dict] = mapped_column(JSONB)
    processed: Mapped[int]
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int]


class MatchCandidate(Base):
    __tablename__ = "match_candidates"

    retailer_product_id: Mapped[int] = mapped_column(ForeignKey("retailer_products.id"), primary_key=True)
    candidate_id: Mapped[UUID] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    source: Mapped[str] = mapped_column(Text)
    confidence: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    state: Mapped[str] = mapped_column(Text, default="pending")
