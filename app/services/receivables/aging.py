"""Ventilation d'une créance par ancienneté, sans accès à la base.

L'ancienneté part de l'échéance applicable à la famille, jamais de la date
d'inscription : une famille inscrite en septembre dont la tranche tombe en
janvier n'a pas quatre mois de retard.
"""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date as date_type
from decimal import Decimal

from app.services.installments._math import open_amounts

_ZERO = Decimal("0")

# Bornes hautes, en jours de retard. Valeurs proposées quand le lecteur n'en
# choisit pas d'autres ; la dernière tranche est toujours « au-delà ».
DEFAULT_BOUNDS = (30, 60, 90, 180)
MAX_BOUNDS = 6
MAX_DAYS = 3650


def parse_bounds(raw: str | None) -> tuple[int, ...]:
    """« 30,60,90 » devient (30, 60, 90). Lève `ValueError` si c'est illisible."""
    if raw is None or not raw.strip():
        return DEFAULT_BOUNDS
    bounds = tuple(int(part) for part in raw.split(","))
    if len(bounds) > MAX_BOUNDS or bounds[0] < 1 or bounds[-1] > MAX_DAYS:
        raise ValueError("bounds out of range")
    if any(low >= high for low, high in zip(bounds, bounds[1:], strict=False)):
        raise ValueError("bounds must increase")
    return bounds


def bucket_labels(bounds: tuple[int, ...]) -> list[str]:
    """Une échéance du jour est exigible : la première tranche part de zéro."""
    starts = (0, *(bound + 1 for bound in bounds))
    labels = [f"{start} à {end} j" for start, end in zip(starts, bounds, strict=False)]
    return [*labels, f"Plus de {bounds[-1]} j"]


@dataclass(frozen=True, slots=True)
class Aging:
    """`sum(overdue) + not_due + unscheduled` vaut toujours le reste à payer."""

    overdue: list[Decimal]
    not_due: Decimal
    unscheduled: Decimal
    oldest_due_date: date_type | None

    @property
    def overdue_total(self) -> Decimal:
        return sum(self.overdue, _ZERO)


def age_balance(
    *,
    due: Decimal,
    paid: Decimal,
    plan: list[tuple[date_type, Decimal]],
    today: date_type,
    bounds: tuple[int, ...],
) -> Aging:
    """Classe par ancienneté ce que `open_amounts` laisse ouvert.

    `plan` ne dépasse pas `due`. Le total échu est le `late_amount` de
    `compute_arrears` : les deux lisent les mêmes montants ouverts.
    """
    overdue = [_ZERO] * (len(bounds) + 1)
    not_due = _ZERO
    oldest: date_type | None = None
    for due_date, amount in open_amounts(plan, paid):
        if due_date > today:
            not_due += amount
            continue
        oldest = oldest or due_date
        overdue[bisect_left(bounds, (today - due_date).days)] += amount

    planned = sum((amount for _d, amount in plan), _ZERO)
    surplus = max(_ZERO, paid - planned)
    return Aging(
        overdue=overdue,
        not_due=not_due,
        unscheduled=max(_ZERO, due - planned - surplus),
        oldest_due_date=oldest,
    )
