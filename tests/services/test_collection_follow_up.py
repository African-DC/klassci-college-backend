"""Recouvrement : état d'un dossier, puis parcours complet sur une vraie base."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessValidationError, NotFoundError
from app.models.academic import AcademicYear
from app.models.audit import AuditLog
from app.models.collection import CollectionEvent, CollectionKind
from app.models.enrollment import Enrollment, EnrollmentStatus
from app.models.fee import EnrollmentFee, EnrollmentFeeStatus, Payment
from app.models.user import Parent, ParentStudent
from app.repositories.collection_repository import MAX_SIBLINGS, Receipt, receipts_by_student
from app.schemas.collection import CollectionEventCreate
from app.services.receivables.aging_report import aging_report
from app.services.receivables.collection_file import add_event, close_event, get_file
from app.services.receivables.follow_up import follow_up, promise_state
from tests.services.test_receivables_aging import _famille, _Pont, db  # noqa: F401

TODAY = date(2026, 1, 31)
SAID = datetime(2026, 1, 10, 9, 0)
D = Decimal


def _event(kind: CollectionKind, due_on: date | None = None, **values: object) -> CollectionEvent:
    amount = D(50000) if kind is CollectionKind.PROMISE else None
    return CollectionEvent(
        kind=kind, due_on=due_on, **{"amount": amount, "created_at": SAID, **values}
    )


PROMISE, CONTACT, DISPUTE = (
    CollectionKind.PROMISE,
    CollectionKind.CONTACT,
    CollectionKind.DISPUTE,
)


@pytest.mark.parametrize(
    ("receipts", "due_on", "expected"),
    [
        ([], date(2026, 1, 31), "open"),
        ([], date(2026, 1, 30), "broken"),
        ([(SAID - timedelta(hours=1), 50000)], date(2026, 1, 30), "broken"),
        ([(datetime(2026, 1, 20), 20000)], date(2026, 1, 30), "broken"),
        (
            [(datetime(2026, 1, 20), 20000), (datetime(2026, 1, 30, 17), 30000)],
            date(2026, 1, 30),
            "kept",
        ),
        ([(datetime(2026, 1, 31), 50000)], date(2026, 1, 30), "broken"),
    ],
)
def test_only_money_received_in_time_keeps_a_promise(
    receipts: list[tuple[datetime, int]], due_on: date, expected: str
) -> None:
    received = [Receipt(at, D(amount)) for at, amount in receipts]

    assert promise_state(_event(PROMISE, due_on), received, TODAY) == expected


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        ([], "to_contact"),
        ([_event(CONTACT)], "to_contact"),
        ([_event(CONTACT, date(2026, 2, 5))], "contact_planned"),
        ([_event(CONTACT, TODAY)], "to_contact"),
        ([_event(PROMISE, date(2026, 2, 5))], "promise_open"),
        ([_event(PROMISE, date(2026, 2, 5)), _event(CONTACT)], "promise_open"),
        ([_event(PROMISE, date(2026, 1, 20))], "promise_broken"),
        (
            [_event(PROMISE, date(2026, 1, 20)), _event(CONTACT, date(2026, 2, 5))],
            "contact_planned",
        ),
        ([_event(PROMISE, date(2026, 2, 5), closed_at=SAID)], "to_contact"),
        ([_event(DISPUTE), _event(PROMISE, date(2026, 2, 5))], "disputed"),
        ([_event(DISPUTE, closed_at=SAID)], "to_contact"),
    ],
)
def test_the_file_state_follows_the_exchanges(events: list[CollectionEvent], expected: str) -> None:
    assert follow_up(events, [], TODAY).state == expected


def test_a_kept_promise_reopens_the_file_of_a_family_still_late() -> None:
    receipts = [Receipt(datetime(2026, 1, 20), D(50000))]

    assert follow_up([_event(PROMISE, date(2026, 2, 5))], receipts, TODAY).state == "to_contact"


@pytest.mark.parametrize(
    "values",
    [
        {"kind": "promise", "amount": 1000},
        {"kind": "promise", "due_on": "2030-01-01"},
        {"kind": "contact"},
        {"kind": "contact", "channel": "call", "amount": 1000},
        {"kind": "dispute", "note": "   "},
    ],
)
def test_an_incomplete_exchange_is_refused(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        CollectionEventCreate.model_validate(values)


class _Ecriture(_Pont):
    """Le même pont, avec ce qu'il faut pour écrire."""

    def add(self, item: object) -> None:
        self._session.add(item)

    async def flush(self) -> None:
        self._session.flush()

    async def commit(self) -> None:
        self._session.commit()


def _parent(s: Session, parent_id: int, *children: int) -> None:
    s.add(Parent(id=parent_id, last_name="TEST", first_name="Parent", phone="0700000000"))
    s.flush()
    s.add_all(ParentStudent(parent_id=parent_id, student_id=c) for c in children)
    s.flush()


