"""Relances : qui est retenu, ce qui est revérifié avant l'envoi, les reprises."""

from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.datetimes import utcnow_naive
from app.core.exceptions import BusinessValidationError
from app.models.academic import SchoolSettings
from app.models.collection import CollectionEvent, CollectionKind
from app.models.fee import Payment, PaymentAllocation, PaymentMethod, PaymentStatus
from app.models.notification import NotificationPreference
from app.models.reminder import (
    DEFAULT_MESSAGE,
    FeeReminder,
    ReminderChannel,
    ReminderPolicy,
    ReminderStatus,
)
from app.models.user import Parent, ParentStudent
from app.repositories.collection_repository import MAX_SIBLINGS
from app.schemas.reminder import ReminderFilters, ReminderPolicyData
from app.services.mailpulse.client import MailPulseResult
from app.services.reminders import dispatch, queue
from app.services.reminders.history import list_reminders
from app.services.reminders.policy import blocked_reason, get_policy, in_sending_hours
from tests.services.test_collection_follow_up import _Ecriture
from tests.services.test_receivables_aging import _famille
from tests.services.test_receivables_aging import db as base  # noqa: F401

YEAR = ReminderFilters(academic_year_id=1)
OK = MailPulseResult(ok=True, status="queued")
BUSY = MailPulseResult(ok=False, status="failed", error_message="Occupé", retryable=True)


class _Db(_Ecriture):
    def add_all(self, items: list[object]) -> None:
        self._session.add_all(items)

    async def rollback(self) -> None:
        self._session.rollback()

    def expire_all(self) -> None:
        self._session.expire_all()

    async def refresh(self, item: object) -> None:
        self._session.refresh(item)

    @asynccontextmanager
    async def begin_nested(self):  # noqa: ANN202
        yield
        self._session.flush()


class _MailPulse:
    """Note ce qui part, et répond ce qu'on lui a préparé."""

    def __init__(self, *results: MailPulseResult) -> None:
        self.results = list(results)
        self.sent: list[SimpleNamespace] = []

    async def send_message(self, **values: object) -> MailPulseResult:
        self.sent.append(SimpleNamespace(**values))
        return self.results.pop(0) if self.results else OK


@pytest.fixture
def db(base: Session) -> Iterator[Session]:  # noqa: F811
    """L'élève 2 doit 100 000 F, l'élève 1 50 000 F ; chacun a un responsable.

    L'élève 5 est en retard aussi, sans responsable.
    """
    base.add(
        SchoolSettings(
            id=1,
            school_name="École test",
            mailpulse_enabled=True,
            mailpulse_api_key="test-only",
            mailpulse_real_workflows_enabled=True,
            notify_payments=True,
            notify_by_email=True,
        )
    )
    for student_id in (1, 2):
        base.add(
            Parent(
                id=student_id,
                last_name="TEST",
                first_name="Parent",
                email=f"p{student_id}@example.test",
                phone="0700000000",
            )
        )
        base.flush()
        base.add(ParentStudent(parent_id=student_id, student_id=student_id))
    base.commit()
    yield base


async def _send(db: Session, client: _MailPulse) -> ReminderStatus | None:
    session = _Db(db)
    return await dispatch._send_next(
        session, client, db.get(SchoolSettings, 1), await get_policy(session)
    )


async def _queue_only_student_2(db: Session) -> FeeReminder:
    await queue.enqueue(_Db(db), ReminderFilters(academic_year_id=1, search="ancienne"), user_id=1)
    return db.query(FeeReminder).one()


def _reasons(preview: object) -> dict[str, int]:
    return {e.reason: e.families for e in preview.exclusions}  # type: ignore[attr-defined]


def _pay(db: Session, amount: int, status: PaymentStatus) -> None:
    db.add(
        Payment(
            id=50,
            enrollment_id=2,
            amount=Decimal(amount),
            method=PaymentMethod.CASH.value,
            status=status.value,
        )
    )
    db.flush()
    db.add(PaymentAllocation(id=50, payment_id=50, enrollment_fee_id=2, amount=Decimal(amount)))
    db.commit()


def _event(db: Session, kind: CollectionKind, **values: object) -> None:
    db.add(CollectionEvent(student_id=2, kind=kind, **values))
    db.commit()


@pytest.mark.asyncio
async def test_preview_announces_who_and_how_much_without_queueing(db: Session) -> None:
    preview = await queue.preview(_Db(db), YEAR)

    assert (preview.blocked, preview.students, preview.emails, preview.whatsapps) == (None, 2, 2, 0)
    assert preview.amount == 150000
    assert "100 000 FCFA arrivés à échéance restent à régler pour Awa" in (preview.sample or "")
    assert db.query(FeeReminder).count() == 0


@pytest.mark.asyncio
async def test_families_the_school_must_not_chase_are_excluded(db: Session) -> None:
    _event(db, CollectionKind.DISPUTE, note="déjà payé")
    db.get(Parent, 1).email = None
    db.commit()

    assert _reasons(await queue.preview(_Db(db), YEAR)) == {"disputed": 1, "no_contact": 2}


