"""Balance âgée : ventilation pure, puis rapport et exports sur une vraie base."""

from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.core.database import Base
from app.core.exceptions import BusinessValidationError
from app.models.academic import AcademicYear, Class, Level
from app.models.enrollment import Enrollment, EnrollmentStatus
from app.models.fee import (
    EnrollmentFee,
    EnrollmentFeeStatus,
    FeeCategory,
    FeeVariant,
    Payment,
    PaymentAllocation,
    PaymentMethod,
    PaymentStatus,
)
from app.models.installment import EnrollmentInstallment, FeeInstallment
from app.models.user import Student
from app.services.installments import resolve_schedule
from app.services.installments._math import cap_to_due, compute_arrears
from app.services.receivables.aging import age_balance, bucket_labels, parse_bounds
from app.services.receivables.aging_documents import generate_aging_xlsx
from app.services.receivables.aging_report import aging_report

NOW = datetime(2026, 1, 31, 9, 0)
TODAY = NOW.date()
D = Decimal


@pytest.mark.parametrize(
    ("due_date", "index"),
    [
        (date(2026, 1, 31), 0),  # exigible le jour même
        (date(2026, 1, 1), 0),  # 30 jours
        (date(2025, 12, 31), 1),  # 31 jours
        (date(2025, 12, 2), 1),  # 60 jours
        (date(2025, 12, 1), 2),  # 61 jours, au-delà de la dernière borne
    ],
)
def test_each_day_falls_in_one_bucket(due_date: date, index: int) -> None:
    aging = age_balance(
        due=D(100), paid=D(0), plan=[(due_date, D(100))], today=TODAY, bounds=(30, 60)
    )

    assert aging.overdue[index] == D(100)
    assert aging.overdue_total == D(100)


@pytest.mark.parametrize("paid", [0, 10, 30, 45, 60, 75, 90, 100, 130])
def test_parts_add_up_to_the_balance_and_match_the_arrears(paid: int) -> None:
    plan = [(date(2025, 10, 1), D(30)), (date(2026, 1, 15), D(30)), (date(2026, 4, 1), D(20))]

    aging = age_balance(due=D(100), paid=D(paid), plan=plan, today=TODAY, bounds=(30, 60))

    assert aging.overdue_total + aging.not_due + aging.unscheduled == max(D(0), D(100 - paid))
    assert aging.overdue_total == compute_arrears(plan, D(paid), TODAY).late_amount


def test_a_partial_payment_settles_the_oldest_due_date_first() -> None:
    plan = [(date(2025, 10, 1), D(30)), (date(2026, 1, 15), D(30))]

    aging = age_balance(due=D(60), paid=D(40), plan=plan, today=TODAY, bounds=(30, 60))

    assert aging.overdue == [D(20), D(0), D(0)]
    assert aging.oldest_due_date == date(2026, 1, 15)


def test_bounds_are_read_and_labelled() -> None:
    assert parse_bounds(None) == (30, 60, 90, 180)
    assert bucket_labels(parse_bounds("15,45")) == ["0 à 15 j", "16 à 45 j", "Plus de 45 j"]


