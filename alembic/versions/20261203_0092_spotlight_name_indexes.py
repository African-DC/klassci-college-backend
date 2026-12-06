"""Indexed directory prefixes for Spotlight, per tenant.

Revision ID: 0092_spotlight_name_indexes
Revises: 0091_attendance_uniqueness
"""

import sqlalchemy as sa

from alembic import op

revision = "0092_spotlight_name_indexes"
down_revision = "0091_attendance_uniqueness"
branch_labels = None
depends_on = None

TABLES = ("teacher_profiles", "parents")
COLUMNS = ("first_name", "last_name")


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table in TABLES:
        existing = {index["name"] for index in inspector.get_indexes(table)}
        for column in COLUMNS:
            name = f"ix_{table}_{column}"
            if name not in existing:
                op.create_index(name, table, [column])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table in TABLES:
        existing = {index["name"] for index in inspector.get_indexes(table)}
        for column in COLUMNS:
            name = f"ix_{table}_{column}"
            if name in existing:
                op.drop_index(name, table_name=table)
