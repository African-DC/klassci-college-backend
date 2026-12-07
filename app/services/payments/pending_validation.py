"""Revalider une ventilation en attente avant de la rendre encaissée."""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessValidationError
from app.models.enrollment import Enrollment, is_closed
from app.models.fee import EnrollmentFee, Payment
from app.repositories import payment_repository as repo
from app.services.payments._allocation import resolve_allocation
from app.services.payments.allocation_invariant import verifier


def check_pending_allocation(
    payment: Payment, fees: list[EnrollmentFee], paid: dict[int, Decimal]
) -> list[tuple[EnrollmentFee, Decimal]]:
    """Rejoue exactement la répartition mémorisée, jamais une nouvelle cascade."""
    lines = [(row.enrollment_fee_id, row.amount) for row in payment.allocations]
    if payment.enrollment_id is None or payment.amount <= 0 or not lines:
        raise BusinessValidationError("Ce versement en attente ne peut pas être validé.")
    if any(amount <= 0 for _, amount in lines):
        raise BusinessValidationError("Une imputation du versement est invalide.")
    verifier(payment.amount, lines)
    if sum((amount for _, amount in lines), Decimal("0")) != payment.amount:
        raise BusinessValidationError("La ventilation du versement ne couvre pas son montant.")
    fees_with_paid = [
        (fee, paid.get(fee.id, Decimal("0")))
        for fee in fees
        if fee.enrollment_id == payment.enrollment_id
    ]
    outcome = resolve_allocation(payment.amount, fees_with_paid, lines)
    if outcome.problems:
        raise BusinessValidationError(outcome.problems[0].message)
    if outcome.surplus or {fee.id: amount for fee, amount in outcome.splits} != dict(lines):
        raise BusinessValidationError("La répartition a changé. Annulez puis ressaisissez.")
    return outcome.splits


async def lock_and_check_pending(
    db: AsyncSession, payment: Payment
) -> tuple[list[tuple[EnrollmentFee, Decimal]], dict[int, Decimal]]:
    """Le paiement est déjà verrouillé par le service de transition.

    Les frais sont verrouillés avant de relire les allocations complétées.
    La lecture verrouillante voit les derniers commits MySQL, même si une
    lecture ordinaire a déjà ouvert un snapshot REPEATABLE READ.
    """
    if payment.enrollment_id is None:
        raise BusinessValidationError("Le versement ne référence plus d'inscription.")
    status = (
        await db.execute(select(Enrollment.status).where(Enrollment.id == payment.enrollment_id))
    ).scalar_one_or_none()
    if status is None or is_closed(status):
        raise BusinessValidationError("Cette inscription est clôturée ou inexistante.")
    fees = await repo.get_enrollment_fees_ordered_by_priority(db, payment.enrollment_id, lock=True)
    paid = await repo.completed_amounts_for_locked_fees(db, [fee.id for fee in fees])
    return check_pending_allocation(payment, fees, paid), paid
