"""Politique du trop-perçu : une colonne, une seule valeur livrée.

Revision ID: 0100_funding_surplus_policy
Revises: 0099_accountant_funding

Ajoute `school_settings.funding_surplus_policy`, avec `refuser` pour défaut :
c'est le comportement d'aujourd'hui, un versement qui dépasse la dette est
refusé. Les deux autres politiques (rembourser le financeur, garder pour
l'élève) n'existent pas encore côté service : le schéma les lit, la mise à
jour les refuse. Aucune donnée n'est réécrite.
"""

import sqlalchemy as sa

from alembic import op

revision = "0100_funding_surplus_policy"
down_revision = "0099_accountant_funding"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "school_settings",
        sa.Column(
            "funding_surplus_policy",
            sa.String(32),
            nullable=False,
            server_default="refuser",
        ),
    )


def downgrade() -> None:
    op.drop_column("school_settings", "funding_surplus_policy")
