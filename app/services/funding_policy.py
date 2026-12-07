"""Réglage tenant et contrôle de séparation Maker-Checker."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, audit_log
from app.core.dependencies import TokenData, resolve_permission
from app.core.exceptions import PermissionDeniedError
from app.models.academic import SchoolSettings
from app.schemas.funding_policy import FundingPolicy
from app.services import admin_service


async def get_settings(db: AsyncSession, *, lock: bool = False) -> FundingPolicy:
    stmt = select(SchoolSettings).limit(1)
    if lock:
        stmt = stmt.with_for_update(read=True).execution_options(populate_existing=True)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        return FundingPolicy(
            funding_enabled=False,
            funding_validation_required=True,
            funding_allow_self_validation=False,
        )
    return FundingPolicy.model_validate(row)


async def update_settings(
    db: AsyncSession, data: FundingPolicy, *, actor: TokenData
) -> FundingPolicy:
    await admin_service.get_school_settings(db)
    stmt = select(SchoolSettings).limit(1).with_for_update()
    row = (await db.execute(stmt.execution_options(populate_existing=True))).scalar_one()
    before = FundingPolicy.model_validate(row)
    if before == data:
        return before
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    await db.flush()
    await audit_log(
        db,
        entity_type="school_settings",
        entity_id=row.id,
        action=AuditAction.UPDATE,
        user_id=actor.user_id,
        old_values=before.model_dump(),
        new_values=data.model_dump(),
    )
    await db.commit()
    return data


async def ensure_checker(
    db: AsyncSession, actor: TokenData, maker_id: int | None, policy: FundingPolicy
) -> None:
    """Un validateur doit détenir son droit, même si la politique change."""
    if not await resolve_permission(actor, db, "funding:validate"):
        raise PermissionDeniedError("funding:validate")
    if maker_id is None:
        raise PermissionDeniedError("Créateur du versement non identifiable")
    if maker_id != actor.user_id:
        return
    if not policy.funding_allow_self_validation:
        raise PermissionDeniedError("Le créateur ne peut pas valider son propre versement")
    if not await resolve_permission(actor, db, "funding:validate:self"):
        raise PermissionDeniedError("funding:validate:self")
