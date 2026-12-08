"""Suivi du recouvrement : échanges, promesses et contestations.

Revision ID: 0100_collection_events
Revises: 0099_accountant_funding
"""

import sqlalchemy as sa

from alembic import op

revision = "0100_collection_events"
down_revision = "0099_accountant_funding"
branch_labels = None
depends_on = None

SLUG = "collections:manage"


def upgrade() -> None:
    op.create_table(
        "collection_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "student_id",
            sa.BigInteger(),
            sa.ForeignKey("students.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "kind",
            sa.Enum("contact", "promise", "dispute", name="collection_kind"),
            nullable=False,
        ),
        sa.Column(
            "channel",
            sa.Enum("call", "whatsapp", "meeting", "letter", name="collection_channel"),
            nullable=True,
        ),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("amount", sa.Numeric(15, 2), nullable=True),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.Column(
            "created_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
    )
    op.create_index("ix_collection_events_student_id", "collection_events", ["student_id"])
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "INSERT IGNORE INTO permissions (slug, name) "
            "VALUES (:slug, 'Follow up unpaid fees with families')"
        ),
        {"slug": SLUG},
    )
    bind.execute(
        sa.text(
            "INSERT IGNORE INTO role_permissions (role_id, permission_id) "
            "SELECT r.id, p.id FROM roles r CROSS JOIN permissions p "
            "WHERE r.name IN ('admin', 'director', 'accountant') AND p.slug = :slug"
        ),
        {"slug": SLUG},
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT COUNT(*) FROM collection_events")).scalar_one():
        raise RuntimeError("Downgrade refusé : des suivis de recouvrement existent.")
    bind.execute(
        sa.text(
            "DELETE rp FROM role_permissions rp JOIN permissions p ON p.id = rp.permission_id "
            "WHERE p.slug = :slug"
        ),
        {"slug": SLUG},
    )
    bind.execute(sa.text("DELETE FROM permissions WHERE slug = :slug"), {"slug": SLUG})
    op.drop_table("collection_events")
