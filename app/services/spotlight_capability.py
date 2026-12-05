"""Tenant-local Spotlight opt-in; independent from provider authorization."""

from time import perf_counter

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import TokenData, get_current_user, get_tenant_db
from app.core.exceptions import PermissionDeniedError
from app.models.academic import SchoolSettings
from app.services.spotlight_timing import timing_enabled


async def spotlight_remote_enabled(db: AsyncSession) -> bool:
    """Never enable on missing or ambiguous settings; no shared cache."""
    stmt = select(SchoolSettings.spotlight_remote_enabled).limit(2)
    values = (await db.execute(stmt)).scalars().all()
    return len(values) == 1 and values[0] is True


async def require_spotlight_remote(
    _current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> None:
    """Check each remote request in the authenticated tenant's transaction."""
    started = perf_counter() if timing_enabled() else None
    enabled = await spotlight_remote_enabled(db)
    if started is not None:
        _current_user.tenant_gate_duration_ms = (perf_counter() - started) * 1000
    if not enabled:
        raise PermissionDeniedError("Spotlight remote disabled")
