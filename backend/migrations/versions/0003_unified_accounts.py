"""One site, with demo data isolated by immutable account identity."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()))
    # Only the shared account from an old demo deployment becomes a demo account.
    # Existing registered users keep their records and become normal real-Steam users.
    op.execute("""
        UPDATE users SET is_demo = true WHERE username = 'demo'
        AND EXISTS (SELECT 1 FROM runtime_metadata WHERE key = 'app_mode' AND value = 'demo')
    """)
    op.execute("""
        UPDATE import_jobs SET status = 'cancelled', error_code = 'STEAM_LINK_CHANGED', finished_at = now()
        WHERE status IN ('queued', 'running') AND steam_id LIKE 'demo-%'
        AND user_id IN (SELECT id FROM users WHERE NOT is_demo)
    """)
    op.execute("""
        DELETE FROM steam_links WHERE steam_id LIKE 'demo-%'
        AND user_id IN (SELECT id FROM users WHERE NOT is_demo)
    """)


def downgrade():
    op.drop_column("users", "is_demo")
