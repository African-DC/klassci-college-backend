"""Balance âgée d'une année scolaire, pour l'écran comme pour les exports."""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessValidationError
from app.repositories import collection_repository, installment_repository
from app.schemas.receivables import (
    AgingAmounts,
    AgingClassRow,
    AgingResponse,
    AgingRow,
    AgingScope,
    AgingTotals,
    FollowUpState,
)
from app.services.installments.cohort import EnrollmentPosition, load_positions
from app.services.receivables.aging import Aging, age_balance, bucket_labels, parse_bounds
from app.services.receivables.follow_up import TODO_STATES, WAITING_STATES, FollowUp, follow_up

_ZERO = Decimal("0")
_Entry = tuple[EnrollmentPosition, Aging]

_SCOPE_STATES: dict[AgingScope, frozenset[FollowUpState]] = {
    "todo": TODO_STATES,
    "waiting": WAITING_STATES,
    "disputed": frozenset({"disputed"}),
}


async def _follow_ups(
    db: AsyncSession, entries: Sequence[_Entry], today: date
) -> dict[int, FollowUp]:
    """Où en est chaque famille en retard, par élève, en lectures groupées."""
    late = [p.identity.student_id for p, a in entries if a.overdue_total > _ZERO]
    events = await collection_repository.events_by_student(db, late)
    receipts: dict[int, list[collection_repository.Receipt]] = {}
    if events:
        since = min(history[0].created_at for history in events.values())
        receipts = await collection_repository.receipts_by_student(db, list(events), since=since)
    return {sid: follow_up(events.get(sid, []), receipts.get(sid, []), today) for sid in late}


def _row(entry: _Entry, step: FollowUp | None, today: date, bucket_count: int) -> AgingRow:
    position, aging = entry
    identity = position.identity
    oldest = aging.oldest_due_date
    return AgingRow(
        enrollment_id=identity.enrollment_id,
        student_id=identity.student_id,
        student_name=f"{identity.last_name} {identity.first_name}".strip(),
        matricule=identity.matricule,
        class_id=identity.class_id,
        class_name=identity.class_name,
        oldest_due_date=oldest,
        days_overdue=(today - oldest).days if oldest else 0,
        follow_up=step.state if step else None,
        follow_up_on=step.due_on if step else None,
        **_sums([entry], bucket_count).model_dump(),
    )


def _sums(entries: Sequence[_Entry], bucket_count: int) -> AgingAmounts:
    """Additionne en Decimal ; la conversion en flottant n'arrive qu'à la sortie."""
    agings = [aging for _p, aging in entries]
    return AgingAmounts(
        remaining=float(sum((p.remaining for p, _a in entries), _ZERO)),
        overdue=float(sum((a.overdue_total for a in agings), _ZERO)),
        buckets=[float(sum((a.overdue[i] for a in agings), _ZERO)) for i in range(bucket_count)],
        not_due=float(sum((a.not_due for a in agings), _ZERO)),
        unscheduled=float(sum((a.unscheduled for a in agings), _ZERO)),
    )


def _counts(entries: Sequence[_Entry]) -> dict[str, int]:
    return {
        "enrollments": len(entries),
        "overdue_enrollments": sum(a.overdue_total > _ZERO for _p, a in entries),
    }


def _by_class(entries: Sequence[_Entry], bucket_count: int) -> list[AgingClassRow]:
    groups: dict[int, list[_Entry]] = {}
    for entry in entries:
        groups.setdefault(entry[0].identity.class_id, []).append(entry)
    rows = [
        AgingClassRow(
            class_id=class_id,
            class_name=group[0][0].identity.class_name,
            **_counts(group),
            **_sums(group, bucket_count).model_dump(),
        )
        for class_id, group in groups.items()
    ]
    return sorted(rows, key=lambda row: (-row.overdue, row.class_name))


async def aging_report(
    db: AsyncSession,
    *,
    academic_year_id: int,
    class_id: int | None = None,
    search: str = "",
    scope: AgingScope = "overdue",
    bounds: str | None = None,
    page: int = 1,
    size: int | None = 20,
    now: datetime | None = None,
) -> AgingResponse:
    """Ce que les familles doivent encore, rangé par ancienneté de l'échéance.

    Trié du retard le plus ancien au plus récent : la première ligne est le
    premier dossier à traiter. `size=None` rend toutes les lignes, pour les
    exports. État à l'instant présent seulement : ni la grille ni les frais ne
    sont historisés, un solde « au 31 mars » serait reconstruit de travers.
    """
    try:
        limits = parse_bounds(bounds)
    except ValueError as exc:
        raise BusinessValidationError(
            "Tranches d'ancienneté invalides : indiquez jusqu'à 6 nombres de jours "
            "croissants, par exemple 30,60,90."
        ) from exc

    now = now or datetime.now()
    today = now.date()
    labels = bucket_labels(limits)
    grid = await installment_repository.list_year_grid(db, academic_year_id)
    positions = await load_positions(
        db, academic_year_id=academic_year_id, class_id=class_id, search=search
    )
    entries: list[_Entry] = []
    for position in positions:
        if position.remaining <= _ZERO:
            continue
        aging = age_balance(
            due=position.due, paid=position.paid, plan=position.plan, today=today, bounds=limits
        )
        if scope == "open" or aging.overdue_total > _ZERO:
            entries.append((position, aging))
    follow_ups = await _follow_ups(db, entries, today)
    if wanted := _SCOPE_STATES.get(scope):
        entries = [e for e in entries if follow_ups[e[0].identity.student_id].state in wanted]
    entries.sort(key=lambda e: (e[1].oldest_due_date or datetime.max.date(), -e[1].overdue_total))

    start = 0 if size is None else (page - 1) * size
    shown = entries[start:] if size is None else entries[start : start + size]
    return AgingResponse(
        computed_at=now,
        has_grid=bool(grid),
        bucket_labels=labels,
        items=[
            _row(e, follow_ups.get(e[0].identity.student_id), today, len(labels)) for e in shown
        ],
        by_class=_by_class(entries, len(labels)),
        totals=AgingTotals(**_counts(entries), **_sums(entries, len(labels)).model_dump()),
        total=len(entries),
        page=page,
        size=size or max(len(entries), 1),
    )
