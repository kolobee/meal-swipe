"""Initial PostgreSQL schema for the product and offer catalog."""

from alembic import op

revision = "0001_catalog"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
CREATE TABLE products (
    id UUID NOT NULL, 
    name TEXT NOT NULL, 
    name_key TEXT NOT NULL, 
    brand TEXT, 
    brand_key TEXT, 
    category TEXT, 
    description TEXT, 
    ingredients TEXT, 
    image_url TEXT, 
    quantity NUMERIC(14, 4), 
    unit TEXT, 
    pack_count INTEGER, 
    sources JSONB NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id)
)
    """)
    op.execute("""
CREATE INDEX ix_products_name_key ON products (name_key)
    """)
    op.execute("""
CREATE INDEX ix_products_updated_at ON products (updated_at)
    """)
    op.execute("""
CREATE TABLE retailers (
    id TEXT NOT NULL, 
    name TEXT NOT NULL, 
    is_store BOOLEAN NOT NULL, 
    PRIMARY KEY (id)
)
    """)
    op.execute("""
CREATE TABLE nutrition (
    product_id UUID NOT NULL, 
    source TEXT NOT NULL, 
    basis TEXT NOT NULL, 
    kcal NUMERIC(12, 4), 
    protein NUMERIC(12, 4), 
    fat NUMERIC(12, 4), 
    carbs NUMERIC(12, 4), 
    confidence TEXT NOT NULL, 
    fetched_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (product_id, source), 
    FOREIGN KEY(product_id) REFERENCES products (id) ON DELETE CASCADE, 
    FOREIGN KEY(source) REFERENCES retailers (id)
)
    """)
    op.execute("""
CREATE INDEX ix_nutrition_fetched_at ON nutrition (fetched_at)
    """)
    op.execute("""
CREATE TABLE product_barcodes (
    product_id UUID NOT NULL, 
    code TEXT NOT NULL, 
    gtin14 TEXT NOT NULL, 
    source TEXT NOT NULL, 
    barcode_type TEXT NOT NULL, 
    PRIMARY KEY (product_id, code, source), 
    FOREIGN KEY(product_id) REFERENCES products (id) ON DELETE CASCADE, 
    FOREIGN KEY(source) REFERENCES retailers (id)
)
    """)
    op.execute("""
CREATE INDEX ix_product_barcodes_code ON product_barcodes (code)
    """)
    op.execute("""
CREATE INDEX ix_product_barcodes_gtin14 ON product_barcodes (gtin14)
    """)
    op.execute("""
CREATE TABLE retailer_products (
    id SERIAL NOT NULL, 
    retailer_id TEXT NOT NULL, 
    external_id TEXT NOT NULL, 
    product_id UUID NOT NULL, 
    catalog_name TEXT NOT NULL, 
    url TEXT, 
    attributes JSONB NOT NULL, 
    match_source TEXT NOT NULL, 
    match_confidence NUMERIC(4, 3), 
    fetched_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    UNIQUE (retailer_id, external_id), 
    FOREIGN KEY(retailer_id) REFERENCES retailers (id), 
    FOREIGN KEY(product_id) REFERENCES products (id)
)
    """)
    op.execute("""
CREATE INDEX ix_retailer_products_fetched_at ON retailer_products (fetched_at)
    """)
    op.execute("""
CREATE INDEX ix_retailer_products_product_id ON retailer_products (product_id)
    """)
    op.execute("""
CREATE INDEX ix_retailer_products_retailer_id ON retailer_products (retailer_id)
    """)
    op.execute("""
CREATE TABLE stores (
    retailer_id TEXT NOT NULL, 
    external_id TEXT NOT NULL, 
    code TEXT, 
    city TEXT, 
    address TEXT, 
    latitude FLOAT, 
    longitude FLOAT, 
    store_type TEXT, 
    fetched_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (retailer_id, external_id), 
    FOREIGN KEY(retailer_id) REFERENCES retailers (id)
)
    """)
    op.execute("""
CREATE INDEX ix_stores_city ON stores (city)
    """)
    op.execute("""
CREATE INDEX ix_stores_external_id ON stores (external_id)
    """)
    op.execute("""
CREATE TABLE sync_jobs (
    id UUID NOT NULL, 
    provider TEXT NOT NULL, 
    kind TEXT NOT NULL, 
    state TEXT NOT NULL, 
    target JSONB NOT NULL, 
    processed INTEGER NOT NULL, 
    error TEXT, 
    started_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    finished_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    duration_ms INTEGER NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(provider) REFERENCES retailers (id)
)
    """)
    op.execute("""
CREATE INDEX ix_sync_jobs_started_at ON sync_jobs (started_at)
    """)
    op.execute("""
CREATE TABLE match_candidates (
    retailer_product_id INTEGER NOT NULL, 
    candidate_id UUID NOT NULL, 
    source TEXT NOT NULL, 
    confidence NUMERIC(4, 3) NOT NULL, 
    state TEXT NOT NULL, 
    PRIMARY KEY (retailer_product_id, candidate_id), 
    FOREIGN KEY(retailer_product_id) REFERENCES retailer_products (id), 
    FOREIGN KEY(candidate_id) REFERENCES products (id) ON DELETE CASCADE
)
    """)
    op.execute("""
CREATE TABLE offers (
    id SERIAL NOT NULL, 
    retailer_product_id INTEGER NOT NULL, 
    store_id TEXT NOT NULL, 
    city TEXT, 
    channel TEXT NOT NULL, 
    currency TEXT NOT NULL, 
    price_type TEXT NOT NULL, 
    current NUMERIC(14, 2) NOT NULL, 
    regular NUMERIC(14, 2), 
    "old" NUMERIC(14, 2), 
    discount NUMERIC(14, 2), 
    loyalty NUMERIC(14, 2), 
    available BOOLEAN, 
    quantity_available NUMERIC(14, 4), 
    price_basis TEXT, 
    fetched_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    UNIQUE (retailer_product_id, store_id, channel), 
    FOREIGN KEY(retailer_product_id) REFERENCES retailer_products (id)
)
    """)
    op.execute("""
CREATE INDEX ix_offers_fetched_at ON offers (fetched_at)
    """)
    op.execute("""
CREATE INDEX ix_offers_retailer_product_id ON offers (retailer_product_id)
    """)
    op.execute("""
CREATE INDEX ix_offers_store_id ON offers (store_id)
    """)
    op.execute("""
CREATE TABLE price_history (
    id SERIAL NOT NULL, 
    offer_id INTEGER NOT NULL, 
    prices JSONB NOT NULL, 
    fetched_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(offer_id) REFERENCES offers (id)
)
    """)
    op.execute("""
CREATE INDEX ix_price_history_offer_time ON price_history (offer_id, fetched_at)
    """)


def downgrade():
    op.drop_table("price_history")
    op.drop_table("offers")
    op.drop_table("match_candidates")
    op.drop_table("sync_jobs")
    op.drop_table("stores")
    op.drop_table("retailer_products")
    op.drop_table("product_barcodes")
    op.drop_table("nutrition")
    op.drop_table("retailers")
    op.drop_table("products")