def _promise(amount: int, days: int = 7) -> CollectionEventCreate:
    return CollectionEventCreate(
        kind=PROMISE, amount=amount, due_on=date.today() + timedelta(days=days)
    )


@pytest.mark.asyncio
async def test_the_file_gathers_every_year_and_the_siblings_who_owe(db: Session) -> None:  # noqa: F811
    db.add(
        AcademicYear(
            id=2, name="2024-2025", start_date=date(2024, 9, 1), end_date=date(2025, 6, 30)
        )
    )
    db.flush()
    db.add(
        Enrollment(
            id=90,
            student_id=2,
            class_id=1,
            academic_year_id=2,
            status=EnrollmentStatus.VALIDE.value,
        )
    )
    db.flush()
    db.add(
        EnrollmentFee(
            id=90,
            enrollment_id=90,
            fee_variant_id=1,
            fee_category_id=1,
            amount=D(30000),
            status=EnrollmentFeeStatus.PENDING.value,
        )
    )
    _parent(db, 1, 2, 1, 3)

    file = await get_file(_Ecriture(db), 2)

    assert [(y.academic_year, y.remaining) for y in file.years] == [
        ("2025-2026", 100000),
        ("2024-2025", 30000),
    ]
    assert file.total_remaining == 130000
    assert [(s.student_id, s.remaining) for s in file.siblings] == [(1, 50000)]
    assert file.guardians[0].phone == "0700000000"


@pytest.mark.asyncio
async def test_a_shared_placeholder_guardian_is_not_a_family(db: Session) -> None:  # noqa: F811
    ids = range(100, 102 + MAX_SIBLINGS)
    for student_id in ids:
        _famille(db, student_id, 1, f"E{student_id}", due=1000, paid=0)
    _parent(db, 1, *ids)

    assert (await get_file(_Ecriture(db), 100)).siblings == []


@pytest.mark.asyncio
async def test_a_promise_moves_the_family_out_of_the_todo_list_until_withdrawn(db: Session) -> None:  # noqa: F811
    session = _Ecriture(db)

    async def ids(scope: str) -> list[int]:
        return [
            r.student_id
            for r in (await aging_report(session, academic_year_id=1, scope=scope)).items
        ]

    before = await ids("todo")
    file = await add_event(session, 2, _promise(50000), user_id=1)

    assert 2 in before
    assert 2 not in await ids("todo")
    assert await ids("waiting") == [2]
    assert file.total_remaining == 100000  # une promesse n'est pas un versement
    assert file.events[0].promise_state == "open"

    closed = await close_event(session, file.events[0].id, user_id=1)

    assert closed.events[0].promise_state == "withdrawn"
    assert await ids("todo") == before
    assert db.query(AuditLog).filter_by(entity_type="collection_event").count() == 2


@pytest.mark.asyncio
async def test_impossible_promises_are_refused(db: Session) -> None:  # noqa: F811
    with pytest.raises(BusinessValidationError):
        await add_event(_Ecriture(db), 2, _promise(100001), user_id=1)
    with pytest.raises(BusinessValidationError):
        await add_event(_Ecriture(db), 2, _promise(1000, days=-1), user_id=1)
    with pytest.raises(NotFoundError):
        await add_event(_Ecriture(db), 999, _promise(1000), user_id=1)


@pytest.mark.asyncio
async def test_one_open_promise_at_a_time(db: Session) -> None:  # noqa: F811
    await add_event(_Ecriture(db), 2, _promise(1000), user_id=1)

    with pytest.raises(BusinessValidationError):
        await add_event(_Ecriture(db), 2, _promise(2000), user_id=1)


@pytest.mark.asyncio
async def test_a_broken_promise_stays_on_the_file(db: Session) -> None:  # noqa: F811
    db.add(_event(PROMISE, date(2026, 1, 20), id=1, student_id=2))
    db.commit()

    with pytest.raises(BusinessValidationError):
        await close_event(_Ecriture(db), 1, user_id=1)


@pytest.mark.asyncio
async def test_funding_counts_from_its_validation(db: Session) -> None:  # noqa: F811
    db.get(Payment, 1).created_at = datetime(2026, 1, 5)
    db.get(Payment, 1).funding_validated_at = datetime(2026, 1, 28)
    db.commit()

    found = await receipts_by_student(_Ecriture(db), [1], since=SAID)

    assert found == {1: [Receipt(datetime(2026, 1, 28), D(50000))]}


@pytest.mark.asyncio
async def test_the_audit_journal_does_not_copy_the_note(db: Session) -> None:  # noqa: F811
    note = CollectionEventCreate(kind=DISPUTE, note="propos de la famille")

    await add_event(_Ecriture(db), 2, note, user_id=1)

    entry = db.query(AuditLog).filter_by(entity_type="collection_event").one()
    assert "propos" not in str(entry.new_values)
