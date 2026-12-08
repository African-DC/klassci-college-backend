"""Relances d'impayés : réglages de l'école et file d'envoi."""

import enum
from datetime import date as date_type
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import ValueEnum

DEFAULT_MESSAGE = (
    "Bonjour, sauf erreur de notre part, {montant} arrivés à échéance restent "
    "à régler pour {eleve}. "
    "Si vous venez de payer, ne tenez pas compte de ce message. "
    "Pour toute question, contactez l'école. {ecole}"
)


class ReminderChannel(str, enum.Enum):
    EMAIL = "email"
    WHATSAPP = "whatsapp"


class ReminderStatus(str, enum.Enum):
    QUEUED = "queued"
    SENT = "sent"
    SKIPPED = "skipped"
    FAILED = "failed"


class ReminderPolicy(Base):
    """Une seule ligne par école, créée à la première lecture."""

    __tablename__ = "reminder_policies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False, default=1)
    auto_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    min_days_late: Mapped[int] = mapped_column(Integer, default=7)
    min_amount: Mapped[int] = mapped_column(Integer, default=0)
    # Délai minimal entre deux relances d'une même inscription.
    gap_days: Mapped[int] = mapped_column(Integer, default=7)
    # Heures de l'école. Rien ne part en dehors, ni le dimanche.
    send_from_hour: Mapped[int] = mapped_column(Integer, default=8)
    send_until_hour: Mapped[int] = mapped_column(Integer, default=18)
    message: Mapped[str] = mapped_column(String(600), default=DEFAULT_MESSAGE)
    # Sans modèle approuvé, WhatsApp refuse une relance : le canal reste fermé.
    whatsapp_template_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_auto_run_on: Mapped[date_type | None] = mapped_column(Date, nullable=True)


class FeeReminder(Base):
    """Un message pour un responsable, sur un canal."""

    __tablename__ = "fee_reminders"
    __table_args__ = (Index("ix_fee_reminders_due", "status", "next_attempt_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    enrollment_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("enrollments.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("parents.id", ondelete="CASCADE"))
    channel: Mapped[ReminderChannel] = mapped_column(
        ValueEnum(ReminderChannel, name="reminder_channel")
    )
    status: Mapped[ReminderStatus] = mapped_column(
        ValueEnum(ReminderStatus, name="reminder_status"), default=ReminderStatus.QUEUED
    )
    # Retard au moment de la mise en file, puis celui annoncé à la famille.
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    # Ce qui part, figé à la première tentative : MailPulse refuse une même clé
    # avec un contenu différent. Effacé une fois le message traité.
    frozen_content: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime)
    outcome: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Vide quand l'envoi automatique l'a créée.
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
