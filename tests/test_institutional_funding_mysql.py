"""Recette réelle du circuit financier sur une base MySQL migrée de test."""

import asyncio
import os
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.audit import AuditLog
from app.core.dependencies import TokenData
from app.core.exceptions import BusinessValidationError, PermissionDeniedError
from app.models.academic import AcademicYear, Class, Level, SchoolSettings
from app.models.enrollment import Enrollment
from app.models.fee import EnrollmentFee, FeeCategory, FeeVariant, Payment, PaymentAllocation
from app.models.funding import FundingCategory, FundingOrganization
from app.models.permission import Permission, Role, RolePermission, UserRole
from app.models.user import Student, User
from app.repositories.payment_filters import PaymentFilters
from app.schemas.payment import EnrollmentPaymentCreate
from app.services import enrollment_validation, fees_paid
from app.services.payments import lifecycle, reallocation, recording
from app.services.payments.funding_summary import funding_summary
from app.services.payments.remaining import remaining_cash

URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    os.environ.get("CI") != "true" and os.environ.get("RUN_MYSQL_TESTS") != "1",
    reason="base MySQL migrée de test requise",
)


async def _add(db: AsyncSession, row):
    db.add(row)
    await db.flush()
    return row


async def _actor(db: AsyncSession, tag: str, slugs: set[str]) -> TokenData:
    user = await _add(
        db, User(email=f"{tag}@example.invalid", hashed_password="unused", role="staff")
    )
    role = await _add(db, Role(name=tag))
    permissions = (
        (await db.execute(select(Permission).where(Permission.slug.in_(slugs)))).scalars().all()
    )
    # The migration-only CI database is not provisioned with legacy RBAC seeds.
    # Only seed the pre-existing permission; funding permissions must come from migrations.
    missing = slugs - {p.slug for p in permissions}
    if missing == {"payments:create"}:
        permissions.append(
            await _add(db, Permission(slug="payments:create", name="Create payments"))
        )
    assert {p.slug for p in permissions} == slugs
    db.add_all([RolePermission(role_id=role.id, permission_id=p.id) for p in permissions])
    db.add(UserRole(user_id=user.id, role_id=role.id))
    await db.flush()
    return TokenData(user_id=user.id, tenant_id="test", email=user.email)


async def _enrollment(db: AsyncSession, tag: str) -> tuple[int, int]:
    year = await _add(
        db,
        AcademicYear(name=tag[:20], start_date=date(2026, 9, 1), end_date=date(2027, 7, 1)),
    )
    level = await _add(db, Level(name=tag))
    classroom = await _add(db, Class(name=tag, level_id=level.id))
    student = await _add(
        db,
        Student(first_name="Test", last_name=tag, first_name_key="test", last_name_key=tag),
    )
    enrollment = await _add(
        db, Enrollment(student_id=student.id, class_id=classroom.id, academic_year_id=year.id)
    )
    category = await _add(db, FeeCategory(name=tag))
    variant = await _add(
        db, FeeVariant(fee_category_id=category.id, academic_year_id=year.id, amount=100000)
    )
    fee = await _add(
        db,
        EnrollmentFee(
            enrollment_id=enrollment.id,
            fee_variant_id=variant.id,
            fee_category_id=category.id,
            amount=100000,
        ),
    )
    return enrollment.id, fee.id


