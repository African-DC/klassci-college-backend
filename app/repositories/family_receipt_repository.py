"""Family receipt metadata; never administrative receipt generation."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.models.academic import AcademicYear
from app.models.enrollment import CLOSED_STATUSES, Enrollment
from app.models.fee import Payment, PaymentStatus
from app.models.user import Parent, ParentStudent, Student
from app.repositories.enrollment_in_force import in_force_order
from app.repositories.payment_repository import get_payment_in_scope
from app.repositories.receipt_spotlight_repository import receipt_reference
from app.repositories.search_repository import prefix
from app.schemas.family_spotlight import FamilySearchResult


def family_receipt_reference(query: str) -> str | None:
    if query.casefold() in {"reçu", "recu", "reçus", "recus"}:
        return ""
    return receipt_reference(query)


def _receipt_statement():
    # Same enrollment-in-force ordering as the fee portals. Never fall back
    # to an older enrollment when the in-force enrollment is archived.
    in_force = (
        select(Enrollment.id)
        .join(AcademicYear, AcademicYear.id == Enrollment.academic_year_id)
        .where(Enrollment.student_id == Student.id, Enrollment.status.not_in(CLOSED_STATUSES))
        .order_by(*in_force_order())
        .limit(1)
        .correlate(Student)
        .scalar_subquery()
    )
    return (
        select(
            Payment.id,
            Payment.reference,
            Payment.created_at,
            Student.id.label("student_id"),
        )
        .join(Enrollment, Enrollment.id == Payment.enrollment_id)
        .join(Student, Student.id == Enrollment.student_id)
        .where(
            Student.archived_at.is_(None),
            Enrollment.archived_at.is_(None),
            Enrollment.id == in_force,
            Payment.status == PaymentStatus.COMPLETED,
            Payment.reference.is_not(None),
        )
    )


def parent_receipt_statement(parent_id: int):
    return (
        _receipt_statement()
        .join(ParentStudent, ParentStudent.student_id == Student.id)
        .where(ParentStudent.parent_id == parent_id)
    )


def student_receipt_statement(student_id: int):
    return _receipt_statement().where(Student.id == student_id)


def _result(row) -> FamilySearchResult:
    return FamilySearchResult(
        type="receipt",
        id=row.id,
        label=f"Reçu · {row.reference}",
        subtitle=row.created_at.date().isoformat(),
        child_id=row.student_id,
    )


async def search_family_receipts(
    db: AsyncSession, stmt, reference: str
) -> list[FamilySearchResult]:
    if reference:
        if not 2 <= len(reference) <= 100 or not any(c.isalnum() for c in reference):
            return []
        stmt = stmt.where(Payment.reference.like(prefix(reference), escape="!"))
    stmt = stmt.order_by(
        (Payment.reference == reference).desc(), Payment.created_at.desc(), Payment.id.desc()
    )
    stmt = stmt.limit(4)
    return [_result(row) for row in (await db.execute(stmt)).all()]


async def parent_receipt_preview(
    db: AsyncSession, user_id: int, payment_id: int
) -> FamilySearchResult:
    parent = select(Parent.id).where(Parent.user_id == user_id, Parent.archived_at.is_(None))
    parent_id = (await db.execute(parent)).scalar_one_or_none()
    if parent_id is None:
        raise NotFoundError("Receipt", payment_id)
    stmt = parent_receipt_statement(parent_id).where(Payment.id == payment_id)
    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        raise NotFoundError("Receipt", payment_id)
    return _result(row)


async def student_receipt_preview(
    db: AsyncSession, user_id: int, payment_id: int
) -> FamilySearchResult:
    student = select(Student.id).where(Student.user_id == user_id, Student.archived_at.is_(None))
    student_id = (await db.execute(student)).scalar_one_or_none()
    if student_id is None:
        raise NotFoundError("Receipt", payment_id)
    stmt = student_receipt_statement(student_id).where(Payment.id == payment_id)
    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        raise NotFoundError("Receipt", payment_id)
    return _result(row)


async def load_family_receipt(
    db: AsyncSession, user_id: int, payment_id: int, *, parent: bool
) -> Payment:
    """Recheck live identity/link and in-force enrollment in the payment SELECT."""
    stmt = _receipt_statement()
    if parent:
        stmt = (
            stmt.join(ParentStudent, ParentStudent.student_id == Student.id)
            .join(Parent, Parent.id == ParentStudent.parent_id)
            .where(Parent.user_id == user_id, Parent.archived_at.is_(None))
        )
    else:
        stmt = stmt.where(Student.user_id == user_id)
    allowed_ids = stmt.with_only_columns(Payment.id).correlate(None)
    payment = await get_payment_in_scope(db, payment_id, allowed_ids=allowed_ids)
    if payment is None:
        raise NotFoundError("Receipt", payment_id)
    return payment
