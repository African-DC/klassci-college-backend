"""Suivi du recouvrement : ce que l'école et la famille se sont dit."""

import enum
from datetime import date as date_type
from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import TimestampMixin, ValueEnum


class CollectionKind(str, enum.Enum):
    CONTACT = "contact"
    PROMISE = "promise"
    DISPUTE = "dispute"


class CollectionChannel(str, enum.Enum):
    CALL = "call"
    WHATSAPP = "whatsapp"
    MEETING = "meeting"
    LETTER = "letter"


class CollectionEvent(Base, TimestampMixin):
    """Un échange, une promesse ou une contestation.

    Une promesse n'est pas de l'argent : elle ne touche aucun solde. Elle n'a
    pas non plus de statut « tenue » stocké, les versements le disent.
    """

    __tablename__ = "collection_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[CollectionKind] = mapped_column(
        ValueEnum(CollectionKind, name="collection_kind"), nullable=False
    )
    channel: Mapped[CollectionChannel | None] = mapped_column(
        ValueEnum(CollectionChannel, name="collection_channel"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Montant promis. Renseigné pour une promesse seulement.
    amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), nullable=True)
    # Date promise, ou date à laquelle recontacter la famille.
    due_on: Mapped[date_type | None] = mapped_column(Date, nullable=True)
    # Promesse retirée ou contestation réglée.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
