"""Dossier de recouvrement d'un élève : lecture, ajout d'un échange, clôture."""

from datetime import date as date_type
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, audit_log
from app.core.exceptions import BusinessValidationError, NotFoundError
from app.models.collection import CollectionEvent, CollectionKind
from app.models.user import Student, User
from app.repositories import collection_repository as repo
from app.schemas.collection import (
    CollectionEventCreate,
    CollectionEventResponse,
    CollectionFileResponse,
    Guardian,
    PromiseState,
    SiblingDebt,
    YearDebt,
)
from app.services.fees_paid import remaining_by_enrollment
from app.services.receivables.follow_up import FollowUp, follow_up, promise_state

_ZERO = Decimal("0")


async def _student(db: AsyncSession, student_id: int) -> Student:
    stmt = select(Student).where(Student.id == student_id, Student.archived_at.is_(None))
    student = (await db.execute(stmt)).scalar_one_or_none()
    if student is None:
        raise NotFoundError("Student", student_id)
    return student


async def _total_remaining(db: AsyncSession, student_id: int) -> Decimal:
    return sum((await remaining_by_enrollment(db, student_id=student_id)).values(), _ZERO)


async def current_follow_up(db: AsyncSession, student_id: int) -> FollowUp:
    """Où en est cette famille, relu maintenant."""
    events = (await repo.events_by_student(db, [student_id])).get(student_id, [])
    if not events:
        return follow_up([], [], date_type.today())
    receipts = await repo.receipts_by_student(db, [student_id], since=events[0].created_at)
    return follow_up(events, receipts.get(student_id, []), date_type.today())


async def _state_of(db: AsyncSession, promise: CollectionEvent) -> PromiseState:
    sid = promise.student_id
    receipts = await repo.receipts_by_student(db, [sid], since=promise.created_at)
    return promise_state(promise, receipts.get(sid, []), date_type.today())


async def _ensure_no_open_promise(db: AsyncSession, student_id: int) -> None:
    """Une promesse à la fois : sinon un même versement en honorerait deux.

    Le verrou sur l'élève fait passer deux saisies simultanées l'une après
    l'autre. La seconde lecture est verrouillante elle aussi : sous MySQL, une
    lecture simple ne verrait pas la promesse que l'autre vient d'enregistrer.
    """
    await db.execute(select(Student.id).where(Student.id == student_id).with_for_update())
    not_due = (
        select(CollectionEvent)
        .where(
            CollectionEvent.student_id == student_id,
            CollectionEvent.kind == CollectionKind.PROMISE,
            CollectionEvent.closed_at.is_(None),
            CollectionEvent.due_on >= date_type.today(),
        )
        .with_for_update()
    )
    for promise in (await db.execute(not_due)).scalars().all():
        if await _state_of(db, promise) == "open":
            raise BusinessValidationError(
                "Une promesse est déjà en cours. Retirez-la avant d'en noter une autre."
            )


async def _events(db: AsyncSession, student_id: int) -> list[CollectionEventResponse]:
    """Le plus récent d'abord, avec l'auteur et l'issue de chaque promesse."""
    events = (await repo.events_by_student(db, [student_id])).get(student_id, [])
    if not events:
        return []
    found = await repo.receipts_by_student(db, [student_id], since=events[0].created_at)
    receipts = found.get(student_id, [])
    authors = select(User.id, User.email).where(User.id.in_({e.created_by for e in events}))
    emails = dict((await db.execute(authors)).tuples().all())
    today = date_type.today()
    return [
        CollectionEventResponse(
            id=e.id,
            kind=e.kind,
            channel=e.channel,
            note=e.note,
            amount=float(e.amount) if e.amount is not None else None,
            due_on=e.due_on,
            closed_at=e.closed_at,
            created_at=e.created_at,
            author=emails.get(e.created_by) if e.created_by else None,
            promise_state=(
                promise_state(e, receipts, today) if e.kind is CollectionKind.PROMISE else None
            ),
        )
        for e in reversed(events)
    ]


async def get_file(db: AsyncSession, student_id: int) -> CollectionFileResponse:
    """Tout ce qu'il faut avoir sous les yeux pour appeler la famille."""
    student = await _student(db, student_id)
    remaining = await remaining_by_enrollment(db, student_id=student_id)
    siblings = [
        SiblingDebt(
            student_id=s.id,
            name=f"{s.last_name} {s.first_name}".strip(),
            # Bornée par MAX_SIBLINGS : la règle du solde reste à un seul endroit.
            remaining=float(await _total_remaining(db, s.id)),
        )
        for s in await repo.siblings(db, student_id)
    ]
    return CollectionFileResponse(
        student_id=student.id,
        student_name=f"{student.last_name} {student.first_name}".strip(),
        total_remaining=float(sum(remaining.values(), _ZERO)),
        years=[
            YearDebt(enrollment_id=eid, academic_year=name, remaining=float(remaining[eid]))
            for eid, name in await repo.year_names(db, list(remaining))
        ],
        siblings=[s for s in siblings if s.remaining > 0],
        guardians=[
            Guardian(
                name=f"{parent.last_name} {parent.first_name}".strip(),
                relationship=kind,
                phone=parent.phone,
            )
            for parent, kind in await repo.guardians(db, student_id)
        ],
        events=await _events(db, student_id),
    )


async def add_event(
    db: AsyncSession, student_id: int, data: CollectionEventCreate, *, user_id: int
) -> CollectionFileResponse:
    """Consigne un échange. Aucun solde ne bouge, aucun message ne part."""
    await _student(db, student_id)
    if data.due_on is not None and data.due_on < date_type.today():
        raise BusinessValidationError("La date choisie est déjà passée.")
    if data.amount is not None and data.amount > await _total_remaining(db, student_id):
        raise BusinessValidationError("La promesse dépasse ce que la famille doit encore.")

    if data.kind is CollectionKind.PROMISE:
        await _ensure_no_open_promise(db, student_id)

    event = CollectionEvent(student_id=student_id, created_by=user_id, **data.model_dump())
    db.add(event)
    await db.flush()
    await audit_log(
        db,
        entity_type="collection_event",
        action=AuditAction.CREATE,
        user_id=user_id,
        entity_id=event.id,
        # Sans la note : elle parle de la famille, et le journal survit à la purge.
        new_values={"student_id": student_id, **data.model_dump(mode="json", exclude={"note"})},
    )
    await db.commit()
    return await get_file(db, student_id)


async def close_event(db: AsyncSession, event_id: int, *, user_id: int) -> CollectionFileResponse:
    """Retire une promesse ou règle une contestation. L'historique garde la ligne."""
    stmt = select(CollectionEvent).where(CollectionEvent.id == event_id).with_for_update()
    event = (await db.execute(stmt)).scalar_one_or_none()
    if event is None:
        raise NotFoundError("CollectionEvent", event_id)
    if event.kind is CollectionKind.CONTACT:
        raise BusinessValidationError("Un échange passé ne se clôt pas.")
    student_id = event.student_id
    if event.kind is CollectionKind.PROMISE and await _state_of(db, event) in ("kept", "broken"):
        raise BusinessValidationError(
            "Cette promesse est arrivée à son terme : elle reste au dossier."
        )
    if event.closed_at is None:
        event.closed_at = datetime.now()
        await audit_log(
            db,
            entity_type="collection_event",
            action=AuditAction.UPDATE,
            user_id=user_id,
            entity_id=event_id,
            new_values={"student_id": student_id, "closed": True},
        )
    await db.commit()
    return await get_file(db, student_id)
