"""Contrats des relances d'impayés."""

import re
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.reminder import ReminderChannel, ReminderStatus

PLACEHOLDERS = frozenset({"eleve", "montant", "ecole"})

ExclusionReason = Literal[
    "disputed",
    "promised",
    "contact_planned",
    "too_recent",
    "small_amount",
    "already_reminded",
    "payment_pending",
    "no_contact",
]


class ReminderPolicyData(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    auto_enabled: bool
    min_days_late: int = Field(..., ge=0, le=365)
    min_amount: int = Field(..., ge=0)
    gap_days: int = Field(..., ge=1, le=90)
    send_from_hour: int = Field(..., ge=6, le=20)
    send_until_hour: int = Field(..., ge=7, le=21)
    message: str = Field(..., min_length=20, max_length=600)
    whatsapp_template_key: str | None = Field(None, max_length=100)

    @field_validator("whatsapp_template_key")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @field_validator("message")
    @classmethod
    def _known_placeholders(cls, value: str) -> str:
        """Seuls {eleve}, {montant} et {ecole} sont remplacés ; le montant est requis."""
        found = set(re.findall(r"\{([^{}]*)\}", value))
        bare = re.sub(r"\{[^{}]*\}", "", value)
        if found - PLACEHOLDERS or "{" in bare or "}" in bare:
            raise ValueError("Seules les mentions {eleve}, {montant} et {ecole} sont acceptées")
        if "montant" not in found:
            raise ValueError("Le message doit annoncer le {montant}")
        return value.strip()

    @model_validator(mode="after")
    def _ordered_hours(self) -> Self:
        if self.send_from_hour >= self.send_until_hour:
            raise ValueError("L'heure de fin doit suivre l'heure de début")
        return self


class ReminderFilters(BaseModel):
    academic_year_id: int = Field(..., gt=0)
    class_id: int | None = Field(None, gt=0)
    search: str = Field("", max_length=100)


class Exclusion(BaseModel):
    reason: ExclusionReason
    families: int


class ReminderPreview(BaseModel):
    """Ce qui partirait maintenant. `blocked` dit pourquoi rien ne peut partir."""

    blocked: str | None
    students: int
    emails: int
    whatsapps: int
    amount: float
    exclusions: list[Exclusion]
    sample: str | None


class ReminderQueued(BaseModel):
    students: int
    messages: int


class ReminderRow(BaseModel):
    id: int
    enrollment_id: int
    student_name: str
    parent_name: str
    channel: ReminderChannel
    status: ReminderStatus
    amount: float
    outcome: str | None
    automatic: bool
    created_at: datetime
    finished_at: datetime | None


class ReminderList(BaseModel):
    items: list[ReminderRow]
    total: int
    page: int
    size: int
