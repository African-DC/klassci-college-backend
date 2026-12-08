"""Router relances d'impayés."""

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import TokenData, get_current_user, get_tenant_db, require_permission
from app.models.reminder import ReminderStatus
from app.schemas.reminder import (
    ReminderFilters,
    ReminderList,
    ReminderPolicyData,
    ReminderPreview,
    ReminderQueued,
)
from app.services.reminders import history, policy, queue

router = APIRouter(prefix="/admin/reminders", tags=["reminders"])

# La dette de toute l'école se lit toutes caisses confondues, d'où les deux
# droits. Régler les messages revient à qui règle déjà MailPulse.


@router.get("/policy", response_model=ReminderPolicyData, summary="Réglages des relances")
async def get_reminder_policy(
    _: None = require_permission("collections:remind"),
    db: AsyncSession = Depends(get_tenant_db),
) -> ReminderPolicyData:
    current = ReminderPolicyData.model_validate(await policy.get_policy(db))
    await db.commit()
    return current


@router.put("/policy", response_model=ReminderPolicyData, summary="Modifier les réglages")
async def update_reminder_policy(
    data: ReminderPolicyData,
    current_user: TokenData = Depends(get_current_user),
    _: None = require_permission("mailpulse:manage"),
    db: AsyncSession = Depends(get_tenant_db),
) -> ReminderPolicyData:
    await policy.update_policy(db, data, user_id=current_user.user_id)
    return data


@router.post("/preview", response_model=ReminderPreview, summary="Qui serait relancé maintenant")
async def preview_reminders(
    filters: ReminderFilters,
    _all: None = require_permission("payments:read:all"),
    _: None = require_permission("collections:remind"),
    db: AsyncSession = Depends(get_tenant_db),
) -> ReminderPreview:
    return await queue.preview(db, filters)


@router.post(
    "",
    response_model=ReminderQueued,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Mettre les relances en file",
)
async def queue_reminders(
    filters: ReminderFilters,
    current_user: TokenData = Depends(get_current_user),
    _all: None = require_permission("payments:read:all"),
    _: None = require_permission("collections:remind"),
    db: AsyncSession = Depends(get_tenant_db),
) -> ReminderQueued:
    return await queue.enqueue(db, filters, user_id=current_user.user_id)


@router.get("", response_model=ReminderList, summary="Historique des relances")
async def list_reminders(
    student_id: int | None = Query(None, gt=0),
    reminder_status: ReminderStatus | None = Query(None, alias="status"),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    _all: None = require_permission("payments:read:all"),
    _: None = require_permission("collections:remind"),
    db: AsyncSession = Depends(get_tenant_db),
) -> ReminderList:
    return await history.list_reminders(
        db, student_id=student_id, status=reminder_status, page=page, size=size
    )
