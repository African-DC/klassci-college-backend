"""Point consolidé des échéanciers, dérivé des calculs individuels.

Pas de seconde mécanique d'allocation ou de retard : `load_positions` lit la
cohorte avec les mêmes sources SQL que `resolve_schedule`, et `compute_arrears`
donne le retard. Le résultat filtré sert aussi
bien à l'écran qu'aux exports PDF et Excel.
"""

from __future__ import annotations

from datetime import date as date_type
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.installment_overview import (
    ScheduleOverviewResponse,
    ScheduleOverviewRow,
    ScheduleOverviewTotals,
    ScheduleState,
)
from app.services.installments._math import compute_arrears
from app.services.installments.cohort import load_positions

OverviewState = ScheduleState
_ZERO = Decimal("0")


def _status(
    *,
    source: str,
    due: Decimal,
    paid: Decimal,
    late: Decimal,
    unscheduled: Decimal,
) -> str:
    """Un seul statut primaire ; les montants restent disponibles séparément."""
    if due <= _ZERO:
        return "no_fees"
    if late > _ZERO:
        return "late"
    if source == "none":
        return "unconfigured"
    if unscheduled > _ZERO:
        return "partial_schedule"
    if paid >= due:
        return "settled"
    return "on_track"


async def overview(
    db: AsyncSession,
    *,
    academic_year_id: int,
    class_id: int | None = None,
    search: str = "",
    state: OverviewState = "all",
    page: int = 1,
    size: int = 20,
) -> ScheduleOverviewResponse:
    """Situation en temps réel, toutes caisses confondues, avec filtres serveur.

    Le même ensemble de lignes et les mêmes totaux sont utilisés par les
    exports ; une page de 20 résultats n'exporte jamais seulement ces 20 lignes.
    Les 5 000 inscriptions maxi sont gardées par le repository, avec erreur
    explicite au-delà — pas d'export silencieusement incomplet.
    """
    positions = await load_positions(
        db, academic_year_id=academic_year_id, class_id=class_id, search=search
    )
    today = date_type.today()

    rows: list[ScheduleOverviewRow] = []
    for position in positions:
        enrollment = position.identity
        source, due, paid = position.source, position.due, position.paid
        arrears = compute_arrears(position.plan, paid, today)
        unscheduled = position.unscheduled
        row_state = _status(
            source=source,
            due=due,
            paid=paid,
            late=arrears.late_amount,
            unscheduled=unscheduled,
        )

        if state != "all" and row_state != state:
            continue
        rows.append(
            ScheduleOverviewRow(
                enrollment_id=enrollment.enrollment_id,
                student_name=f"{enrollment.last_name} {enrollment.first_name}".strip(),
                matricule=enrollment.matricule,
                class_id=enrollment.class_id,
                class_name=enrollment.class_name,
                source=source,
                state=row_state,
                total_due=float(due),
                total_paid=float(paid),
                remaining=float(position.remaining),
                due_so_far=float(arrears.due_so_far),
                late_amount=float(arrears.late_amount),
                unscheduled_amount=float(unscheduled),
                next_due_date=arrears.next_due_date,
                next_due_amount=(
                    float(arrears.next_due_amount) if arrears.next_due_amount is not None else None
                ),
            )
        )

    # Les compteurs portent sur l'ensemble filtré, et non uniquement sur les
    # vingt lignes visibles. Une somme de valeurs arrondies est sûre ici :
    # le FCFA est un franc entier dans le moteur de répartition.
    totals = ScheduleOverviewTotals(
        enrollments=len(rows),
        late_enrollments=sum(r.late_amount > 0 for r in rows),
        total_due=sum(r.total_due for r in rows),
        total_paid=sum(r.total_paid for r in rows),
        total_remaining=sum(r.remaining for r in rows),
        total_late=sum(r.late_amount for r in rows),
    )
    start = (page - 1) * size
    return ScheduleOverviewResponse(
        items=rows[start : start + size],
        total=len(rows),
        page=page,
        size=size,
        totals=totals,
    )