@pytest.mark.parametrize("raw", ["abc", "60,30", "30,30", "0,30", "-5", "1,2,3,4,5,6,7", "99999"])
def test_unusable_bounds_are_refused(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_bounds(raw)


def test_a_lower_debt_shrinks_the_latest_installments_whatever_their_order() -> None:
    plan = [(date(2026, 3, 1), D(50)), (date(2025, 10, 1), D(50))]

    assert cap_to_due(D(60), plan) == [D(10), D(50)]
    assert cap_to_due(D(0), plan) == [D(0), D(0)]
    assert cap_to_due(D(200), plan) == [D(50), D(50)]


def test_next_due_date_follows_dates_not_the_order_of_the_agreement() -> None:
    plan = [(date(2026, 3, 1), D(50)), (date(2026, 2, 15), D(50))]

    assert compute_arrears(plan, D(0), TODAY).next_due_date == date(2026, 2, 15)


class _Pont:
    """Allure d'une `AsyncSession` pour une session synchrone : seul `execute` sert."""

    def __init__(self, session: Session) -> None:
        self._session = session

    async def execute(self, statement: object) -> object:
        return self._session.execute(statement)  # type: ignore[arg-type]


def _famille(s: Session, eid: int, class_id: int, nom: str, due: int, paid: int) -> None:
    s.add(Student(id=eid, last_name=nom, first_name="Awa", enrollment_number=f"CI-{eid}"))
    s.flush()
    s.add(
        Enrollment(
            id=eid,
            student_id=eid,
            class_id=class_id,
            academic_year_id=1,
            status=EnrollmentStatus.VALIDE.value,
        )
    )
    s.flush()
    s.add(
        EnrollmentFee(
            id=eid,
            enrollment_id=eid,
            fee_variant_id=1,
            fee_category_id=1,
            amount=D(due),
            status=EnrollmentFeeStatus.PENDING.value,
        )
    )
    s.flush()
    if paid:
        s.add(
            Payment(
                id=eid,
                enrollment_id=eid,
                amount=D(paid),
                method=PaymentMethod.CASH.value,
                status=PaymentStatus.COMPLETED.value,
            )
        )
        s.flush()
        s.add(PaymentAllocation(id=eid, payment_id=eid, enrollment_fee_id=eid, amount=D(paid)))
        s.flush()


@pytest.fixture()
def db() -> Iterator[Session]:
    engine = create_engine("sqlite://")

    @compiles(BigInteger, "sqlite")
    def _bigint(type_, compiler, **kw):  # noqa: ARG001
        return "INTEGER"

    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add_all(
            [
                AcademicYear(
                    id=1,
                    name="2025-2026",
                    start_date=date(2025, 9, 8),
                    end_date=date(2026, 6, 30),
                    is_current=True,
                ),
                Level(id=1, name="6eme"),
                Class(id=1, name="6eme A", level_id=1),
                Class(id=2, name="6eme B", level_id=1),
                FeeCategory(id=1, name="Scolarite", priority=1, is_mandatory=True),
                FeeVariant(id=1, fee_category_id=1, academic_year_id=1, amount=D(0)),
            ]
        )
        for position, due_date in enumerate((date(2025, 10, 1), date(2026, 1, 15)), 1):
            s.add(
                FeeInstallment(
                    academic_year_id=1,
                    name=f"T{position}",
                    position=position,
                    percentage=D(50),
                    due_date=due_date,
                )
            )
        s.flush()
        _famille(s, 1, 1, "RECENTE", due=100000, paid=50000)
        _famille(s, 2, 2, "=ANCIENNE", due=100000, paid=0)
        _famille(s, 3, 1, "SOLDEE", due=100000, paid=100000)
        # Accord signé pour 100 000 F, puis dû ramené à 60 000 F et réglé.
        _famille(s, 4, 1, "BOURSIERE", due=60000, paid=60000)
        # Accord qui repousse tout en mai : redevable, mais pas en retard.
        _famille(s, 5, 1, "ACCORD", due=40000, paid=0)
        for eid, position, amount, due_date in (
            (4, 1, 50000, date(2025, 10, 1)),
            (4, 2, 50000, date(2026, 1, 15)),
            (5, 1, 40000, date(2026, 5, 1)),
        ):
            s.add(
                EnrollmentInstallment(
                    enrollment_id=eid,
                    name="Accord",
                    position=position,
                    amount=D(amount),
                    due_date=due_date,
                )
            )
        s.commit()
        yield s


@pytest.mark.asyncio
async def test_oldest_debt_comes_first_and_totals_cover_the_whole_filter(db: Session) -> None:
    report = await aging_report(_Pont(db), academic_year_id=1, size=1, now=NOW)

    assert [r.student_name for r in report.items] == ["=ANCIENNE Awa"]
    assert report.items[0].days_overdue == 122
    assert report.total == 2
    assert report.totals.overdue == 150000
    assert report.totals.buckets == [100000, 0, 0, 50000, 0]
    assert [(c.class_name, c.overdue) for c in report.by_class] == [
        ("6eme B", 100000),
        ("6eme A", 50000),
    ]


@pytest.mark.asyncio
async def test_open_scope_adds_families_who_owe_without_being_late(db: Session) -> None:
    report = await aging_report(_Pont(db), academic_year_id=1, scope="open", now=NOW)

    assert [r.enrollment_id for r in report.items] == [2, 1, 5]
    assert report.items[2].not_due == 40000
    assert report.totals.remaining == 190000
    assert report.totals.overdue_enrollments == 2


@pytest.mark.asyncio
async def test_a_discount_after_the_agreement_does_not_make_a_family_late(db: Session) -> None:
    schedule = await resolve_schedule(_Pont(db), 4, today=TODAY)

    assert not schedule.is_late
    assert [line.amount for line in schedule.lines] == [50000, 10000]


@pytest.mark.asyncio
async def test_invalid_bounds_become_a_readable_error(db: Session) -> None:
    with pytest.raises(BusinessValidationError):
        await aging_report(_Pont(db), academic_year_id=1, bounds="90,30", now=NOW)


@pytest.mark.asyncio
async def test_workbook_keeps_numbers_and_never_runs_a_name_as_formula(db: Session) -> None:
    report = await aging_report(_Pont(db), academic_year_id=1, size=None, now=NOW)

    content = generate_aging_xlsx(report, {"school_name": "École test"}, meta=["a", "b", "c"])

    book = load_workbook(BytesIO(content))
    assert book.sheetnames == ["Par élève", "Par classe"]
    for sheet in book.worksheets:
        total = next(r for r in sheet.iter_rows() if r[0].value == "TOTAL")
        assert total[-1].value == 150000
    name = next(c for c in book["Par élève"]["A"] if c.value == "=ANCIENNE Awa")
    assert name.data_type == "s"
