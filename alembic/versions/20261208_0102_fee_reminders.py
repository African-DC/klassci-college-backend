"""Relances d'impayés : réglages et file d'envoi.

Revision ID: 0102_fee_reminders
Revises: 0101_funding_surplus_policy
"""

import sqlalchemy as sa

from alembic import op

revision = "0102_fee_reminders"
down_revision = "0101_funding_surplus_policy"
branch_labels = None
depends_on = None

SLUG = "collections:remind"
TABLE = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


def upgrade() -> None:
    op.create_table(
        "reminder_policies",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("auto_enabled", sa.Boolean(), nullable=False),
        sa.Column("min_days_late", sa.Integer(), nullable=False),
        sa.Column("min_amount", sa.Integer(), nullable=False),
        sa.Column("gap_days", sa.Integer(), nullable=False),
        sa.Column("send_from_hour", sa.Integer(), nullable=False),
        sa.Column("send_until_hour", sa.Integer(), nullable=False),
        sa.Column("message", sa.String(600), nullable=False),
        sa.Column("whatsapp_template_key", sa.String(100), nullable=True),
        sa.Column("last_auto_run_on", sa.Date(), nullable=True),
        **TABLE,
    )
    op.create_table(
        "fee_reminders",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "enrollment_id",
            sa.BigInteger(),
            sa.ForeignKey("enrollments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "parent_id",
            sa.BigInteger(),
            sa.ForeignKey("parents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("channel", sa.Enum("email", "whatsapp", name="reminder_channel"), nullable=False),
        sa.Column(
            "status",
            sa.Enum("queued", "sent", "skipped", "failed", name="reminder_status"),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("frozen_content", sa.JSON(), nullable=True),
        sa.Column("idempotency_key", sa.String(64), nullable=False, unique=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("outcome", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column(
            "created_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        **TABLE,
    )
    op.create_index("ix_fee_reminders_enrollment_id", "fee_reminders", ["enrollment_id"])
    op.create_index("ix_fee_reminders_due", "fee_reminders", ["status", "next_attempt_at"])
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "INSERT IGNORE INTO permissions (slug, name) "
            "VALUES (:slug, 'Send unpaid fee reminders to families')"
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
    if bind.execute(sa.text("SELECT COUNT(*) FROM fee_reminders")).scalar_one():
        raise RuntimeError("Downgrade refusé : des relances existent.")
    bind.execute(
        sa.text(
            "DELETE rp FROM role_permissions rp JOIN permissions p ON p.id = rp.permission_id "
            "WHERE p.slug = :slug"
        ),
        {"slug": SLUG},
    )
    bind.execute(sa.text("DELETE FROM permissions WHERE slug = :slug"), {"slug": SLUG})
    op.drop_table("fee_reminders")
    op.drop_table("reminder_policies")
