"""Short-lived Steam lists for selecting games before importing."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("import_jobs", sa.Column("selection_digest", sa.String(64), nullable=True))
    op.create_table(
        "steam_import_previews",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("steam_id", sa.String(20), nullable=False),
        sa.Column("link_revision", sa.String(36), nullable=False),
        sa.Column("credential_stamp", sa.String(64), nullable=False),
        sa.Column("games", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_steam_import_previews_user_id", "steam_import_previews", ["user_id"])
    op.create_index("ix_steam_import_previews_expires_at", "steam_import_previews", ["expires_at"])


def downgrade():
    op.drop_table("steam_import_previews")
    op.drop_column("import_jobs", "selection_digest")
