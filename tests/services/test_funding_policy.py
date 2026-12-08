"""La politique n'autorise jamais une auto-validation implicitement."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.core.dependencies import TokenData
from app.core.exceptions import PermissionDeniedError
from app.models.enrollment import EnrollmentStatus
from app.schemas.funding_policy import FundingPolicy
from app.services import funding_policy
from app.services.payments._response import _attend_validation
from app.services.tenants.permissions import ROLE_DEFINITIONS

ACTOR = TokenData(user_id=7, tenant_id="local", email="direction@college.ci")


def policy(allow_self: bool = False) -> FundingPolicy:
    return FundingPolicy(
        funding_enabled=True,
        funding_validation_required=True,
        funding_allow_self_validation=allow_self,
    )


def test_inconsistent_policy_is_refused() -> None:
    with pytest.raises(ValidationError):
        FundingPolicy(
            funding_enabled=True,
            funding_validation_required=False,
            funding_allow_self_validation=True,
        )


def test_sensitive_permissions_are_not_granted_by_default() -> None:
    """Seul le comptable saisit une prise en charge d'office, et il ne la valide pas."""
    for name, definition in ROLE_DEFINITIONS.items():
        droits = definition["permissions"]
        assert "funding:validate:self" not in droits
        assert ("payments:method:institutional_funding" in droits) == (name == "accountant")
    assert "funding:validate" not in ROLE_DEFINITIONS["accountant"]["permissions"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("maker_id", "allow_self", "grants", "allowed"),
    [
        (8, False, {"funding:validate"}, True),
        (8, True, set(), False),
        (None, True, {"funding:validate", "funding:validate:self"}, False),
        (7, False, {"funding:validate", "funding:validate:self"}, False),
        (7, True, {"funding:validate"}, False),
        (7, True, {"funding:validate", "funding:validate:self"}, True),
    ],
)
async def test_checker_requires_explicit_rights(
    monkeypatch: pytest.MonkeyPatch,
    maker_id: int | None,
    allow_self: bool,
    grants: set[str],
    allowed: bool,
) -> None:
    async def permission(_actor: TokenData, _db: object, slug: str) -> bool:
        return slug in grants

    monkeypatch.setattr(funding_policy, "resolve_permission", permission)
    if allowed:
        await funding_policy.ensure_checker(AsyncMock(), ACTOR, maker_id, policy(allow_self))
    else:
        with pytest.raises(PermissionDeniedError):
            await funding_policy.ensure_checker(AsyncMock(), ACTOR, maker_id, policy(allow_self))


@pytest.mark.parametrize("status", ["pending", "cancelled"])
def test_pending_funding_does_not_offer_enrollment_validation(status: str) -> None:
    payment = SimpleNamespace(
        method="institutional_funding",
        status=status,
        enrollment=SimpleNamespace(status=EnrollmentStatus.PROSPECT),
    )
    assert not _attend_validation(payment)
