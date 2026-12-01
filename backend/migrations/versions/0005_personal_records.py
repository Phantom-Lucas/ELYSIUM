"""Persist personal records independently of platform facts."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    json_value = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    op.create_table("personal_record_sets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scope_key", sa.String(36), nullable=False),
        sa.Column("library_entry_id", sa.String(36), sa.ForeignKey("library_entries.id", ondelete="CASCADE")),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.UniqueConstraint("user_id", "scope_key"))
    op.create_index("ix_personal_record_sets_user_id", "personal_record_sets", ["user_id"])
    op.create_table("personal_record_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("record_set_id", sa.String(36), sa.ForeignKey("personal_record_sets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("value", json_value, nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("locked", sa.Boolean(), nullable=False),
        sa.Column("sources", json_value, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_personal_record_items_record_set_id", "personal_record_items", ["record_set_id"])
    op.create_table("personal_record_changes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("record_set_id", sa.String(36), sa.ForeignKey("personal_record_sets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("label", sa.String(1000), nullable=False),
        sa.Column("before", json_value, nullable=False), sa.Column("after", json_value, nullable=False),
        sa.Column("undone", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_personal_record_changes_record_set_id", "personal_record_changes", ["record_set_id"])
    op.create_table("personal_record_operations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("record_set_id", sa.String(36), sa.ForeignKey("personal_record_sets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("operation_id", sa.String(36), nullable=False),
        sa.Column("input_digest", sa.String(64), nullable=False), sa.Column("result", json_value, nullable=False),
        sa.UniqueConstraint("user_id", "operation_id"))
    op.create_index("ix_personal_record_operations_user_id", "personal_record_operations", ["user_id"])
    op.create_index("ix_personal_record_operations_record_set_id", "personal_record_operations", ["record_set_id"])
    op.create_table("personal_record_policies",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category", sa.String(64), nullable=False), sa.Column("mode", sa.String(24), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False), sa.UniqueConstraint("user_id", "category"))
    op.create_index("ix_personal_record_policies_user_id", "personal_record_policies", ["user_id"])
    op.create_table("personal_record_proposals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("record_set_id", sa.String(36), sa.ForeignKey("personal_record_sets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("payload", json_value, nullable=False), sa.Column("input_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False), sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("change_id", sa.String(36), sa.ForeignKey("personal_record_changes.id", ondelete="SET NULL")),
        sa.Column("conflicts", json_value, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_personal_record_proposals_user_id", "personal_record_proposals", ["user_id"])
    op.create_index("ix_personal_record_proposals_record_set_id", "personal_record_proposals", ["record_set_id"])


def downgrade():
    for table in ("personal_record_proposals", "personal_record_policies", "personal_record_operations",
                  "personal_record_changes", "personal_record_items", "personal_record_sets"):
        op.drop_table(table)
