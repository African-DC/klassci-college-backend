"""Default-off tenant Spotlight remote capability.

Revision ID: 0094_spotlight_tenant_flag
Revises: 0093_spotlight_prefix_indexes
"""

import sqlalchemy as sa

from alembic import op

revision = "0094_spotlight_tenant_flag"
down_revision = "0093_spotlight_prefix_indexes"
branch_labels = None
depends_on = None

COLUMN = "spotlight_remote_enabled"


def upgrade() -> None:
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("school_settings")}
    if COLUMN not in existing:
        op.add_column(
            "school_settings",
            sa.Column(COLUMN, sa.Boolean(), nullable=False, server_default=sa.text("0")),
        )


def downgrade() -> None:
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("school_settings")}
    if COLUMN in existing:
        op.drop_column("school_settings", COLUMN)
