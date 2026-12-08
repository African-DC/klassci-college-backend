"""Situation de chaque inscription d'une cohorte, lue en lot.

Le suivi des échéanciers et la balance âgée partent d'ici : même population,
même dû, même versé, même échéancier. Deux chargements distincts finiraient
par donner deux retards différents pour la même famille.
"""

from dataclasses import dataclass
from datetime import date as date_type
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories import installment_overview_repository as repo
from app.repositories import installment_repository
from app.repositories.installment_overview_repository import EnrollmentIdentity
from app.services.installments.schedule import apply_plan

_ZERO = Decimal("0")


@dataclass(frozen=True, slots=True)
class EnrollmentPosition:
    """Ce qu'une inscription doit, a versé, et quand elle doit le verser."""

    identity: EnrollmentIdentity
    source: str
    due: Decimal
    paid: Decimal
    # Sa somme ne dépasse jamais `due`.
    plan: list[tuple[date_type, Decimal]]

    @property
    def remaining(self) -> Decimal:
        return max(_ZERO, self.due - self.paid)

    @property
    def unscheduled(self) -> Decimal:
        """Part du dû qu'aucune échéance ne réclame."""
        return max(_ZERO, self.due - sum((amount for _d, amount in self.plan), _ZERO))


async def load_positions(
    db: AsyncSession,
    *,
    academic_year_id: int,
    class_id: int | None = None,
    search: str = "",
) -> list[EnrollmentPosition]:
    """Nombre de requêtes borné par lots : jamais une requête par élève."""
    identities = await repo.list_identities(
        db, academic_year_id=academic_year_id, class_id=class_id, search=search
    )
    ids = [x.enrollment_id for x in identities]
    due_by_id = await repo.mandatory_totals(db, ids)
    paid_by_id = await repo.mandatory_paid(db, ids)
    negotiated_by_id = await repo.negotiated_plans(db, ids)
    grid = await installment_repository.list_year_grid(db, academic_year_id)

    positions: list[EnrollmentPosition] = []
    for identity in identities:
        due = due_by_id.get(identity.enrollment_id, _ZERO)
        source, plan = apply_plan(due, negotiated_by_id.get(identity.enrollment_id, []), grid)
        positions.append(
            EnrollmentPosition(
                identity=identity,
                source=source,
                due=due,
                paid=paid_by_id.get(identity.enrollment_id, _ZERO),
                plan=[(line.due_date, amount) for line, amount in plan],
            )
        )
    return positions
