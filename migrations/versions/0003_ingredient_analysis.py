"""Cache validated local ingredient analysis independently from recipe imports."""
from alembic import op

revision = "0003_ingredient_analysis"
down_revision = "0002_recipes"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""ALTER TABLE recipes ADD COLUMN ingredient_analysis jsonb,
               ADD COLUMN analysis_version text, ADD COLUMN analysis_retry_at timestamptz""")


def downgrade():
    op.execute("ALTER TABLE recipes DROP COLUMN analysis_retry_at, DROP COLUMN analysis_version, DROP COLUMN ingredient_analysis")
