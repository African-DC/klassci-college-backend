"""Explicit cross-tenant pilot control with an atomic, mandatory audit row."""

from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.audit import Actor, AuditAction, AuditLog
from app.core.config import settings
from app.core.database import SYSTEM_DATABASES, tenant_database_url
from app.core.exceptions import BusinessValidationError, ConflictError, NotFoundError
from app.core.slug import is_reserved_tenant_slug, is_valid_tenant_slug
from app.models.academic import SchoolSettings
from app.services.tenants._engine import short_lived_engine
from app.services.tenants.query import slug_exists


async def validate_target(slug: str) -> None:
    if (
        not is_valid_tenant_slug(slug)
        or is_reserved_tenant_slug(slug)
        or slug in SYSTEM_DATABASES
        or slug == settings.LOCAL_TENANT_ID
    ):
        raise BusinessValidationError("Invalid school tenant")
    if not await slug_exists(slug):
        raise NotFoundError("Tenant", slug)


async def read_state(conn: AsyncConnection, *, lock: bool = False) -> tuple[int, bool]:
    stmt = select(SchoolSettings.id, SchoolSettings.spotlight_remote_enabled).limit(2)
    if lock:
        stmt = stmt.with_for_update()
    rows = (await conn.execute(stmt)).all()
    if len(rows) != 1:
        raise ConflictError("School settings must contain exactly one row")
    return rows[0][0], bool(rows[0][1])


async def read_pilot(slug: str) -> bool:
    await validate_target(slug)
    async with short_lived_engine(tenant_database_url(slug), pool_pre_ping=True) as engine:
        async with engine.begin() as conn:
            _, enabled = await read_state(conn)
            return enabled


async def write_pilot(
    slug: str,
    *,
    expected: bool,
    enabled: bool,
    reason: str,
    actor: Actor,
    actor_tenant: str,
) -> bool:
    await validate_target(slug)
    async with short_lived_engine(tenant_database_url(slug), pool_pre_ping=True) as engine:
        async with engine.begin() as conn:
            row_id, previous = await read_state(conn, lock=True)
            if previous != expected:
                raise ConflictError("Spotlight state changed; refresh before confirming")
            if previous == enabled:
                return previous
            await conn.execute(
                update(SchoolSettings)
                .where(SchoolSettings.id == row_id)
                .values(spotlight_remote_enabled=enabled)
            )
            # Do not use the best-effort audit helper here. Audit failure must roll
            # back the flag. Actor IDs belong to the platform, not the target DB.
            await conn.execute(
                insert(AuditLog).values(
                    user_id=None,
                    actor_email=actor.email,
                    actor_role=actor.role,
                    entity_type="spotlight_pilot",
                    entity_id=row_id,
                    action=AuditAction.UPDATE,
                    old_values={"remote_enabled": previous},
                    new_values={
                        "remote_enabled": enabled,
                        "actor_tenant": actor_tenant,
                        "actor_id": actor.user_id,
                    },
                    subject_label=slug,
                    notes=reason,
                )
            )
            return enabled
