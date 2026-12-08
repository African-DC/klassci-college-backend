"""Clore une inscription : refusée tant que des versements y sont rattachés.

Un refus ou une annulation sort l'inscription de la dette, des retards et du
portail des familles (`CLOSED_STATUSES`). Si un versement encaissé ou en
attente reste rattaché au dossier, son argent disparaît de tous les écrans à
la fois. Ce garde empêche la clôture, en disant combien il reste à annuler.

Une inscription déjà close n'est ni refusée ni corrigée ici : elle n'est pas
une clôture nouvelle.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessValidationError, NotFoundError
from app.core.money import fcfa
from app.models.enrollment import Enrollment, is_closed
from app.models.fee import Payment, PaymentStatus

#: Les versements qui retiennent encore de l'argent sur le dossier.
_RETENUS = (PaymentStatus.COMPLETED.value, PaymentStatus.PENDING.value)


def refus_message(encaisse: Decimal, en_attente: Decimal) -> str | None:
    """Le texte du refus, ou `None` si le dossier ne retient plus rien."""
    if encaisse <= 0 and en_attente <= 0:
        return None
    if encaisse > 0 and en_attente > 0:
        constat = (
            f"a reçu {fcfa(encaisse)} de versements encaissés, "
            f"et {fcfa(en_attente)} sont en attente de validation"
        )
    elif encaisse > 0:
        constat = f"a reçu {fcfa(encaisse)} de versements encaissés"
    else:
        constat = f"a {fcfa(en_attente)} de versements en attente de validation"
    return (
        f"Clôture refusée : cette inscription {constat}. "
        "Annulez ces versements (un versement en attente se rejette) avant de clôturer "
        "l'inscription. Une réimputation les garde sur ce dossier : elle ne libère rien."
    )


async def ensure_closable(db: AsyncSession, enrollment_id: int, cible: str | None) -> None:
    """Refuse la clôture d'une inscription ouverte qui porte encore de l'argent.

    Ne fait rien si la cible n'est pas un statut de clôture, ni si l'inscription
    est déjà close. Sinon, verrouille la ligne de l'inscription (FOR UPDATE) : le
    verrou tient jusqu'au commit de la transaction de l'appelant, et serialise
    tout versement qui prend ce même verrou (encaissement, validation en attente).
    Appeler avant toute écriture de statut, dans la même transaction.
    """
    if cible is None or not is_closed(cible):
        return
    statut = await _verrouiller(db, enrollment_id)
    if is_closed(statut):
        return
    encaisse, en_attente = await _montants_retenus(db, enrollment_id)
    message = refus_message(encaisse, en_attente)
    if message is not None:
        raise BusinessValidationError(message)


async def _verrouiller(db: AsyncSession, enrollment_id: int) -> str:
    stmt = select(Enrollment.status).where(Enrollment.id == enrollment_id).with_for_update()
    statut = (await db.execute(stmt)).scalar_one_or_none()
    if statut is None:
        raise NotFoundError("Enrollment", enrollment_id)
    return statut


async def _montants_retenus(db: AsyncSession, enrollment_id: int) -> tuple[Decimal, Decimal]:
    """(encaissé, en attente) rattachés à l'inscription, en francs entiers exacts.

    Lecture verrouillée (FOR UPDATE), et non instantanée : sous REPEATABLE READ,
    une lecture simple garderait l'instantané ouvert avant le verrou, et un
    versement validé entre-temps resterait invisible. La somme se fait ici, en
    Python, pour que le verrou porte sur les lignes elles-mêmes.
    """
    stmt = (
        select(Payment.status, Payment.amount)
        .where(Payment.enrollment_id == enrollment_id, Payment.status.in_(_RETENUS))
        .with_for_update()
    )
    encaisse = Decimal(0)
    en_attente = Decimal(0)
    for etat, montant in (await db.execute(stmt)).all():
        if etat == PaymentStatus.COMPLETED:
            encaisse += Decimal(str(montant))
        else:
            en_attente += Decimal(str(montant))
    return encaisse, en_attente
