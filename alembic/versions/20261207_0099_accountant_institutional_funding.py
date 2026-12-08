"""Le comptable peut saisir un versement institutionnel.

Revision ID: 0099_accountant_institutional_funding
Revises: 0098_trash_retention

Ajoute uniquement le droit d'enregistrer un versement de financeur au
comptable, rôle qui encaisse déjà les autres moyens de paiement. Le droit de
valider un versement (`funding:validate`) et celui de s'autovalider
(`funding:validate:self`) restent réservés à la direction : rien n'est retiré
ni accordé d'autre. Idempotent.
"""

import sqlalchemy as sa

from alembic import op

revision = "0099_accountant_institutional_funding"
down_revision = "0098_trash_retention"
branch_labels = None
depends_on = None

SLUG = "payments:method:institutional_funding"


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "INSERT IGNORE INTO permissions (slug, name) "
            "VALUES (:slug, 'Record institutional payments')"
        ),
        {"slug": SLUG},
    )
    bind.execute(
        sa.text(
            "INSERT IGNORE INTO role_permissions (role_id, permission_id) "
            "SELECT r.id, p.id FROM roles r CROSS JOIN permissions p "
            "WHERE r.name = 'accountant' AND p.slug = :slug"
        ),
        {"slug": SLUG},
    )


def downgrade() -> None:
    # Aucune suppression : une attribution peut avoir été faite à la main
    # depuis l'écran des rôles, et le retrait en silence serait une régression.
    pass
