"""Avertissements de suppression automatique : la trace qu'une école a été prévenue.

Un élève mis à la corbeille n'est effacé automatiquement qu'une fois la
direction prévenue par courriel, et au moins sept jours avant. Cette table
garde la preuve de cet avertissement, cycle d'archivage par cycle
d'archivage : une fiche restaurée puis remise à la corbeille recommence à
zéro, son ancien avertissement ne vaut plus rien.
"""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TrashPurgeWarning(Base):
    __tablename__ = "trash_purge_warnings"
    __table_args__ = (
        UniqueConstraint("student_id", "archived_at", name="uq_trash_purge_warning_cycle"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("students.id", ondelete="CASCADE"), nullable=False
    )
    #: Date d'archivage du cycle concerné : c'est elle qui identifie le cycle.
    archived_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    #: Moment où le courriel d'avertissement est effectivement parti.
    warned_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
