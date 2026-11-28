"""Persist translated cooking instructions independently of shopping estimates."""
from alembic import op

revision = "0005_recipe_step_translations"
down_revision = "0004_accounts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE recipe_step_translations (
        source text NOT NULL, external_id text NOT NULL, revision text NOT NULL,
        steps jsonb NOT NULL CHECK (jsonb_typeof(steps) = 'object'),
        PRIMARY KEY (source, external_id, revision),
        FOREIGN KEY (source, external_id) REFERENCES recipes(source, external_id) ON DELETE CASCADE
    )""")


def downgrade():
    op.drop_table("recipe_step_translations")
