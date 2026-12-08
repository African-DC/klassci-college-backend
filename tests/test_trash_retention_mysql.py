"""Corbeille et délai automatique sur le MySQL migré de la CI.

Ce qui ne se vérifie que sur MySQL : les migrations 0098 et 0099 ont bien
posé leurs colonnes, leur valeur par défaut et leur grant ; la requête du
balayage s'exécute réellement (sous-requêtes `NOT EXISTS`, verrou
`FOR UPDATE`) sur le moteur de production.
"""

import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.services import trash_retention_service

URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    os.environ.get("CI") != "true" and os.environ.get("RUN_MYSQL_TESTS") != "1",
    reason="base MySQL migrée de test requise",
)


async def test_le_delai_par_defaut_est_de_90_jours_et_se_remet_a_zero() -> None:
    engine = create_async_engine(URL)
    try:
        async with engine.connect() as connection:
            defaut = (
                await connection.execute(
                    text(
                        "SELECT column_default FROM information_schema.columns "
                        "WHERE table_schema = DATABASE() AND table_name = 'school_settings' "
                        "AND column_name = 'trash_retention_days'"
                    )
                )
            ).scalar_one()
            assert str(defaut) == "90"
            trace = (
                await connection.execute(
                    text(
                        "SELECT COUNT(*) FROM information_schema.tables "
                        "WHERE table_schema = DATABASE() AND table_name = 'trash_purge_warnings'"
                    )
                )
            ).scalar_one()
            assert trace == 1
    finally:
        await engine.dispose()


def _rejouer_0099(connexion: Connection) -> set[str]:
    """Rejoue la migration sur une école qui a déjà un comptable, deux fois de suite."""
    module = ScriptDirectory("alembic").get_revision("0099_accountant_funding").module
    connexion.execute(text("INSERT IGNORE INTO roles (name) VALUES ('accountant')"))
    with patch.object(module, "op", SimpleNamespace(get_bind=lambda: connexion)):
        module.upgrade()
        module.upgrade()
    lignes = connexion.execute(
        text(
            "SELECT p.slug FROM roles r "
            "JOIN role_permissions rp ON rp.role_id = r.id "
            "JOIN permissions p ON p.id = rp.permission_id "
            "WHERE r.name = 'accountant'"
        )
    )
    return {ligne[0] for ligne in lignes}


async def test_le_comptable_a_le_versement_de_financeur_apres_migration() -> None:
    engine = create_async_engine(URL)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                droits = await connection.run_sync(_rejouer_0099)
            finally:
                await transaction.rollback()
            assert "payments:method:institutional_funding" in droits
            assert "funding:validate:self" not in droits
            assert "funding:validate" not in droits
    finally:
        await engine.dispose()


async def test_le_balayage_s_execute_sur_mysql() -> None:
    engine = create_async_engine(URL)
    try:
        async with engine.connect() as connection:
            session = AsyncSession(bind=connection)
            maintenant = datetime.now(UTC).replace(tzinfo=None)
            cutoff = maintenant + timedelta(days=7 - 90)
            liste = (
                await session.execute(trash_retention_service._candidate_stmt(cutoff=cutoff))
            ).all()
            assert isinstance(liste, list)
            verrouille = (
                await session.execute(
                    trash_retention_service._candidate_stmt(cutoff=cutoff).with_for_update()
                )
            ).all()
            assert isinstance(verrouille, list)
            await session.rollback()
    finally:
        await engine.dispose()
