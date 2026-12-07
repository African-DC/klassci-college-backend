"""Une validation ne peut pas transformer une ventilation périmée en argent."""

from decimal import Decimal

import pytest

from app.core.exceptions import AllocationInvariantError, BusinessValidationError
from app.models.fee import EnrollmentFee, Payment, PaymentAllocation
from app.services.payments.pending_validation import check_pending_allocation


def fee(
    identifier: int = 1, *, status: str = "pending", enrollment_id: int = 10
) -> EnrollmentFee:
    return EnrollmentFee(
        id=identifier,
        enrollment_id=enrollment_id,
        amount=Decimal("100000"),
        status=status,
    )


def pending(amount: str = "60000", allocation: str = "60000") -> Payment:
    return Payment(
        enrollment_id=10,
        amount=Decimal(amount),
        status="pending",
        allocations=[PaymentAllocation(enrollment_fee_id=1, amount=Decimal(allocation))],
    )


def test_pending_payment_preserves_its_allocation() -> None:
    target = fee(status="partial")
    assert check_pending_allocation(pending(), [target], {1: Decimal("40000")}) == [
        (target, Decimal("60000"))
    ]


def test_other_payment_has_consumed_the_balance() -> None:
    with pytest.raises(BusinessValidationError):
        check_pending_allocation(
            pending(), [fee(status="partial"), fee(2)], {1: Decimal("50000")}
        )


@pytest.mark.parametrize("status", ["paid", "waived", "in_kind"])
def test_non_payable_fee_is_refused(status: str) -> None:
    with pytest.raises(BusinessValidationError):
        check_pending_allocation(pending(), [fee(status=status)], {})


def test_another_enrollment_is_refused() -> None:
    with pytest.raises(BusinessValidationError):
        check_pending_allocation(pending(), [fee(enrollment_id=11)], {})


def test_incomplete_allocation_is_not_recascaded() -> None:
    with pytest.raises(AllocationInvariantError):
        check_pending_allocation(pending(allocation="20000"), [fee(), fee(2)], {})


def test_non_positive_allocation_is_refused() -> None:
    with pytest.raises(BusinessValidationError):
        check_pending_allocation(pending(allocation="0"), [fee()], {})
