"""Persist recipe pages, source progress and image bytes."""
from alembic import op

revision = "0002_recipes"
down_revision = "0001_catalog"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE TABLE recipe_imports (source text PRIMARY KEY, cursor text)")
    op.execute("""CREATE TABLE recipes (seq bigserial PRIMARY KEY, source text NOT NULL, external_id text NOT NULL,
               data jsonb NOT NULL, filename text, photo bytea, media_type text, UNIQUE(source, external_id))""")
    op.execute("CREATE INDEX recipe_photo ON recipes (source, filename)")


def downgrade():
    op.drop_table("recipes")
    op.drop_table("recipe_imports")
