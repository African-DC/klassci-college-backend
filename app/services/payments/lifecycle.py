"""Transitions de statut Payment : validate (pending → completed) + cancel.

Cancel d'un paiement alloué à N fees garde ses allocations et recalcule
recompute chaque fee.status. Audit log obligatoire avec breakdown
(snapshot des allocations avant suppression) — décision Marcel #4.
"""

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import AuditAction, audit_log
from app.core.dependencies import TokenData
from app.core.exceptions import BusinessValidationError, NotFoundError, PermissionDeniedError
from app.core.payment_methods import INSTITUTIONAL_FUNDING
from app.models.fee import Payment, PaymentAllocation, PaymentStatus
from app.repositories import payment_repository as repo
from app.schemas.payment import PaymentResponse
from app.services import funding_policy
from app.services.payments._allocation import recompute_fee_status
from app.services.payments._correction import ensure_may_correct, motif_valide
from app.services.payments._notification import dispatch_payment_notification
from app.services.payments._response import payment_to_response
from app.services.payments._state import VALID_TRANSITIONS, status_value
from app.services.payments.pending_validation import lock_and_check_pending


async def _load_payment_for_transition(db: AsyncSession, payment_id: int) -> Payment:
    """Lock un Payment + ses allocations pour transition de statut."""
    stmt = (
        select(Payment)
        .where(Payment.id == payment_id)
        .options(
            selectinload(Payment.allocations).selectinload(PaymentAllocation.enrollment_fee),
        )
        .with_for_update(of=Payment)
        .execution_options(populate_existing=True)
    )
    result = await db.execute(stmt)
    payment = result.scalar_one_or_none()
    if payment is None:
        raise NotFoundError("Payment", payment_id)
    return payment


def _ensure_transition_allowed(current: object, target: str) -> None:
    """Refuse une transition de statut interdite, en nommant l'état lisible.

    Le message part au guichet : il doit dire « completed », pas
    « PaymentStatus.COMPLETED ». Voir `status_value`.
    """
    current_value = status_value(current)
    if target not in VALID_TRANSITIONS.get(current_value, []):
        raise HTTPException(
            status_code=409,
            detail=f"Transition invalide : impossible de passer de '{current_value}' à '{target}'",
        )


async def validate_payment(
    db: AsyncSession,
    payment_id: int,
    *,
    validated_by: int,
    funding_actor: TokenData | None = None,
    reason: str | None = None,
) -> PaymentResponse:
    """Transition un paiement de pending à completed + recalcul fees impactés."""
    async with db.begin_nested():
        # Same lock order as recording: enrollment before payment and fees.
        # Two distinct pending payments for the same balance must not each
        # hold a payment lock while waiting for the other's allocation.
        await repo.lock_payment_enrollment(db, payment_id)
        payment = await _load_payment_for_transition(db, payment_id)
        current = payment.status
        _ensure_transition_allowed(current, "completed")

        institutional = payment.method == INSTITUTIONAL_FUNDING
        if institutional:
            if funding_actor is None or funding_actor.user_id != validated_by:
                raise PermissionDeniedError("funding:validate")
            policy = await funding_policy.get_settings(db, lock=True)
            await funding_policy.ensure_checker(db, funding_actor, payment.received_by, policy)
            if reason is None:
                raise BusinessValidationError("Un motif de validation est obligatoire.")
            payment.funding_validation_reason = motif_valide(reason)
            payment.funding_validated_by = validated_by
            payment.funding_validated_at = datetime.now(UTC).replace(tzinfo=None)
        elif funding_actor is not None:
            raise BusinessValidationError("Ce versement n'est pas une prise en charge.")

        splits, paid_before = await lock_and_check_pending(db, payment)
        payment.status = PaymentStatus.COMPLETED.value
        for fee, amount in splits:
            recompute_fee_status(fee, paid_before.get(fee.id, Decimal("0")) + amount)
        await db.flush()

        await audit_log(
            db,
            entity_type="payment",
            action=AuditAction.UPDATE,
            user_id=validated_by,
            entity_id=payment.id,
            old_values={"status": status_value(current)},
            new_values={
                "status": payment.status,
                **(
                    {
                        "funding_decision": "validated",
                        "funding_validation_reason": payment.funding_validation_reason,
                        # Le créateur qui valide lui-même : seule la dérogation le permet.
                        "funding_self_validation": payment.received_by == validated_by,
                    }
                    if institutional
                    else {}
                ),
            },
        )

    await db.commit()

    refreshed = await repo.get_payment_with_allocations(db, payment.id)
    if refreshed is None:
        raise NotFoundError("Payment", payment.id)

    await dispatch_payment_notification(db, refreshed, kind="validated")
    return payment_to_response(refreshed)


