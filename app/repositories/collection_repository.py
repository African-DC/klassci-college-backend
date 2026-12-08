"""Lectures du recouvrement."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import AcademicYear
from app.models.collection import CollectionEvent
from app.models.enrollment import Enrollment
from app.models.fee import Payment, PaymentStatus
from app.models.user import Parent, ParentStudent, Student
from app.repositories.installment_overview_repository import BATCH_SIZE

# Un tuteur fictif partagé par toute une école ne fait pas une fratrie.
MAX_SIBLINGS = 12


@dataclass(frozen=True, slots=True)
class Receipt:
    """Un versement encaissé, réduit à ce qui juge une promesse."""

    at: datetime
    amount: Decimal


async def events_by_student(
    db: AsyncSession, student_ids: Sequence[int]
) -> dict[int, list[CollectionEvent]]:
    """Du plus ancien au plus récent, pour chaque élève."""
    result: dict[int, list[CollectionEvent]] = {}
    for offset in range(0, len(student_ids), BATCH_SIZE):
        stmt = (
            select(CollectionEvent)
            .where(CollectionEvent.student_id.in_(student_ids[offset : offset + BATCH_SIZE]))
            .order_by(CollectionEvent.id)
        )
        for event in (await db.execute(stmt)).scalars():
            result.setdefault(event.student_id, []).append(event)
    return result


async def receipts_by_student(
    db: AsyncSession, student_ids: Sequence[int], *, since: datetime
) -> dict[int, list[Receipt]]:
    """Versements encaissés depuis `since`, toutes caisses confondues.

    Une prise en charge compte au jour de sa validation : avant, rien n'est acquis.
    """
    received_at = func.coalesce(Payment.funding_validated_at, Payment.created_at)
    result: dict[int, list[Receipt]] = {}
    for offset in range(0, len(student_ids), BATCH_SIZE):
        stmt = (
            select(Enrollment.student_id, received_at, Payment.amount)
            .join(Enrollment, Enrollment.id == Payment.enrollment_id)
            .where(
                Enrollment.student_id.in_(student_ids[offset : offset + BATCH_SIZE]),
                Payment.status == PaymentStatus.COMPLETED.value,
                received_at >= since,
            )
        )
        for student_id, at, amount in (await db.execute(stmt)).all():
            result.setdefault(int(student_id), []).append(Receipt(at, Decimal(str(amount))))
    return result


async def guardians(db: AsyncSession, student_id: int) -> list[tuple[Parent, str]]:
    stmt = (
        select(Parent, ParentStudent.relationship_type)
        .join(ParentStudent, ParentStudent.parent_id == Parent.id)
        .where(ParentStudent.student_id == student_id, Parent.archived_at.is_(None))
        .order_by(Parent.id)
    )
    rows = (await db.execute(stmt)).all()
    return [(parent, str(getattr(kind, "value", kind))) for parent, kind in rows]


async def siblings(db: AsyncSession, student_id: int) -> Sequence[Student]:
    """Élèves rattachés à un même responsable ; aucun si le lien est trop large."""
    parents = select(ParentStudent.parent_id).where(ParentStudent.student_id == student_id)
    linked = select(ParentStudent.student_id).where(ParentStudent.parent_id.in_(parents))
    stmt = (
        select(Student)
        .where(Student.id.in_(linked), Student.id != student_id, Student.archived_at.is_(None))
        .order_by(Student.first_name)
        .limit(MAX_SIBLINGS + 1)
    )
    found = (await db.execute(stmt)).scalars().all()
    return found if len(found) <= MAX_SIBLINGS else []


async def year_names(db: AsyncSession, enrollment_ids: Sequence[int]) -> list[tuple[int, str]]:
    """Inscriptions et leur année, la plus récente d'abord."""
    stmt = (
        select(Enrollment.id, AcademicYear.name)
        .join(AcademicYear, AcademicYear.id == Enrollment.academic_year_id)
        .where(Enrollment.id.in_(enrollment_ids))
        .order_by(AcademicYear.start_date.desc())
    )
    return [(int(eid), str(name)) for eid, name in (await db.execute(stmt)).all()]
