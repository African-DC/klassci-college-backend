"""Corbeille : délai de suppression définitive automatique par établissement.

Revision ID: 0098_trash_retention
Revises: 0097_funding_policy

Deux colonnes sur `school_settings` (le délai, et le point de départ du délai)
et une table de preuve des avertissements envoyés avant une suppression
automatique. Toutes les colonnes sont nullables ou ont un défaut : la
migration ne réécrit aucune fiche existante.

Le point de départ des établissements déjà en service est fixé à maintenant :
les fiches déjà dans la corbeille gardent le délai complet à compter de
cette migration, elles ne sont jamais balayées à la première exécution.
"""

from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision = "0098_trash_retention"
down_revision = "0097_funding_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "school_settings",
        sa.Column("trash_retention_days", sa.Integer(), nullable=True, server_default="90"),
    )
    op.add_column(
        "school_settings",
        sa.Column("trash_retention_since", sa.DateTime(), nullable=True),
    )
    op.get_bind().execute(
        sa.text(
            "UPDATE school_settings SET trash_retention_since = :maintenant "
            "WHERE trash_retention_since IS NULL"
        ),
        {"maintenant": datetime.now(UTC).replace(tzinfo=None)},
    )
    op.create_table(
        "trash_purge_warnings",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("student_id", sa.BigInteger(), nullable=False),
        sa.Column("archived_at", sa.DateTime(), nullable=False),
        sa.Column("warned_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["student_id"], ["students.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("student_id", "archived_at", name="uq_trash_purge_warning_cycle"),
    )


def downgrade() -> None:
    # Pas de garde : la table ne porte que l'historique d'avertissements, et
    # sans le délai les anciennes versions du logiciel ne suppriment rien.
    op.drop_table("trash_purge_warnings")
    op.drop_column("school_settings", "trash_retention_since")
    op.drop_column("school_settings", "trash_retention_days")