@pytest.mark.asyncio
async def test_thresholds_and_pending_payments_exclude(db: Session) -> None:
    _pay(db, 1000, PaymentStatus.PENDING)
    policy = await get_policy(_Db(db))
    policy.min_amount = 60000
    db.commit()

    assert _reasons(await queue.preview(_Db(db), YEAR)) == {"payment_pending": 1, "small_amount": 2}


@pytest.mark.asyncio
async def test_a_family_is_not_queued_twice_within_the_gap(db: Session) -> None:
    first = await queue.enqueue(_Db(db), YEAR, user_id=1)
    second = await queue.enqueue(_Db(db), YEAR, user_id=1)

    assert (first.messages, second.messages) == (2, 0)


@pytest.mark.asyncio
async def test_a_placeholder_parent_never_receives_the_debt_of_a_whole_school(db: Session) -> None:
    for student_id in range(100, 101 + MAX_SIBLINGS):
        _famille(db, student_id, 1, f"E{student_id}", due=1000, paid=0)
        db.add(ParentStudent(parent_id=2, student_id=student_id))
    db.commit()

    preview = await queue.preview(_Db(db), YEAR)

    assert preview.students == 1
    assert _reasons(preview)["no_contact"] == MAX_SIBLINGS + 3


@pytest.mark.asyncio
async def test_a_parent_who_turned_email_off_is_left_alone(db: Session) -> None:
    db.get(Parent, 2).user_id = 77
    db.add(NotificationPreference(user_id=77, email=False, sms=False))
    db.commit()

    assert (await queue.preview(_Db(db), YEAR)).emails == 1


@pytest.mark.asyncio
async def test_whatsapp_opens_only_with_an_approved_template(db: Session) -> None:
    db.get(SchoolSettings, 1).notify_by_email = False
    policy = await get_policy(_Db(db))
    assert blocked_reason(db.get(SchoolSettings, 1), policy)
    policy.whatsapp_template_key = "relance"
    db.commit()
    await _queue_only_student_2(db)
    client = _MailPulse()

    assert await _send(db, client) is ReminderStatus.SENT
    message = client.sent[0]
    assert (message.channel, message.recipient) == ("whatsapp", "+2250700000000")
    assert message.template.key == "relance"
    assert message.template.variables["montant"] == "100 000 FCFA"


@pytest.mark.asyncio
async def test_nothing_is_queued_while_the_school_keeps_real_sending_off(db: Session) -> None:
    db.get(SchoolSettings, 1).mailpulse_real_workflows_enabled = False
    db.commit()

    with pytest.raises(BusinessValidationError):
        await queue.enqueue(_Db(db), YEAR, user_id=1)


@pytest.mark.asyncio
async def test_the_message_announces_the_balance_at_sending_time(db: Session) -> None:
    reminder = await _queue_only_student_2(db)
    _pay(db, 30000, PaymentStatus.COMPLETED)
    client = _MailPulse()

    assert await _send(db, client) is ReminderStatus.SENT
    assert "70 000 FCFA" in client.sent[0].body
    assert reminder.amount == 70000
    assert reminder.frozen_content is None  # ni adresse ni texte gardés


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["paid", "pending", "promise", "unlinked", "archived", "old"])
async def test_nothing_leaves_when_the_situation_changed(db: Session, change: str) -> None:
    reminder = await _queue_only_student_2(db)
    if change == "paid":
        _pay(db, 100000, PaymentStatus.COMPLETED)
    elif change == "pending":
        _pay(db, 1000, PaymentStatus.PENDING)
    elif change == "promise":
        due_on = date.today() + timedelta(days=5)
        _event(db, CollectionKind.PROMISE, amount=Decimal(1000), due_on=due_on)
    elif change == "unlinked":
        db.query(ParentStudent).filter_by(student_id=2).delete()
    elif change == "archived":
        db.get(Parent, 2).archived_at = utcnow_naive()
    else:
        reminder.created_at -= timedelta(days=4)
    db.commit()
    client = _MailPulse()

    assert await _send(db, client) is ReminderStatus.SKIPPED
    assert client.sent == []
    assert reminder.outcome


@pytest.mark.asyncio
async def test_a_retry_sends_the_same_key_and_the_same_text(db: Session) -> None:
    reminder = await _queue_only_student_2(db)
    client = _MailPulse(BUSY)

    assert await _send(db, client) is ReminderStatus.QUEUED
    assert await _send(db, client) is None  # pas avant le délai
    (await get_policy(_Db(db))).message = "Autre texte, {montant}."
    reminder.next_attempt_at = utcnow_naive()
    db.commit()

    assert await _send(db, client) is ReminderStatus.SENT
    first, second = client.sent
    assert first.idempotency_key == second.idempotency_key
    assert first.body == second.body


