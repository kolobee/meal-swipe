from alembic import op

revision = "0004_accounts"
down_revision = "0003_ingredient_analysis"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE accounts (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, login text NOT NULL UNIQUE,
        password_hash text NOT NULL, plan jsonb NOT NULL DEFAULT '{}', revision bigint NOT NULL DEFAULT 0)""")
    op.execute("""CREATE TABLE account_sessions (
        digest text PRIMARY KEY, account_id bigint NOT NULL REFERENCES accounts ON DELETE CASCADE,
        expires_at timestamptz NOT NULL)""")
    op.execute("CREATE INDEX account_sessions_expiry ON account_sessions(expires_at)")


def downgrade():
    op.drop_table("account_sessions")
    op.drop_table("accounts")
