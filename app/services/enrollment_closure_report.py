"""Rapport des inscriptions closes qui gardent des versements encaissés.

Lecture seule : ce service ne corrige rien. Un dossier refusé ou annulé sort de
la dette et des retards ; s'il porte encore de l'argent encaissé, cet argent
n'apparaît plus nulle part. Le rapport le montre ; la correction se décide et
se fait versement par versement, à la main.
"""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import AcademicYear, Class
from app.models.enrollment import CLOSED_STATUSES, Enrollment
from app.models.fee import Payment, PaymentStatus
from app.models.user import Student
from app.schemas.enrollment_closure import ClosedEnrollmentPayments, ClosedEnrollmentPaymentsReport


def _encaisses_sur_dossiers_clos():
    return (
        Enrollment.status.in_(CLOSED_STATUSES),
        Payment.status == PaymentStatus.COMPLETED.value,
    )


async def closed_enrollments_with_payments(
    db: AsyncSession, *, page: int = 1, size: int = 20
) -> ClosedEnrollmentPaymentsReport:
    """Une page de dossiers clos, avec leurs versements encaissés, et les totaux."""
    par_dossier = (
        select(
            Enrollment.id.label("enrollment_id"),
            Student.id.label("student_id"),
            Student.first_name,
            Student.last_name,
            Class.name.label("class_name"),
            AcademicYear.name.label("academic_year_name"),
            AcademicYear.start_date,
            Enrollment.status,
            func.count(Payment.id).label("payments_count"),
            func.sum(Payment.amount).label("amount"),
        )
        .join(Payment, Payment.enrollment_id == Enrollment.id)
        .join(Student, Student.id == Enrollment.student_id)
        .join(Class, Class.id == Enrollment.class_id)
        .join(AcademicYear, AcademicYear.id == Enrollment.academic_year_id)
        .where(*_encaisses_sur_dossiers_clos())
        .group_by(
            Enrollment.id,
            Enrollment.status,
            Student.id,
            Student.first_name,
            Student.last_name,
            Class.name,
            AcademicYear.name,
            AcademicYear.start_date,
        )
    )
    total = (
        await db.execute(select(func.count()).select_from(par_dossier.subquery()))
    ).scalar_one()
    total_amount = (
        await db.execute(
            select(func.sum(Payment.amount))
            .join(Enrollment, Enrollment.id == Payment.enrollment_id)
            .where(*_encaisses_sur_dossiers_clos())
        )
    ).scalar()
    lignes = (
        await db.execute(
            par_dossier.order_by(
                AcademicYear.start_date.desc(),
                Class.name,
                Student.last_name,
                Student.first_name,
                Enrollment.id,
            )
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()
    return ClosedEnrollmentPaymentsReport(
        items=[
            ClosedEnrollmentPayments(
                enrollment_id=ligne.enrollment_id,
                student_id=ligne.student_id,
                student_name=f"{ligne.first_name} {ligne.last_name}".strip(),
                class_name=ligne.class_name,
                academic_year_name=ligne.academic_year_name,
                status=str(getattr(ligne.status, "value", ligne.status)),
                payments_count=ligne.payments_count,
                amount=Decimal(str(ligne.amount or 0)),
            )
            for ligne in lignes
        ],
        total=total,
        total_amount=Decimal(str(total_amount or 0)),
        page=page,
        size=size,
    )