@pytest.mark.asyncio
async def test_a_retry_is_dropped_when_the_amount_changed(db: Session) -> None:
    reminder = await _queue_only_student_2(db)
    client = _MailPulse(BUSY)
    await _send(db, client)
    _pay(db, 30000, PaymentStatus.COMPLETED)
    reminder.next_attempt_at = utcnow_naive()
    db.commit()

    assert await _send(db, client) is ReminderStatus.SKIPPED
    assert len(client.sent) == 1


@pytest.mark.asyncio
async def test_retries_stop_and_the_failure_says_why(db: Session) -> None:
    reminder = await _queue_only_student_2(db)
    client = _MailPulse(*[BUSY] * 4)
    for _ in range(4):
        await _send(db, client)
        reminder.next_attempt_at = utcnow_naive()
        db.commit()

    assert reminder.status is ReminderStatus.FAILED
    listed = await list_reminders(_Db(db), student_id=2, status=None, page=1, size=20)
    assert [(r.status, r.outcome, r.automatic) for r in listed.items] == [
        (ReminderStatus.FAILED, "Occupé", False)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["template_required", "failed", "submission_unknown"])
async def test_an_accepted_call_with_a_failed_message_is_not_a_success(
    db: Session, status: str
) -> None:
    await _queue_only_student_2(db)

    result = await _send(db, _MailPulse(MailPulseResult(ok=True, status=status)))

    assert result is ReminderStatus.FAILED


@pytest.mark.asyncio
async def test_automatic_preparation_is_off_by_default_and_runs_once_a_day(db: Session) -> None:
    policy = await get_policy(_Db(db))
    await dispatch._enqueue_automatically(_Db(db), policy)
    assert db.query(FeeReminder).count() == 0

    policy.auto_enabled = True
    await dispatch._enqueue_automatically(_Db(db), policy)
    assert db.query(FeeReminder).count() == 2  # une famille dans chaque classe
    db.query(FeeReminder).delete()
    await dispatch._enqueue_automatically(_Db(db), policy)

    assert db.query(FeeReminder).count() == 0
    assert policy.last_auto_run_on is not None


@pytest.mark.parametrize(
    ("moment", "allowed"),
    [
        (datetime(2026, 12, 8, 8, 0), True),
        (datetime(2026, 12, 8, 7, 59), False),
        (datetime(2026, 12, 8, 18, 0), False),
        (datetime(2026, 12, 6, 10, 0), False),  # dimanche
    ],
)
def test_messages_leave_during_school_hours_only(moment: datetime, allowed: bool) -> None:
    assert in_sending_hours(ReminderPolicy(send_from_hour=8, send_until_hour=18), moment) is allowed


def _policy(**values: object) -> ReminderPolicyData:
    defaults = {
        "auto_enabled": False,
        "min_days_late": 7,
        "min_amount": 0,
        "gap_days": 7,
        "send_from_hour": 8,
        "send_until_hour": 18,
        "message": DEFAULT_MESSAGE,
    }
    return ReminderPolicyData.model_validate({**defaults, **values})


@pytest.mark.parametrize(
    "values",
    [
        {"message": "Vous devez payer, merci de passer."},
        {"message": "Vous devez {montant} pour {enfant}, merci."},
        {"message": "Vous devez {montant} et { encore un peu."},
        {"send_from_hour": 18, "send_until_hour": 9},
    ],
)
def test_unusable_settings_are_refused(values: dict[str, object]) -> None:
    assert _policy().message == DEFAULT_MESSAGE
    with pytest.raises(ValidationError):
        _policy(**values)


def test_channel_values_match_mailpulse() -> None:
    assert {c.value for c in ReminderChannel} == {"email", "whatsapp"}


@pytest.mark.asyncio
async def test_one_crashing_message_does_not_stop_the_queue(db: Session) -> None:
    class _Broken(_MailPulse):
        async def send_message(self, **values: object) -> MailPulseResult:
            if not self.sent:
                self.sent.append(SimpleNamespace(**values))
                raise RuntimeError("boom")
            return await super().send_message(**values)

    await queue.enqueue(_Db(db), YEAR, user_id=1)
    client = _Broken()

    assert await _send(db, client) is ReminderStatus.QUEUED
    assert await _send(db, client) is ReminderStatus.SENT
    assert await _send(db, client) is None


@pytest.mark.asyncio
async def test_turning_sending_off_stops_the_run_at_once(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _SwitchedOff(_MailPulse):
        async def send_message(self, **values: object) -> MailPulseResult:
            db.get(SchoolSettings, 1).mailpulse_real_workflows_enabled = False
            return await super().send_message(**values)

    await queue.enqueue(_Db(db), YEAR, user_id=1)
    client = _SwitchedOff()
    monkeypatch.setattr(dispatch, "build_client", lambda _school: client)
    monkeypatch.setattr(dispatch, "in_sending_hours", lambda *_args: True)

    assert await dispatch.run(_Db(db)) == {"sent": 1}
    assert len(client.sent) == 1
