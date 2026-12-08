"""Tâches Celery — suppression automatique des élèves sans trace, une fois par jour.

Même découpage que la clôture de caisse : une tâche balaie la liste des
établissements, l'autre traite un seul établissement (utile pour rattraper une
école sans toucher aux autres). Chaque établissement a sa propre connexion, et
un échec sur l'un n'empêche jamais les suivants. Le travail lui-même, et ses
règles, vivent dans `trash_retention_service`.
"""

import asyncio
import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.celery_app import celery_app
from app.core.database import current_tenant_id, tenant_database_url
from app.core.datetimes import utcnow_naive
from app.services.tenants.query import list_tenant_slugs
from app.services.trash_retention_service import sweep_tenant

logger = logging.getLogger(__name__)

_TOTAUX = ("warned", "purged", "failed", "skipped", "deferred")


@celery_app.task(bind=True, name="trash.sweep_all_tenants")  # type: ignore[misc]
def sweep_trash_all_tenants_task(self: Any) -> dict[str, Any]:
    """Balaie TOUS les établissements. Déclenchée chaque nuit par l'ordonnanceur."""
    slugs = asyncio.run(list_tenant_slugs())
    totals: dict[str, int] = {
        "tenants": len(slugs),
        "not_klassci": 0,
        "disabled": 0,
        "tenants_failed": 0,
    }
    totals.update(dict.fromkeys(_TOTAUX, 0))

    for slug in slugs:
        try:
            report = asyncio.run(_sweep_async(slug))
        except Exception:
            logger.exception("Trash sweep failed for tenant=%s", slug)
            totals["tenants_failed"] += 1
            continue
        if report.get("not_klassci"):
            totals["not_klassci"] += 1
            continue
        if report.get("disabled"):
            totals["disabled"] += 1
            continue
        for cle in _TOTAUX:
            totals[cle] += int(report.get(cle, 0))

    logger.info("Trash sweep: %s", totals)
    return totals


@celery_app.task(bind=True, name="trash.sweep_tenant")  # type: ignore[misc]
def sweep_trash_tenant_task(self: Any, tenant_id: str) -> dict[str, Any]:
    """Balaie UN établissement, pour un rattrapage ciblé."""
    try:
        return asyncio.run(_sweep_async(tenant_id))
    except Exception:
        logger.exception("Trash sweep failed for tenant=%s", tenant_id)
        raise


async def _is_klassci_tenant(db: AsyncSession) -> bool:
    """Vrai si cette base porte bien la corbeille KLASSCI (table de suivi présente)."""
    stmt = text(
        "SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_name = 'trash_purge_warnings' LIMIT 1"
    )
    return (await db.execute(stmt)).scalar_one_or_none() is not None


async def _sweep_async(tenant_id: str) -> dict[str, Any]:
    """Corps async : une connexion courte, refermée quoi qu'il arrive."""
    current_tenant_id.set(tenant_id)
    engine = create_async_engine(tenant_database_url(tenant_id), echo=False)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        async with factory() as db:
            if not await _is_klassci_tenant(db):
                logger.info("Trash sweep: %s is not a KLASSCI tenant, skipped", tenant_id)
                return {"tenant": tenant_id, "not_klassci": True}
            report = await sweep_tenant(db, now=utcnow_naive())
    finally:
        await engine.dispose()
    return {
        "tenant": tenant_id,
        "disabled": report.disabled,
        "warned": report.warned,
        "purged": report.purged,
        "failed": report.failed,
        "skipped": report.skipped,
        "deferred": report.deferred,
    }
