"""À qui écrire : les responsables joignables de chaque élève."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import SchoolSettings
from app.models.notification import NotificationPreference
from app.models.reminder import ReminderChannel, ReminderPolicy
from app.models.user import Parent, ParentStudent
from app.repositories.collection_repository import MAX_SIBLINGS
from app.repositories.installment_overview_repository import BATCH_SIZE
from app.services.mailpulse.client import normalize_phone_e164


@dataclass(frozen=True, slots=True)
class Recipient:
    parent_id: int
    channel: ReminderChannel
    address: str


async def recipients_by_student(
    db: AsyncSession,
    student_ids: Sequence[int],
    *,
    school: SchoolSettings,
    policy: ReminderPolicy,
) -> dict[int, list[Recipient]]:
    """Responsables actifs, un message par adresse et par élève.

    Un « parent » rattaché à plus d'élèves qu'une fratrie est une fiche de
    remplissage : lui écrire enverrait la dette de toute une école à un seul
    numéro. Un responsable qui a coupé l'e-mail dans ses préférences n'en
    reçoit pas.
    """
    result: dict[int, dict[tuple[ReminderChannel, str], Recipient]] = {}
    children = (
        select(func.count())
        .where(ParentStudent.parent_id == Parent.id)
        .correlate(Parent)
        .scalar_subquery()
    )
    for offset in range(0, len(student_ids), BATCH_SIZE):
        stmt = (
            select(
                ParentStudent.student_id,
                Parent.id,
                Parent.email,
                Parent.phone,
                NotificationPreference.email,
            )
            .join(Parent, Parent.id == ParentStudent.parent_id)
            .outerjoin(NotificationPreference, NotificationPreference.user_id == Parent.user_id)
            .where(
                ParentStudent.student_id.in_(student_ids[offset : offset + BATCH_SIZE]),
                Parent.archived_at.is_(None),
                children <= MAX_SIBLINGS + 1,
            )
            .order_by(Parent.id)
        )
        for student_id, parent_id, email, phone, wants_email in (await db.execute(stmt)).all():
            found = result.setdefault(int(student_id), {})
            address = (email or "").strip().lower()
            if address and school.notify_by_email and wants_email is not False:
                recipient = Recipient(int(parent_id), ReminderChannel.EMAIL, address)
                found.setdefault((recipient.channel, address), recipient)
            number = normalize_phone_e164(phone or "")
            if number and policy.whatsapp_template_key:
                recipient = Recipient(int(parent_id), ReminderChannel.WHATSAPP, number)
                found.setdefault((recipient.channel, number), recipient)
    return {student_id: list(found.values()) for student_id, found in result.items()}
