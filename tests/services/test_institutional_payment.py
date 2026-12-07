"""Contrat de saisie, identité du financeur, et opt-in explicite."""

from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.core.dependencies import TokenData
from app.core.exceptions import BusinessValidationError, PaymentMethodNotAllowedError
from app.core.payment_methods import DRAWER_METHODS, INSTITUTIONAL_FUNDING
from app.schemas.funding_policy import FundingPolicy
from app.schemas.payment import EnrollmentPaymentCreate, PaymentCreate
from app.services import funding_policy
from app.services.payments import institutional
from app.services.payments import methods as payment_methods

BASE = {
    "amount": "20000",
    "method": INSTITUTIONAL_FUNDING,
    "reference": "VIR-2026-12",
    "idempotency_key": "unique-test-key",
    "funding_organization_id": 7,
}
ACTOR = TokenData(user_id=1, tenant_id="local", email="maker@example.org")


@pytest.mark.parametrize("field", ["reference", "idempotency_key", "funding_organization_id"])
def test_required_fields(field: str) -> None:
    data = {key: value for key, value in BASE.items() if key != field}
    with pytest.raises(ValidationError):
        EnrollmentPaymentCreate.model_validate(data)


def test_legacy_and_other_methods_refuse_funding() -> None:
    with pytest.raises(ValidationError):
        PaymentCreate.model_validate({**BASE, "enrollment_fee_id": 1})
    with pytest.raises(ValidationError):
        EnrollmentPaymentCreate.model_validate({**BASE, "method": "cash"})
    assert INSTITUTIONAL_FUNDING not in DRAWER_METHODS


def test_request_hash_binds_the_financeur_and_the_maker() -> None:
    data = EnrollmentPaymentCreate.model_validate(BASE)
    first = institutional.request_hash(1, 1, data)
    assert first != institutional.request_hash(1, 2, data)
    assert first != institutional.request_hash(2, 1, data)
    other = EnrollmentPaymentCreate.model_validate({**BASE, "funding_organization_id": 8})
    assert first != institutional.request_hash(1, 1, other)


@pytest.mark.asyncio
async def test_inactive_or_missing_organization_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        institutional,
        "get_settings",
        AsyncMock(
            return_value=FundingPolicy(
                funding_enabled=True,
                funding_validation_required=True,
                funding_allow_self_validation=False,
            )
        ),
    )
    monkeypatch.setattr(institutional.repo, "get_entry", AsyncMock(return_value=None))
    with pytest.raises(BusinessValidationError):
        await institutional.load_context(
            AsyncMock(), 1, 1, EnrollmentPaymentCreate.model_validate(BASE)
        )


@pytest.mark.asyncio
async def test_school_must_enable_even_if_permission_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        funding_policy,
        "get_settings",
        AsyncMock(
            return_value=FundingPolicy(
                funding_enabled=False,
                funding_validation_required=True,
                funding_allow_self_validation=False,
            )
        ),
    )
    monkeypatch.setattr(
        payment_methods, "granted_methods", AsyncMock(return_value={INSTITUTIONAL_FUNDING})
    )
    with pytest.raises(PaymentMethodNotAllowedError):
        await payment_methods.ensure_method_allowed(AsyncMock(), ACTOR, INSTITUTIONAL_FUNDING)
