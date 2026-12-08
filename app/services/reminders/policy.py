"""Réglages des relances, et ce qui autorise l'école à envoyer."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, audit_log
from app.models.academic import SchoolSettings
from app.models.reminder import ReminderPolicy
from app.schemas.reminder import ReminderPolicyData

_SUNDAY = 6


async def get_policy(db: AsyncSession, *, lock: bool = False) -> ReminderPolicy:
    """La ligne unique, créée avec ses valeurs par défaut au premier appel.

    `lock` fait passer deux mises en file simultanées l'une après l'autre.
    """
    stmt = select(ReminderPolicy).where(ReminderPolicy.id == 1)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    policy = (await db.execute(stmt)).scalar_one_or_none()
    if policy is not None:
        return policy
    try:
        async with db.begin_nested():
            db.add(ReminderPolicy(id=1))
    except IntegrityError:
        # Un autre appel vient de la créer. Lecture verrouillante : sous MySQL,
        # une lecture simple ne verrait pas encore sa ligne.
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one()


async def update_policy(
    db: AsyncSession, data: ReminderPolicyData, *, user_id: int
) -> ReminderPolicy:
    policy = await get_policy(db, lock=True)
    for field, value in data.model_dump().items():
        setattr(policy, field, value)
    await audit_log(
        db,
        entity_type="reminder_policy",
        action=AuditAction.UPDATE,
        user_id=user_id,
        entity_id=policy.id,
        new_values=data.model_dump(mode="json"),
    )
    await db.commit()
    return policy


def blocked_reason(school: SchoolSettings, policy: ReminderPolicy) -> str | None:
    """Les interrupteurs de l'école priment : une relance n'en contourne aucun."""
    if not (school.mailpulse_enabled and school.mailpulse_api_key):
        return "MailPulse n'est pas configuré dans les paramètres."
    if not school.mailpulse_real_workflows_enabled:
        return "Les envois réels aux parents sont désactivés dans les paramètres MailPulse."
    if not school.notify_payments:
        return "Les notifications de paiement sont désactivées dans les paramètres."
    if not school.notify_by_email and policy.whatsapp_template_key is None:
        return "Aucun canal : activez l'e-mail ou indiquez un modèle WhatsApp approuvé."
    return None


def in_sending_hours(policy: ReminderPolicy, local_now: datetime) -> bool:
    return (
        local_now.weekday() != _SUNDAY
        and policy.send_from_hour <= local_now.hour < policy.send_until_hour
    )
