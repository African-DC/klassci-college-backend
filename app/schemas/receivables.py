"""Contrats de la balance âgée des familles."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

AgingScope = Literal["overdue", "open"]


class AgingAmounts(BaseModel):
    """`buckets` suit l'ordre de `bucket_labels` dans la réponse."""

    remaining: float
    overdue: float
    buckets: list[float]
    not_due: float
    unscheduled: float


class AgingRow(AgingAmounts):
    enrollment_id: int
    student_name: str
    matricule: str | None
    class_id: int
    class_name: str
    oldest_due_date: date | None
    days_overdue: int


class AgingClassRow(AgingAmounts):
    class_id: int
    class_name: str
    enrollments: int
    overdue_enrollments: int


class AgingTotals(AgingAmounts):
    enrollments: int
    overdue_enrollments: int


class AgingResponse(BaseModel):
    """Les totaux et les classes portent sur tout le filtre, pas sur la page."""

    computed_at: datetime
    # Faux quand l'année n'a aucune tranche : sans date, rien ne peut être échu.
    has_grid: bool
    bucket_labels: list[str]
    items: list[AgingRow]
    by_class: list[AgingClassRow]
    totals: AgingTotals
    total: int
    page: int
    size: int