@pytest.mark.asyncio
async def test_institutional_lifecycle_real_mysql(monkeypatch: pytest.MonkeyPatch) -> None:
    url = make_url(URL)
    assert url.get_backend_name() == "mysql"
    assert url.database and url.database.endswith("_test")
    engine = create_async_engine(url)
    tag = f"fund-{uuid4().hex}"
    monkeypatch.setattr(recording, "dispatch_payment_notification", AsyncMock())
    monkeypatch.setattr(lifecycle, "dispatch_payment_notification", AsyncMock())
    monkeypatch.setattr(recording.enrollment_notifications, "prevenir_du_versement", AsyncMock())
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                async with AsyncSession(
                    bind=connection,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                ) as db:
                    settings = (
                        await db.execute(select(SchoolSettings).limit(1))
                    ).scalar_one_or_none()
                    if settings is None:
                        settings = await _add(db, SchoolSettings(school_name="Test"))
                    settings.funding_enabled = True
                    settings.funding_validation_required = True
                    settings.funding_allow_self_validation = False
                    maker = await _actor(
                        db,
                        tag + "-maker",
                        {
                            "payments:create",
                            "payments:method:institutional_funding",
                            "funding:validate",
                        },
                    )
                    checker = await _actor(db, tag + "-checker", {"funding:validate"})
                    enrollment_id, fee_id = await _enrollment(db, tag)
                    category = await _add(db, FundingCategory(code=tag, name="Collectivité"))
                    org = await _add(
                        db,
                        FundingOrganization(
                            code=tag, name="Mairie historique", category_id=category.id
                        ),
                    )
                    org_id = org.id
                    await db.commit()
                    data = EnrollmentPaymentCreate(
                        amount=Decimal("60000"),
                        method="institutional_funding",
                        funding_organization_id=org_id,
                        reference="Virement confirmé",
                        idempotency_key=tag,
                    )
                    payment = await recording.record_enrollment_payment(
                        db, enrollment_id, data, actor=maker
                    )
                    assert payment.status == "pending"
                    assert payment.funding_organization_name == "Mairie historique"
                    assert await remaining_cash(db, enrollment_id) == Decimal("100000")
                    assert await fees_paid.paid_by_enrollment(db, enrollment_id) == {}
                    with pytest.raises(BusinessValidationError):
                        await enrollment_validation.ensure_payment_received(db, enrollment_id)
                    replay = await recording.record_enrollment_payment(
                        db, enrollment_id, data, actor=maker
                    )
                    assert replay.id == payment.id
                    with pytest.raises(PermissionDeniedError):
                        await lifecycle.validate_payment(
                            db,
                            payment.id,
                            validated_by=maker.user_id,
                            funding_actor=maker,
                            reason="Justificatif bancaire vérifié",
                        )
                    with pytest.raises(PermissionDeniedError):
                        await lifecycle.validate_payment(
                            db, payment.id, validated_by=checker.user_id
                        )
                    # Archive and rename: a previously recorded payment keeps its snapshot.
                    org = await db.get(FundingOrganization, org_id)
                    assert org is not None
                    org.active = False
                    org.name = "Mairie renommée"
                    await db.commit()
                    with pytest.raises(BusinessValidationError):
                        await recording.record_enrollment_payment(
                            db,
                            enrollment_id,
                            data.model_copy(update={"idempotency_key": tag + "-new"}),
                            actor=maker,
                        )
                    approved = await lifecycle.validate_payment(
                        db,
                        payment.id,
                        validated_by=checker.user_id,
                        funding_actor=checker,
                        reason="Justificatif bancaire vérifié",
                    )
                    assert approved.status == "completed"
                    assert approved.funding_organization_name == "Mairie historique"
                    assert approved.funding_validated_by == checker.user_id
                    assert await fees_paid.paid_by_enrollment(db, enrollment_id) == {
                        fee_id: Decimal("60000")
                    }
                    assert await remaining_cash(db, enrollment_id) == Decimal("40000")
                    await enrollment_validation.ensure_payment_received(db, enrollment_id)
                    with pytest.raises(HTTPException) as exc:
                        await lifecycle.validate_payment(
                            db,
                            payment.id,
                            validated_by=checker.user_id,
                            funding_actor=checker,
                            reason="Justificatif bancaire vérifié",
                        )
                    assert exc.value.status_code == 409
                    du_financeur = PaymentFilters(funding_organization_id=org_id)
                    bilan = await funding_summary(db, filters=du_financeur)
                    assert bilan.totals.total_validated == 60000
                    assert bilan.organizations[0].name == "Mairie renommée"
                    # Même avec le droit « annuler tout », la saisie ne défait
                    # pas seule la décision du contrôleur.
                    with pytest.raises(PermissionDeniedError):
                        await lifecycle.cancel_payment(
                            db,
                            payment.id,
                            reason="Versement comptabilisé deux fois",
                            cancelled_by=maker.user_id,
                            may_cancel_any=True,
                            actor=maker,
                        )
                    await lifecycle.cancel_payment(
                        db,
                        payment.id,
                        reason="Versement comptabilisé deux fois",
                        cancelled_by=checker.user_id,
                        may_cancel_any=True,
                        actor=checker,
                    )
                    bilan = await funding_summary(db, filters=du_financeur)
                    assert bilan.totals.total_validated == 0
                    assert bilan.totals.total_cancelled == 60000
                    assert await remaining_cash(db, enrollment_id) == Decimal("100000")
                    assert await fees_paid.paid_by_enrollment(db, enrollment_id) == {}
                    stored = await db.get(Payment, payment.id)
                    assert stored is not None and stored.funding_organization_id == org_id
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reallocation_answers_with_what_it_wrote() -> None:
    """Aller puis retour : la réponse dit la nouvelle répartition, sans erreur."""
    engine = create_async_engine(make_url(URL))
    tag = f"move-{uuid4().hex}"
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                async with AsyncSession(
                    bind=connection,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                ) as db:
                    actor = await _actor(db, tag, {"payments:create"})
                    enrollment_id, fee_id = await _enrollment(db, tag)
                    enrollment = await db.get(Enrollment, enrollment_id)
                    assert enrollment is not None
                    category = await _add(db, FeeCategory(name=tag + "-2"))
                    variant = await _add(
                        db,
                        FeeVariant(
                            fee_category_id=category.id,
                            academic_year_id=enrollment.academic_year_id,
                            amount=50000,
                        ),
                    )
                    other = await _add(
                        db,
                        EnrollmentFee(
                            enrollment_id=enrollment_id,
                            fee_variant_id=variant.id,
                            fee_category_id=category.id,
                            amount=50000,
                        ),
                    )
                    payment = await _add(
                        db,
                        Payment(
                            enrollment_id=enrollment_id,
                            amount=30000,
                            method="cash",
                            status="completed",
                            received_by=actor.user_id,
                        ),
                    )
                    await _add(
                        db,
                        PaymentAllocation(
                            payment_id=payment.id, enrollment_fee_id=fee_id, amount=30000
                        ),
                    )
                    await db.commit()

                    async def move(source: int, target: int) -> dict[int, Decimal]:
                        answer = await reallocation.reallocate_payment(
                            db,
                            payment.id,
                            from_fee_id=source,
                            to_fee_id=target,
                            amount=Decimal("5000"),
                            reason="Versement imputé sur le mauvais frais",
                            reallocated_by=actor.user_id,
                            may_reallocate_any=True,
                        )
                        return {
                            a.enrollment_fee_id: Decimal(str(a.amount)) for a in answer.allocations
                        }

                    assert await move(fee_id, other.id) == {
                        fee_id: Decimal("25000"),
                        other.id: Decimal("5000"),
                    }
                    assert await move(other.id, fee_id) == {fee_id: Decimal("30000")}
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_two_checkers_cannot_overpay_same_fee(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two actual connections compete for the same remaining 100,000 XOF."""
    url = make_url(URL)
    assert url.get_backend_name() == "mysql"
    assert url.database and url.database.endswith("_test")
    engine = create_async_engine(url)
    tag = f"race-{uuid4().hex}"
    monkeypatch.setattr(lifecycle, "dispatch_payment_notification", AsyncMock())
    cleanup = []
    try:
        async with AsyncSession(engine, expire_on_commit=False) as db:
            maker = await _actor(db, tag + "-maker", set())
            checker = await _actor(db, tag + "-checker", {"funding:validate"})
            enrollment_id, fee_id = await _enrollment(db, tag)
            enrollment = await db.get(Enrollment, enrollment_id)
            fee = await db.get(EnrollmentFee, fee_id)
            assert enrollment is not None and fee is not None
            classroom = await db.get(Class, enrollment.class_id)
            assert classroom is not None
            category = await _add(db, FundingCategory(code=tag, name="Collectivité"))
            org = await _add(
                db, FundingOrganization(code=tag, name="Mairie", category_id=category.id)
            )
            payment_ids = []
            for _ in range(2):
                payment = await _add(
                    db,
                    Payment(
                        enrollment_id=enrollment_id,
                        received_by=maker.user_id,
                        amount=Decimal("60000"),
                        method="institutional_funding",
                        status="pending",
                        funding_organization_id=org.id,
                        funding_organization_name=org.name,
                        funding_category_name=category.name,
                    ),
                )
                await _add(
                    db,
                    PaymentAllocation(
                        payment_id=payment.id,
                        enrollment_fee_id=fee_id,
                        amount=Decimal("60000"),
                    ),
                )
                payment_ids.append(payment.id)
            actor_ids = [maker.user_id, checker.user_id]
            cleanup = [
                delete(AuditLog).where(AuditLog.user_id.in_(actor_ids)),
                delete(PaymentAllocation).where(PaymentAllocation.payment_id.in_(payment_ids)),
                delete(Payment).where(Payment.id.in_(payment_ids)),
                delete(EnrollmentFee).where(EnrollmentFee.id == fee_id),
                delete(Enrollment).where(Enrollment.id == enrollment_id),
                delete(FeeVariant).where(FeeVariant.id == fee.fee_variant_id),
                delete(FeeCategory).where(FeeCategory.id == fee.fee_category_id),
                delete(Class).where(Class.id == classroom.id),
                delete(Level).where(Level.id == classroom.level_id),
                delete(Student).where(Student.id == enrollment.student_id),
                delete(AcademicYear).where(AcademicYear.id == enrollment.academic_year_id),
                delete(FundingOrganization).where(FundingOrganization.id == org.id),
                delete(FundingCategory).where(FundingCategory.id == category.id),
                delete(UserRole).where(UserRole.user_id.in_(actor_ids)),
                delete(Role).where(Role.name.in_([tag + "-maker", tag + "-checker"])),
                delete(User).where(User.id.in_(actor_ids)),
            ]
            await db.commit()

        async def approve(payment_id: int) -> str:
            async with AsyncSession(engine, expire_on_commit=False) as db:
                try:
                    result = await lifecycle.validate_payment(
                        db,
                        payment_id,
                        validated_by=checker.user_id,
                        funding_actor=checker,
                        reason="Justificatif bancaire vérifié",
                    )
                    return result.status
                except BusinessValidationError:
                    await db.rollback()
                    return "refused"

        results = await asyncio.wait_for(
            asyncio.gather(*(approve(payment_id) for payment_id in payment_ids)),
            timeout=30,
        )
        assert sorted(results) == ["completed", "refused"]
        async with AsyncSession(engine) as db:
            assert await fees_paid.paid_by_enrollment(db, enrollment_id) == {
                fee_id: Decimal("60000")
            }
            assert await remaining_cash(db, enrollment_id) == Decimal("40000")
            statuses = (
                (await db.execute(select(Payment.status).where(Payment.id.in_(payment_ids))))
                .scalars()
                .all()
            )
            assert sorted(statuses) == ["completed", "pending"]
    finally:
        try:
            if cleanup:
                async with AsyncSession(engine) as db:
                    for statement in cleanup:
                        await db.execute(statement)
                    await db.commit()
        finally:
            await engine.dispose()
