"""Inscriptions closes qui gardent des versements encaissés : le rapport en lecture seule."""

from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class ClosedEnrollmentPayments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enrollment_id: int
    student_id: int
    student_name: str
    class_name: str
    academic_year_name: str
    #: `rejete` ou `annule`.
    status: str
    #: Nombre de versements encaissés encore rattachés au dossier.
    payments_count: int
    #: Somme des versements encaissés, en francs entiers exacts.
    amount: Decimal


class ClosedEnrollmentPaymentsReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ClosedEnrollmentPayments]
    #: Nombre de dossiers concernés, toutes pages confondues.
    total: int
    #: Somme de tous les dossiers concernés, toutes pages confondues.
    total_amount: Decimal
    page: int
    size: int
