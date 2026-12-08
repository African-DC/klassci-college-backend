"""Tâche Celery : envoi des relances en file, établissement par établissement.

Même découpage que la corbeille : une connexion courte par école, et un échec
sur l'une n'arrête jamais les suivantes. Les règles vivent dans
`app.services.reminders.dispatch`.
"""

import asyncio
import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.celery_app import celery_app
from app.core.database import current_tenant_id, tenant_database_url
from app.services.reminders.dispatch import run
from app.services.tenants.query import list_tenant_slugs

logger = logging.getLogger(__name__)

# Le verrou nommé de MySQL tombe avec la connexion : un passage interrompu ne
# bloque pas le suivant, et deux passages ne se chevauchent pas.
_LOCK = text("SELECT GET_LOCK(CONCAT('reminders:', DATABASE()), 0)")
_HAS_TABLE = text(
    "SELECT 1 FROM information_schema.tables "
    "WHERE table_schema = DATABASE() AND table_name = 'fee_reminders' LIMIT 1"
)


@celery_app.task(bind=True, name="reminders.send_all_tenants")  # type: ignore[misc]
def send_reminders_all_tenants_task(self: Any) -> dict[str, dict[str, int]]:
    report: dict[str, dict[str, int]] = {}
    for slug in asyncio.run(list_tenant_slugs()):
        try:
            if counts := asyncio.run(_send_async(slug)):
                report[slug] = counts
        except Exception:
            logger.exception("Reminders failed for tenant=%s", slug)
    return report


async def _send_async(tenant_id: str) -> dict[str, int]:
    current_tenant_id.set(tenant_id)
    engine = create_async_engine(tenant_database_url(tenant_id), echo=False)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        async with engine.connect() as guard:
            if (await guard.execute(_HAS_TABLE)).scalar_one_or_none() is None:
                return {}
            if (await guard.execute(_LOCK)).scalar_one() != 1:
                return {}
            async with factory() as db:
                return await run(db)
    finally:
        await engine.dispose()
