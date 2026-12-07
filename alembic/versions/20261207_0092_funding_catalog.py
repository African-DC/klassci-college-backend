"""Catalogue des financeurs, sans modification des écritures financières.

Revision ID: 0092_funding_catalog
Revises: 0091_attendance_uniqueness
"""

import sqlalchemy as sa

from alembic import op

revision = "0092_funding_catalog"
down_revision = "0091_attendance_uniqueness"
branch_labels = None
depends_on = None

PERMISSIONS = (
    ("funding:read", "View funding catalogue"),
    ("funding:create", "Create funding catalogue entries"),
    ("funding:update", "Edit funding catalogue entries"),
    ("funding:archive", "Archive or reactivate funding catalogue entries"),
)


def _common_columns(name_length: int) -> list:
    return [
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(name_length), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    ]


def upgrade() -> None:
    op.create_table("funding_categories", *_common_columns(150))
    op.create_index("ix_funding_categories_active", "funding_categories", ["active"])
    op.create_table(
        "funding_organizations",
        *_common_columns(255),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("phone", sa.String(50)),
        sa.Column("email", sa.String(254)),
        sa.Column("address", sa.String(255)),
        sa.Column("contact_name", sa.String(255)),
        sa.Column("notes", sa.Text()),
        sa.ForeignKeyConstraint(["category_id"], ["funding_categories.id"], ondelete="RESTRICT"),
    )
    op.create_index("ix_funding_organizations_active", "funding_organizations", ["active"])
    op.create_index("ix_funding_organizations_category_id", "funding_organizations", ["category_id"])
    bind = op.get_bind()
    for slug, name in PERMISSIONS:
        bind.execute(sa.text("INSERT IGNORE INTO permissions (slug, name) VALUES (:slug, :name)"), {"slug": slug, "name": name})
        bind.execute(sa.text("INSERT IGNORE INTO role_permissions (role_id, permission_id) SELECT r.id, p.id FROM roles r CROSS JOIN permissions p WHERE r.name IN ('admin', 'director') AND p.slug = :slug"), {"slug": slug})


def downgrade() -> None:
    bind = op.get_bind()
    for table in ("funding_organizations", "funding_categories"):
        # Identifiants fixes, jamais fournis par un utilisateur.
        if bind.execute(sa.text(f"SELECT COUNT(*) FROM {table}")).scalar_one():
            raise RuntimeError("Downgrade refusé : le catalogue des financeurs contient des données.")
    for slug, _ in PERMISSIONS:
        bind.execute(sa.text("DELETE FROM permissions WHERE slug = :slug"), {"slug": slug})
    op.drop_table("funding_organizations")
    op.drop_table("funding_categories")
