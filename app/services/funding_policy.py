"""Réglage tenant et contrôle de séparation Maker-Checker."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, audit_log
from app.core.dependencies import TokenData, resolve_permission
from app.core.exceptions import BusinessValidationError, PermissionDeniedError
from app.models.academic import SchoolSettings
from app.schemas.funding_policy import FundingPolicy, FundingSurplusPolicy
from app.services import admin_service

#: Les politiques de trop-perçu qu'un établissement peut enregistrer. Les autres
#: se lisent, sans s'enregistrer : aucun établissement ne doit s'y fier avant
#: que leur règle soit écrite.
SURPLUS_ENREGISTRABLES = frozenset({FundingSurplusPolicy.REFUSER})
DISPONIBLE_PROCHAINEMENT = "Disponible prochainement"


async def get_settings(db: AsyncSession, *, lock: bool = False) -> FundingPolicy:
    stmt = select(SchoolSettings).limit(1)
    if lock:
        stmt = stmt.with_for_update(read=True).execution_options(populate_existing=True)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        return FundingPolicy(
            funding_enabled=False,
            funding_validation_required=True,
            funding_allow_self_validation=False,
            funding_surplus_policy=FundingSurplusPolicy.REFUSER,
        )
    return FundingPolicy.model_validate(row)


def valeurs_a_ecrire(data: FundingPolicy) -> dict[str, Any]:
    """Ce que la mise à jour écrit : les champs que le client a envoyés, et rien d'autre.

    Un client d'avant la politique du trop-perçu n'envoie pas ce champ : sa
    mise à jour ne doit pas remettre la valeur en base à `refuser`.
    """
    return data.model_dump(mode="json", include=set(data.model_fields_set))


def _refuser_non_disponible(data: FundingPolicy) -> None:
    """Refuse, avant toute lecture en base, une politique de trop-perçu non livrée."""
    if "funding_surplus_policy" not in data.model_fields_set:
        return
    if data.funding_surplus_policy not in SURPLUS_ENREGISTRABLES:
        raise BusinessValidationError(DISPONIBLE_PROCHAINEMENT)


async def update_settings(
    db: AsyncSession, data: FundingPolicy, *, actor: TokenData
) -> FundingPolicy:
    _refuser_non_disponible(data)
    await admin_service.get_school_settings(db)
    stmt = select(SchoolSettings).limit(1).with_for_update()
    row = (await db.execute(stmt.execution_options(populate_existing=True))).scalar_one()
    before = FundingPolicy.model_validate(row)
    ecrire = valeurs_a_ecrire(data)
    apres = FundingPolicy.model_validate({**before.model_dump(mode="json"), **ecrire})
    if apres == before:
        return before
    for key, value in ecrire.items():
        setattr(row, key, value)
    await db.flush()
    await audit_log(
        db,
        entity_type="school_settings",
        entity_id=row.id,
        action=AuditAction.UPDATE,
        user_id=actor.user_id,
        old_values=before.model_dump(mode="json"),
        new_values=apres.model_dump(mode="json"),
    )
    await db.commit()
    return apres


async def ensure_checker(
    db: AsyncSession, actor: TokenData, maker_id: int | None, policy: FundingPolicy
) -> None:
    """Un validateur doit détenir son droit, même si la politique change."""
    if not await resolve_permission(actor, db, "funding:validate"):
        raise PermissionDeniedError("funding:validate")
    if maker_id is None:
        raise PermissionDeniedError("Créateur du versement non identifiable")
    if maker_id != actor.user_id:
        return
    if not policy.funding_allow_self_validation:
        raise PermissionDeniedError("Le créateur ne peut pas valider son propre versement")
    if not await resolve_permission(actor, db, "funding:validate:self"):
        raise PermissionDeniedError("funding:validate:self")
