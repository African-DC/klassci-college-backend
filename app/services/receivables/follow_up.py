"""Où en est un dossier : calcul pur, à partir des échanges et des versements."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date as date_type
from decimal import Decimal

from app.models.collection import CollectionEvent, CollectionKind
from app.repositories.collection_repository import Receipt
from app.schemas.collection import PromiseState
from app.schemas.receivables import FollowUpState

# Ce que l'école doit faire avancer aujourd'hui, et ce qu'elle attend.
TODO_STATES: frozenset[FollowUpState] = frozenset({"to_contact", "promise_broken"})
WAITING_STATES: frozenset[FollowUpState] = frozenset({"promise_open", "contact_planned"})


@dataclass(frozen=True, slots=True)
class FollowUp:
    state: FollowUpState
    due_on: date_type | None = None


def promise_state(
    event: CollectionEvent, receipts: Sequence[Receipt], today: date_type
) -> PromiseState:
    """Tenue si la somme promise est entrée entre la promesse et sa date.

    Un versement antérieur à la promesse n'y répond pas, et un versement reçu
    après la date ne la rend pas tenue : il a réduit la dette, c'est tout.
    """
    assert event.amount is not None and event.due_on is not None
    if event.closed_at is not None:
        return "withdrawn"
    received = sum(
        (r.amount for r in receipts if r.at > event.created_at and r.at.date() <= event.due_on),
        Decimal("0"),
    )
    if received >= event.amount:
        return "kept"
    return "open" if today <= event.due_on else "broken"


def follow_up(
    events: Sequence[CollectionEvent], receipts: Sequence[Receipt], today: date_type
) -> FollowUp:
    """L'état d'une famille en retard. `events` va du plus ancien au plus récent.

    Une contestation ouverte prime : on ne réclame pas une somme discutée.
    Vient ensuite la dernière promesse encore en cours, même si un simple appel
    a suivi. Sinon le dernier échange commande ; une promesse tenue alors que
    la famille reste en retard rouvre le dossier.
    """
    live = [e for e in events if e.closed_at is None]
    if any(e.kind is CollectionKind.DISPUTE for e in live):
        return FollowUp("disputed")
    if not live:
        return FollowUp("to_contact")
    last = live[-1]
    promise = next((e for e in reversed(live) if e.kind is CollectionKind.PROMISE), None)
    if promise is not None:
        state = promise_state(promise, receipts, today)
        if state == "open":
            return FollowUp("promise_open", promise.due_on)
        if state == "broken" and promise is last:
            return FollowUp("promise_broken", promise.due_on)
    if last.kind is CollectionKind.CONTACT and last.due_on is not None and last.due_on > today:
        return FollowUp("contact_planned", last.due_on)
    return FollowUp("to_contact")
