"""Recette réelle sur MySQL : une inscription ne se clôt pas tant que son argent y est.

Verrou FOR UPDATE, relecture des versements et rapport, sur une base migrée de test.
Ces tests ne tournent qu'en CI ou avec RUN_MYSQL_TESTS=1, comme les autres tests MySQL.
"""

import os
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.exceptions import BusinessValidationError
from app.models.academic import AcademicYear, Class, Level
from app.models.enrollment import Enrollment, EnrollmentStatus
from app.models.fee import Payment, PaymentMethod, PaymentStatus
from app.models.user import Student
from app.services import enrollment_closure, enrollment_closure_report

URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    os.environ.get("CI") != "true" and os.environ.get("RUN_MYSQL_TESTS") != "1",
    reason="base MySQL migrée de test requise",
)


async def _add(db: AsyncSession, row):
    db.add(row)
    await db.flush()
    return row


async def _dossier(db: AsyncSession, tag: str, statut: EnrollmentStatus) -> int:
    year = await _add(
        db, AcademicYear(name=tag[:20], start_date=date(2026, 9, 1), end_date=date(2027, 7, 1))
    )
    level = await _add(db, Level(name=tag))
    classroom = await _add(db, Class(name=tag, level_id=level.id))
    student = await _add(
        db, Student(first_name="Test", last_name=tag, first_name_key="test", last_name_key=tag)
    )
    enrollment = await _add(
        db,
        Enrollment(
            student_id=student.id,
            class_id=classroom.id,
            academic_year_id=year.id,
            status=statut,
        ),
    )
    return enrollment.id


async def _versement(db: AsyncSession, enrollment_id: int, montant: str, statut: PaymentStatus):
    return await _add(
        db,
        Payment(
            enrollment_id=enrollment_id,
            amount=Decimal(montant),
            method=PaymentMethod.CASH,
            status=statut,
        ),
    )


@pytest.mark.asyncio
async def test_cloture_refusee_tant_que_le_versement_est_la_real_mysql() -> None:
    url = make_url(URL)
    assert url.get_backend_name() == "mysql"
    assert url.database and url.database.endswith("_test")
    engine = create_async_engine(url)
    tag = f"clot-{uuid4().hex[:16]}"
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                async with AsyncSession(
                    bind=connection,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                ) as db:
                    enrollment_id = await _dossier(db, tag, EnrollmentStatus.VALIDE)
                    payment = await _versement(db, enrollment_id, "25000", PaymentStatus.COMPLETED)

                    with pytest.raises(BusinessValidationError, match="25 000 FCFA"):
                        await enrollment_closure.ensure_closable(db, enrollment_id, "annule")

                    payment.status = PaymentStatus.CANCELLED
                    await db.flush()
                    await enrollment_closure.ensure_closable(db, enrollment_id, "annule")
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_le_rapport_compte_un_dossier_clos_avec_encaissement_real_mysql() -> None:
    url = make_url(URL)
    assert url.get_backend_name() == "mysql"
    assert url.database and url.database.endswith("_test")
    engine = create_async_engine(url)
    tag = f"rapp-{uuid4().hex[:16]}"
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                async with AsyncSession(
                    bind=connection,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                ) as db:
                    avant = await enrollment_closure_report.closed_enrollments_with_payments(db)
                    enrollment_id = await _dossier(db, tag, EnrollmentStatus.ANNULE)
                    assert enrollment_id > 0
                    await _versement(db, enrollment_id, "40000", PaymentStatus.COMPLETED)
                    await _versement(db, enrollment_id, "9000", PaymentStatus.PENDING)

                    apres = await enrollment_closure_report.closed_enrollments_with_payments(db)

                    assert apres.total == avant.total + 1
                    assert apres.total_amount == avant.total_amount + Decimal("40000")
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()
