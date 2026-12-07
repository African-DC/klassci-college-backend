"""Politique de validation et métadonnées historiques des versements.

Revision ID: 0097_funding_policy
Revises: 0096_funding_catalog
"""

import sqlalchemy as sa

from alembic import op

revision = "0097_funding_policy"
down_revision = "0096_funding_catalog"
branch_labels = None
depends_on = None

PERMISSIONS = (
    ("funding:policy:read", "Read funding validation policy"),
    ("funding:policy:update", "Configure funding validation policy"),
    ("funding:validate", "Validate institutional payments"),
    ("funding:validate:self", "Authorize own institutional payment"),
    ("payments:method:institutional_funding", "Record institutional payments"),
)


def upgrade() -> None:
    op.add_column(
        "school_settings",
        sa.Column("funding_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.execute(
        "ALTER TABLE payments MODIFY COLUMN method "
        "ENUM('cash','wave','mtn_momo','orange_money','moov_money','bank_transfer',"
        "'cheque','institutional_funding','mobile_money') NOT NULL"
    )
    op.add_column("payments", sa.Column("funding_request_hash", sa.String(64), nullable=True))
    op.add_column("payments", sa.Column("funding_validation_reason", sa.String(500), nullable=True))
    op.add_column("school_settings", sa.Column("funding_validation_required", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("school_settings", sa.Column("funding_allow_self_validation", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("payments", sa.Column("funding_organization_id", sa.BigInteger(), nullable=True))
    op.add_column("payments", sa.Column("funding_organization_name", sa.String(255), nullable=True))
    op.add_column("payments", sa.Column("funding_category_name", sa.String(150), nullable=True))
    op.add_column("payments", sa.Column("funding_validated_by", sa.BigInteger(), nullable=True))
    op.add_column("payments", sa.Column("funding_validated_at", sa.DateTime(), nullable=True))
    op.create_index("ix_payments_funding_organization_id", "payments", ["funding_organization_id"])
    op.create_foreign_key("fk_payments_funding_organization", "payments", "funding_organizations", ["funding_organization_id"], ["id"], ondelete="RESTRICT")
    bind = op.get_bind()
    for slug, name in PERMISSIONS:
        bind.execute(sa.text("INSERT IGNORE INTO permissions (slug, name) VALUES (:slug, :name)"), {"slug": slug, "name": name})
        if slug not in ("funding:validate:self", "payments:method:institutional_funding"):
            bind.execute(sa.text("INSERT IGNORE INTO role_permissions (role_id, permission_id) SELECT r.id, p.id FROM roles r CROSS JOIN permissions p WHERE r.name IN ('admin', 'director') AND p.slug = :slug"), {"slug": slug})


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT COUNT(*) FROM payments WHERE funding_organization_id IS NOT NULL OR method = 'institutional_funding'")).scalar_one():
        raise RuntimeError("Downgrade refusé : des versements institutionnels existent.")
    for slug, _ in PERMISSIONS:
        bind.execute(sa.text("DELETE FROM permissions WHERE slug = :slug"), {"slug": slug})
    op.drop_constraint("fk_payments_funding_organization", "payments", type_="foreignkey")
    op.drop_index("ix_payments_funding_organization_id", table_name="payments")
    for col in ("funding_validated_at", "funding_validated_by", "funding_category_name", "funding_organization_name", "funding_organization_id"):
        op.drop_column("payments", col)
    op.drop_column("school_settings", "funding_allow_self_validation")
    op.drop_column("school_settings", "funding_validation_required")
    op.drop_column("school_settings", "funding_enabled")
    op.drop_column("payments", "funding_validation_reason")
    op.drop_column("payments", "funding_request_hash")
    op.execute(
        "ALTER TABLE payments MODIFY COLUMN method "
        "ENUM('cash','wave','mtn_momo','orange_money','moov_money','bank_transfer',"
        "'cheque','mobile_money') NOT NULL"
    )
