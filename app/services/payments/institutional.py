"""Règles propres aux versements par un tiers, sans moteur parallèle."""

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessValidationError, PaymentMethodNotAllowedError
from app.models.funding import FundingCategory, FundingOrganization
from app.repositories import funding_repository as repo
from app.schemas.payment import EnrollmentPaymentCreate
from app.services.funding_policy import get_settings


@dataclass(frozen=True, slots=True)
class FundingContext:
    organization_id: int
    organization_name: str
    category_name: str
    validation_required: bool
    request_hash: str


def request_hash(enrollment_id: int, actor_id: int, data: EnrollmentPaymentCreate) -> str:
    directed: dict[int, Decimal] = {}
    for line in data.allocations:
        directed[line.enrollment_fee_id] = (
            directed.get(line.enrollment_fee_id, Decimal("0")) + line.amount
        )
    payload = {
        "enrollment_id": enrollment_id,
        "actor_id": actor_id,
        "amount": str(data.amount.normalize()),
        "method": data.method,
        "organization_id": data.funding_organization_id,
        "reference": data.reference,
        "notes": data.notes,
        "allocations": [(key, str(value.normalize())) for key, value in sorted(directed.items())],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


async def load_context(
    db: AsyncSession, enrollment_id: int, actor_id: int, data: EnrollmentPaymentCreate
) -> FundingContext:
    policy = await get_settings(db, lock=True)
    if not policy.funding_enabled:
        raise PaymentMethodNotAllowedError("Les prises en charge ne sont pas activées.")
    if data.funding_organization_id is None:
        raise BusinessValidationError("Sélectionnez un organisme financeur.")
    org = await repo.get_entry(db, FundingOrganization, data.funding_organization_id, lock=True)
    if org is None or not org.active:
        raise BusinessValidationError("Cet organisme financeur n'est pas disponible.")
    category = await repo.get_entry(db, FundingCategory, org.category_id, lock=True)
    if category is None or not category.active:
        raise BusinessValidationError("Cet organisme financeur n'est pas disponible.")
    return FundingContext(
        org.id,
        org.name,
        category.name,
        policy.funding_validation_required,
        request_hash(enrollment_id, actor_id, data),
    )
