"""Envoyer ce qui est en file, un message à la fois.

Chaque message a sa transaction et reste verrouillé pendant l'appel. Un arrêt
en plein envoi le remet en file avec la même clé : MailPulse reconnaît la clé et
n'écrit pas deux fois à la famille.
"""

import logging
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetimes import SCHOOL_TIMEZONE, current_business_date, utcnow_naive
from app.models.academic import SchoolSettings
from app.models.enrollment import Enrollment, is_closed
from app.models.reminder import FeeReminder, ReminderChannel, ReminderPolicy, ReminderStatus
from app.models.user import Student
from app.repositories.admin_repository import get_current_academic_year_id
from app.schemas.reminder import ReminderFilters
from app.services import admin_service
from app.services.installments import resolve_schedule
from app.services.mailpulse.client import MailPulseClient, MailPulseResult, MessageTemplate
from app.services.mailpulse.settings_service import build_client
from app.services.receivables.collection_file import current_follow_up
from app.services.receivables.follow_up import TODO_STATES
from app.services.reminders.message import first_name_of, render, variables
from app.services.reminders.policy import blocked_reason, get_policy, in_sending_hours
from app.services.reminders.queue import enqueue, enrollments_with_pending_payment
from app.services.reminders.recipients import Recipient, recipients_by_student

logger = logging.getLogger("reminders")

# Après chaque échec passager. Une fois la liste épuisée, l'échec est définitif.
RETRY_DELAYS = (timedelta(minutes=10), timedelta(hours=1), timedelta(hours=6))
MAX_AGE = timedelta(days=3)
# Un passage reste court ; le suivant reprend dix minutes plus tard.
MAX_PER_RUN = 100


async def run(db: AsyncSession) -> dict[str, int]:
    """Un passage pour une école : les envois dus, puis la préparation automatique.

    Les réglages sont relus avant chaque message : couper les envois, changer la
    clé ou dépasser l'heure arrête le passage, sans attendre le suivant.
    """
    counts: dict[str, int] = {}
    for _ in range(MAX_PER_RUN):
        db.expire_all()
        school = await admin_service.get_school_settings(db)
        policy = await get_policy(db)
        await db.commit()
        client = build_client(school)
        if client is None or blocked_reason(school, policy):
            return counts
        if not in_sending_hours(policy, datetime.now(SCHOOL_TIMEZONE)):
            return counts
        status = await _send_next(db, client, school, policy)
        if status is None:
            # File vide : ce qui est préparé ici part au passage suivant.
            await _enqueue_automatically(db, policy)
            break
        counts[status.value] = counts.get(status.value, 0) + 1
    return counts


async def _enqueue_automatically(db: AsyncSession, policy: ReminderPolicy) -> None:
    """Une fois par jour, sur l'année en cours, si l'école l'a activé.

    Classe par classe : la taille de l'école ne compte pas. Le jour n'est marqué
    qu'à la fin ; reprendre après un arrêt ne relance personne deux fois, le
    délai entre deux relances l'empêche.
    """
    today = current_business_date()
    if not policy.auto_enabled or policy.last_auto_run_on == today:
        return
    year_id = await get_current_academic_year_id(db)
    if year_id is not None:
        stmt = select(Enrollment.class_id).where(Enrollment.academic_year_id == year_id).distinct()
        for class_id in (await db.execute(stmt)).scalars().all():
            filters = ReminderFilters(academic_year_id=year_id, class_id=class_id)
            await enqueue(db, filters, user_id=None)
    policy.last_auto_run_on = today
    await db.commit()