async def cancel_payment(
    db: AsyncSession,
    payment_id: int,
    *,
    reason: str,
    cancelled_by: int,
    may_cancel_any: bool,
    funding_actor: TokenData | None = None,
    actor: TokenData | None = None,
) -> PaymentResponse:
    """Contre-passe un versement : il reste, marqué annulé, avec sa raison.

    On ne supprime pas une écriture de caisse, on l'annule en laissant une
    trace au moins aussi visible que l'encaissement — c'est le principe
    d'intangibilité, et c'est aussi la seule parade au caissier qui
    encaisserait puis effacerait. Le motif est donc obligatoire : il figure sur
    le bordereau et sur le reçu réimprimé.

    **Les allocations survivent** — c'est l'historique de la famille, et le
    guichet le lui montre. Elles cessent de compter parce que tous les totaux
    joignent `Payment` et filtrent `status == 'completed'` : ne jamais écrire
    un consommateur d'allocations sans ce filtre, sous peine de ressusciter de
    l'argent annulé dans un solde.

    Les statuts de TOUS les frais touchés sont recalculés dans la même
    transaction : un solde à moitié rendu serait pire qu'un solde faux, parce
    qu'il aurait l'air juste.

    Ne sert que le cas où **aucun argent n'a bougé** : une saisie en trop, un
    double. Un encaissement réel mais non dû se rembourse ou se reporte en
    avoir — l'annuler ferait disparaître un billet qui est dans le tiroir, et
    la caisse serait en excédent inexpliqué à la clôture. Celui-là n'existe
    toujours pas. Une imputation sur le mauvais frais, en revanche, se déplace
    désormais sans toucher au versement : voir `reallocation`. Annuler
    161 000 F pour en déplacer 3 000 laissait au journal une annulation hors de
    proportion avec l'erreur, et à la famille un reçu qui la racontait.

    `may_cancel_any` est sans valeur par défaut à dessein : c'est un garde de
    sécurité, et un défaut permissif le désactiverait en silence chez le
    premier appelant qui l'oublierait. `False` correspond au caissier — il ne
    corrige qu'un versement qu'il a lui-même saisi, et seulement tant que sa
    journée n'est pas clôturée. Après clôture, l'écart a été constaté et signé,
    revenir dessus rendrait faux un document déjà remis.
    """
    motif = motif_valide(reason)

    async with db.begin_nested():
        await repo.lock_payment_enrollment(db, payment_id)
        payment = await _load_payment_for_transition(db, payment_id)
        current = payment.status
        _ensure_transition_allowed(current, "cancelled")

        if funding_actor is not None:
            if (
                payment.method != INSTITUTIONAL_FUNDING
                or current != PaymentStatus.PENDING.value
                or funding_actor.user_id != cancelled_by
            ):
                raise BusinessValidationError(
                    "Seule une prise en charge en attente peut être rejetée."
                )
            policy = await funding_policy.get_settings(db, lock=True)
            await funding_policy.ensure_checker(db, funding_actor, payment.received_by, policy)
        elif payment.method == INSTITUTIONAL_FUNDING and current == PaymentStatus.PENDING.value:
            raise PermissionDeniedError("funding:validate")
        else:
            await ensure_may_correct(
                db,
                payment,
                actor_id=cancelled_by,
                actor=actor,
                geste="annulé",
                may_any=may_cancel_any,
            )

        # Snapshot des allocations pour l'audit avant la transition
        allocations_snapshot = [
            {"enrollment_fee_id": a.enrollment_fee_id, "amount": str(a.amount)}
            for a in payment.allocations
        ]
        affected_fee_ids = [a.enrollment_fee_id for a in payment.allocations]

        payment.status = PaymentStatus.CANCELLED.value
        payment.cancelled_at = datetime.now(UTC).replace(tzinfo=None)
        payment.cancelled_by = cancelled_by
        payment.cancellation_reason = motif
        await db.flush()

        touches = []
        for fee_id in sorted(set(affected_fee_ids)):
            fee = await repo.get_enrollment_fee_for_update(db, fee_id)
            if fee is not None:
                touches.append(fee)
        verses = await repo.completed_amounts_for_locked_fees(db, [fee.id for fee in touches])
        for fee in touches:
            recompute_fee_status(fee, verses.get(fee.id, Decimal("0")))
        await db.flush()

        await audit_log(
            db,
            entity_type="payment",
            action=AuditAction.UPDATE,
            user_id=cancelled_by,
            entity_id=payment.id,
            old_values={"status": status_value(current)},
            new_values={
                "status": payment.status,
                "cancellation_reason": motif,
                "cancelled_allocations": allocations_snapshot,
                "recomputed_fee_ids": affected_fee_ids,
                # Un refus du contrôleur est un rejet, distinct d'une annulation.
                **(
                    {"funding_decision": ("rejected" if funding_actor is not None else "cancelled")}
                    if payment.method == INSTITUTIONAL_FUNDING
                    else {}
                ),
            },
        )

    await db.commit()

    refreshed = await repo.get_payment_with_allocations(db, payment.id)
    if refreshed is None:
        raise NotFoundError("Payment", payment.id)
    return payment_to_response(refreshed)
