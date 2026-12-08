"""Contrats du dossier de recouvrement."""

from datetime import date, datetime
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.collection import CollectionChannel, CollectionKind

PromiseState = Literal["open", "kept", "broken", "withdrawn"]


class CollectionEventCreate(BaseModel):
    kind: CollectionKind
    channel: CollectionChannel | None = None
    note: str | None = Field(None, max_length=500)
    amount: int | None = Field(None, gt=0, description="Montant promis, en francs entiers")
    due_on: date | None = None

    @field_validator("note")
    @classmethod
    def _trim(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @model_validator(mode="after")
    def _fields_match_kind(self) -> Self:
        if self.kind is CollectionKind.PROMISE:
            if self.amount is None or self.due_on is None:
                raise ValueError("Une promesse a besoin d'un montant et d'une date")
        elif self.amount is not None:
            raise ValueError("Seule une promesse porte un montant")
        if self.kind is CollectionKind.CONTACT and self.channel is None:
            raise ValueError("Précisez comment la famille a été contactée")
        if self.kind is CollectionKind.DISPUTE and self.note is None:
            raise ValueError("Précisez ce que la famille conteste")
        return self


class CollectionEventResponse(BaseModel):
    id: int
    kind: CollectionKind
    channel: CollectionChannel | None
    note: str | None
    amount: float | None
    due_on: date | None
    closed_at: datetime | None
    created_at: datetime
    author: str | None
    promise_state: PromiseState | None


class Guardian(BaseModel):
    name: str
    relationship: str
    phone: str | None


class YearDebt(BaseModel):
    enrollment_id: int
    academic_year: str
    remaining: float


class SiblingDebt(BaseModel):
    student_id: int
    name: str
    remaining: float


class CollectionFileResponse(BaseModel):
    """Tous les frais encore dus en argent, facultatifs compris."""

    student_id: int
    student_name: str
    total_remaining: float
    years: list[YearDebt]
    siblings: list[SiblingDebt]
    guardians: list[Guardian]
    events: list[CollectionEventResponse]
