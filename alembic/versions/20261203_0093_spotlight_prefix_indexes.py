"""Composite active name indexes for bounded Spotlight candidates.

Revision ID: 0093_spotlight_prefix_indexes
Revises: 0092_spotlight_name_indexes
"""

import sqlalchemy as sa

from alembic import op

revision = "0093_spotlight_prefix_indexes"
down_revision = "0092_spotlight_name_indexes"
branch_labels = None
depends_on = None

INDEXES = {
    "ix_students_spotlight_last": ["archived_at", "last_name_key", "first_name_key", "id"],
    "ix_students_spotlight_first": ["archived_at", "first_name_key", "last_name_key", "id"],
}


def upgrade() -> None:
    existing = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("students")}
    for name, columns in INDEXES.items():
        if name not in existing:
            op.create_index(name, "students", columns)


def downgrade() -> None:
    existing = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("students")}
    for name in INDEXES:
        if name in existing:
            op.drop_index(name, table_name="students")
