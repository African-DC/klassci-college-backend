"""Préparer les relances : qui, pour combien, et qui est écarté."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, audit_log
from app.core.datetimes import utcnow_naive
from app.core.exceptions import BusinessValidationError
from app.models.academic import SchoolSettings
from app.models.fee import Payment, PaymentStatus
from app.models.reminder import FeeReminder, ReminderChannel, ReminderPolicy, ReminderStatus
from app.repositories.installment_overview_repository import BATCH_SIZE
from app.schemas.receivables import AgingRow, FollowUpState
from app.schemas.reminder import (
    Exclusion,
    ExclusionReason,
    ReminderFilters,
    ReminderPreview,
    ReminderQueued,
)
from app.services import admin_service
from app.services.receivables.aging_report import aging_report
from app.services.reminders.message import first_name_of, render
from app.services.reminders.policy import blocked_reason, get_policy
from app.services.reminders.recipients import Recipient, recipients_by_student

_HELD: dict[FollowUpState, ExclusionReason] = {
    "disputed": "disputed",
    "promise_open": "promised",
    "contact_planned": "contact_planned",
}


@dataclass(frozen=True, slots=True)
class Plan:
    targets: list[tuple[AgingRow, list[Recipient]]]
    excluded: Counter[ExclusionReason]


async def enrollments_with_pending_payment(
    db: AsyncSession, enrollment_ids: Sequence[int]
) -> set[int]:
    """Un versement ou une prise en charge attend sa validation : on patiente."""
    found: set[int] = set()
    for offset in range(0, len(enrollment_ids), BATCH_SIZE):
        stmt = select(Payment.enrollment_id).where(
            Payment.enrollment_id.in_(enrollment_ids[offset : offset + BATCH_SIZE]),
            Payment.status == PaymentStatus.PENDING.value,
        )
        found.update(eid for eid in (await db.execute(stmt)).scalars() if eid is not None)
    return found


async def _recently_reminded(
    db: AsyncSession, enrollment_ids: Sequence[int], policy: ReminderPolicy, *, lock: bool
) -> set[int]:
    """Relances en file ou envoyées depuis moins de `gap_days`.

    Une relance échouée ou écartée n'a prévenu personne : elle ne compte pas.
    """
    found: set[int] = set()
    for offset in range(0, len(enrollment_ids), BATCH_SIZE):
        stmt = select(FeeReminder.enrollment_id).where(
            FeeReminder.enrollment_id.in_(enrollment_ids[offset : offset + BATCH_SIZE]),
            FeeReminder.status.in_([ReminderStatus.QUEUED, ReminderStatus.SENT]),
            FeeReminder.created_at > utcnow_naive() - timedelta(days=policy.gap_days),
        )
        # Verrouillante à la mise en file, pour voir celle qu'un collègue
        # vient de valider.
        found.update((await db.execute(stmt.with_for_update() if lock else stmt)).scalars())
    return found


async def _plan(
    db: AsyncSession,
    filters: ReminderFilters,
    school: SchoolSettings,
    policy: ReminderPolicy,
    *,
    lock: bool = False,
) -> Plan:
    report = await aging_report(
        db,
        academic_year_id=filters.academic_year_id,
        class_id=filters.class_id,
        search=filters.search,
        size=None,
    )
    ids = [row.enrollment_id for row in report.items]
    pending = await enrollments_with_pending_payment(db, ids)
    reminded = await _recently_reminded(db, ids, policy, lock=lock)
    recipients = await recipients_by_student(
        db, [row.student_id for row in report.items], school=school, policy=policy
    )

    def exclusion(row: AgingRow) -> ExclusionReason | None:
        if row.follow_up in _HELD:
            return _HELD[row.follow_up]
        if row.days_overdue < policy.min_days_late:
            return "too_recent"
        if row.overdue < policy.min_amount:
            return "small_amount"
        if row.enrollment_id in reminded:
            return "already_reminded"
        if row.enrollment_id in pending:
            return "payment_pending"
        return None if recipients.get(row.student_id) else "no_contact"

    plan = Plan(targets=[], excluded=Counter())
    for row in report.items:
        if reason := exclusion(row):
            plan.excluded[reason] += 1
        else:
            plan.targets.append((row, recipients[row.student_id]))
    return plan


async def preview(db: AsyncSession, filters: ReminderFilters) -> ReminderPreview:
    school = await admin_service.get_school_settings(db)
    policy = await get_policy(db)
    plan = await _plan(db, filters, school, policy)
    channels = Counter(r.channel for _row, found in plan.targets for r in found)
    sample = None
    if plan.targets:
        row = plan.targets[0][0]
        name = await first_name_of(db, row.enrollment_id)
        sample = render(policy, school, name, Decimal(str(row.overdue)))
    result = ReminderPreview(
        blocked=blocked_reason(school, policy),
        students=len(plan.targets),
        emails=channels[ReminderChannel.EMAIL],
        whatsapps=channels[ReminderChannel.WHATSAPP],
        amount=sum(row.overdue for row, _found in plan.targets),
        exclusions=[Exclusion(reason=r, families=n) for r, n in plan.excluded.most_common()],
        sample=sample,
    )
    await db.commit()  # garde la ligne de réglages créée à la première lecture
    return result


async def enqueue(
    db: AsyncSession, filters: ReminderFilters, *, user_id: int | None
) -> ReminderQueued:
    """Met en file, sans rien envoyer. Le sélecteur est refait ici, sous verrou."""
    school = await admin_service.get_school_settings(db)
    policy = await get_policy(db, lock=True)
    if reason := blocked_reason(school, policy):
        raise BusinessValidationError(reason)
    plan = await _plan(db, filters, school, policy, lock=True)
    now = utcnow_naive()
    reminders = [
        FeeReminder(
            enrollment_id=row.enrollment_id,
            parent_id=recipient.parent_id,
            channel=recipient.channel,
            amount=Decimal(str(row.overdue)),
            idempotency_key=f"college:reminder:{uuid4().hex}",
            next_attempt_at=now,
            created_at=now,
            created_by=user_id,
        )
        for row, found in plan.targets
        for recipient in found
    ]
    db.add_all(reminders)
    if reminders:
        await audit_log(
            db,
            entity_type="fee_reminder",
            action=AuditAction.CREATE,
            user_id=user_id,
            new_values={
                **filters.model_dump(exclude={"search"}),
                "students": len(plan.targets),
                "messages": len(reminders),
            },
        )
    await db.commit()
    return ReminderQueued(students=len(plan.targets), messages=len(reminders))