async def _send_next(
    db: AsyncSession, client: MailPulseClient, school: SchoolSettings, policy: ReminderPolicy
) -> ReminderStatus | None:
    now = utcnow_naive()
    stmt = (
        select(FeeReminder)
        .where(FeeReminder.status == ReminderStatus.QUEUED, FeeReminder.next_attempt_at <= now)
        .order_by(FeeReminder.next_attempt_at, FeeReminder.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    reminder = (await db.execute(stmt)).scalar_one_or_none()
    if reminder is None:
        await db.commit()
        return None

    reminder_id = reminder.id
    try:
        await _process(db, reminder, client, school, policy, now)
        status = reminder.status
        await db.commit()
    except Exception as exc:
        # Une ligne en erreur ne doit pas arrêter la file. Le type seul : une
        # erreur SQL recopierait l'adresse et le texte dans le journal.
        logger.error("reminder id=%s crashed: %s", reminder_id, type(exc).__name__)
        await db.rollback()
        reminder = (
            await db.execute(select(FeeReminder).where(FeeReminder.id == reminder_id))
        ).scalar_one()
        _record(reminder, MailPulseResult.transport_error("Erreur interne."), now)
        status = reminder.status
        await db.commit()
    logger.info("reminder id=%s status=%s", reminder_id, status.value)
    return status


async def _process(
    db: AsyncSession,
    reminder: FeeReminder,
    client: MailPulseClient,
    school: SchoolSettings,
    policy: ReminderPolicy,
    now: datetime,
) -> None:
    reason, recipient = await _recheck(db, reminder, school, policy, now)
    if recipient is None:
        _finish(reminder, ReminderStatus.SKIPPED, reason, now)
        return
    if reminder.frozen_content is None:
        reminder.frozen_content = await _content(db, reminder, recipient, school, policy)
    _record(reminder, await _send(client, reminder, school), now)


async def _recheck(
    db: AsyncSession,
    reminder: FeeReminder,
    school: SchoolSettings,
    policy: ReminderPolicy,
    now: datetime,
) -> tuple[str, Recipient | None]:
    """Ce qui a pu changer depuis la mise en file. Sans destinataire, rien ne part."""
    if now - reminder.created_at > MAX_AGE:
        return "Restée trop longtemps en file.", None
    enrollment = (
        await db.execute(
            select(Enrollment)
            .join(Student, Student.id == Enrollment.student_id)
            .where(Enrollment.id == reminder.enrollment_id, Student.archived_at.is_(None))
        )
    ).scalar_one_or_none()
    if enrollment is None or is_closed(enrollment.status):
        return "L'inscription n'est plus active.", None
    late = Decimal(str((await resolve_schedule(db, enrollment.id)).late_amount))
    if late <= 0 or late < policy.min_amount:
        return "Le retard a été réglé entre-temps.", None
    if reminder.frozen_content is not None and late != reminder.amount:
        return "Le montant a changé depuis la première tentative.", None
    if await enrollments_with_pending_payment(db, [enrollment.id]):
        return "Un versement attend sa validation.", None
    if (await current_follow_up(db, enrollment.student_id)).state not in TODO_STATES:
        return "Promesse, rappel ou contestation en cours.", None
    found = await recipients_by_student(db, [enrollment.student_id], school=school, policy=policy)
    for recipient in found.get(enrollment.student_id, []):
        if (recipient.parent_id, recipient.channel) == (reminder.parent_id, reminder.channel):
            reminder.amount = late
            return "", recipient
    return "Ce responsable n'est plus joignable par ce canal.", None


async def _content(
    db: AsyncSession,
    reminder: FeeReminder,
    recipient: Recipient,
    school: SchoolSettings,
    policy: ReminderPolicy,
) -> dict[str, Any]:
    first_name = await first_name_of(db, reminder.enrollment_id)
    content: dict[str, Any] = {
        "recipient": recipient.address,
        "body": render(policy, school, first_name, reminder.amount),
    }
    if reminder.channel is ReminderChannel.WHATSAPP:
        content["template_key"] = policy.whatsapp_template_key
        content["variables"] = variables(school, first_name, reminder.amount)
    return content


async def _send(
    client: MailPulseClient, reminder: FeeReminder, school: SchoolSettings
) -> MailPulseResult:
    content = reminder.frozen_content or {}
    template = None
    if reminder.channel is ReminderChannel.WHATSAPP:
        template = MessageTemplate(key=content["template_key"], variables=content["variables"])
    return await client.send_message(
        channel=reminder.channel.value,
        recipient=content["recipient"],
        body=content["body"],
        subject="Rappel de paiement",
        sender_email=school.mailpulse_sender_email,
        sender_name=school.mailpulse_sender_name,
        idempotency_key=reminder.idempotency_key,
        template=template,
    )


def _record(reminder: FeeReminder, result: MailPulseResult, now: datetime) -> None:
    reminder.attempts += 1
    if result.ok and result.status not in ("failed", "template_required", "submission_unknown"):
        _finish(reminder, ReminderStatus.SENT, None, now)
    elif result.retryable and reminder.attempts <= len(RETRY_DELAYS):
        reminder.next_attempt_at = now + RETRY_DELAYS[reminder.attempts - 1]
        reminder.outcome = result.error_message
    elif result.status == "submission_unknown":
        # Peut-être partie : la renvoyer risquerait un doublon.
        _finish(reminder, ReminderStatus.FAILED, "Envoi incertain, non renouvelé.", now)
    else:
        _finish(
            reminder, ReminderStatus.FAILED, result.error_message or "Refusé par MailPulse.", now
        )


def _finish(
    reminder: FeeReminder, status: ReminderStatus, outcome: str | None, now: datetime
) -> None:
    reminder.status = status
    reminder.outcome = outcome
    reminder.finished_at = now
    # Adresse et texte ne servent plus : on ne garde que le fait.
    reminder.frozen_content = None
