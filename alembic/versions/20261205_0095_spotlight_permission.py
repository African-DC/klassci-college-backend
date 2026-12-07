"""Grant Spotlight pilot management only to the platform super-admin role."""

from alembic import op

revision = "0095_spotlight_permission"
down_revision = "0094_spotlight_tenant_flag"
branch_labels = None
depends_on = None

SLUG = "super-admin:tenants:spotlight:write"


def upgrade() -> None:
    op.execute(
        "INSERT IGNORE INTO permissions (slug, name) VALUES "
        "('super-admin:tenants:spotlight:write', 'Manage tenant Spotlight pilot')"
    )
    op.execute(
        "INSERT IGNORE INTO role_permissions (role_id, permission_id) "
        "SELECT r.id, p.id FROM roles r CROSS JOIN permissions p "
        "WHERE r.name = 'super_admin' AND p.slug = 'super-admin:tenants:spotlight:write'"
    )


def downgrade() -> None:
    op.execute("DELETE FROM permissions WHERE slug = 'super-admin:tenants:spotlight:write'")
