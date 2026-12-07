"""Bilan des prises en charge par financeur, en une seule requête.

Quatre états, lus sur les seules colonnes existantes :

- en attente : `PENDING` ;
- validé : `COMPLETED`, y compris une prise en charge encaissée sans validation
  quand la politique ne l'exige pas ;
- rejeté : `CANCELLED` sans aucune trace de validation ;
- annulé : `CANCELLED` ayant une trace de validation.

**Limite connue.** Une prise en charge encaissée sans validation (politique
désactivée), puis annulée plus tard, n'a aucune trace de validation : elle tombe
dans « rejeté » alors qu'elle était « validée ». Aucune colonne ne garde le
passage par `COMPLETED`. Le corriger demande une colonne de plus, ou une lecture
du journal d'audit, que ce bilan ne fait pas.

REFUNDED et FAILED : rien ne les pose aujourd'hui. Un versement dans l'un de ces
états ne rentre dans aucun des quatre montants. Le bilan échoue alors, avec une
erreur journalisée, plutôt que de l'omettre en silence.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, case, distinct, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.payment_methods import INSTITUTIONAL_FUNDING
from app.models.fee import FeeCategory, Payment, PaymentStatus
from app.models.funding import FundingOrganization
from app.repositories.payment_filters import (
    PaymentFilters,
    apply_payment_scope,
    montant_du_perimetre,
)
from app.schemas.funding_summary import (
    FundingSummaryAmounts,
    FundingSummaryOrganization,
    FundingSummaryResponse,
)

logger = logging.getLogger(__name__)

#: Le nom affiché quand ni le financeur actuel ni le nom historique ne sont là.
_NOM_INCONNU = "Financeur non renseigné"

_ETATS = ("pending", "validated", "rejected", "cancelled")


def _validee():
    """Une trace de validation existe. La validation écrit les deux colonnes ensemble."""
    return or_(
        Payment.funding_validated_by.is_not(None),
        Payment.funding_validated_at.is_not(None),
    )


def _somme(condition, montant):
    return func.coalesce(func.sum(case((condition, montant), else_=0)), 0)


def _decimaux(ligne: Any) -> dict[str, Decimal]:
    return {nom: Decimal(str(getattr(ligne, nom) or 0)) for nom in ("recorded", *_ETATS)}


def _incoherent(detail: str) -> RuntimeError:
    logger.error("Bilan des prises en charge incohérent : %s", detail)
    return RuntimeError("Bilan des prises en charge incohérent.")


def _schema(payment_count: int, montants: dict[str, Decimal]) -> dict[str, Any]:
    return {
        "payment_count": payment_count,
        "total_recorded": float(montants["recorded"]),
        "total_pending": float(montants["pending"]),
        "total_validated": float(montants["validated"]),
        "total_rejected": float(montants["rejected"]),
        "total_cancelled": float(montants["cancelled"]),
    }


async def funding_summary(db: AsyncSession, *, filters: PaymentFilters) -> FundingSummaryResponse:
    """Les prises en charge du périmètre, groupées par financeur.

    Les filtres sont ceux de la liste des versements, appliqués par le même code.
    Avec une catégorie de frais, chaque montant ne porte que la part imputée sur
    cette catégorie. Le nombre de versements reste un comptage distinct.
    """
    montant, relier = montant_du_perimetre(filters)
    statut = Payment.status
    stmt = relier(
        select(
            Payment.funding_organization_id.label("organization_id"),
            FundingOrganization.name.label("current_name"),
            func.max(Payment.funding_organization_name).label("stored_name"),
            func.count(distinct(Payment.id)).label("payment_count"),
            func.coalesce(func.sum(montant), 0).label("recorded"),
            _somme(statut == PaymentStatus.PENDING.value, montant).label("pending"),
            _somme(statut == PaymentStatus.COMPLETED.value, montant).label("validated"),
            _somme(and_(statut == PaymentStatus.CANCELLED.value, not_(_validee())), montant).label(
                "rejected"
            ),
            _somme(and_(statut == PaymentStatus.CANCELLED.value, _validee()), montant).label(
                "cancelled"
            ),
        )
        .select_from(Payment)
        .outerjoin(
            FundingOrganization,
            FundingOrganization.id == Payment.funding_organization_id,
        )
        .where(Payment.method == INSTITUTIONAL_FUNDING)
        .group_by(Payment.funding_organization_id, FundingOrganization.name)
        .order_by(FundingOrganization.name, Payment.funding_organization_id)
    )
    stmt = await apply_payment_scope(db, stmt, filters)
    lignes = (await db.execute(stmt)).all()

    categorie: str | None = None
    if filters.fee_category_id is not None:
        categorie = (
            await db.execute(
                select(FeeCategory.name).where(FeeCategory.id == filters.fee_category_id)
            )
        ).scalar_one_or_none()

    totaux = dict.fromkeys(("recorded", *_ETATS), Decimal("0"))
    nombre_total = 0
    organisations: list[FundingSummaryOrganization] = []
    for ligne in lignes:
        if ligne.organization_id is None:
            raise _incoherent("un versement de prise en charge n'a pas de financeur")
        montants = _decimaux(ligne)
        somme_des_etats = sum((montants[etat] for etat in _ETATS), Decimal("0"))
        if somme_des_etats != montants["recorded"]:
            raise _incoherent(
                f"financeur {ligne.organization_id} : {montants['recorded']} enregistré, "
                f"{somme_des_etats} réparti entre les quatre états"
            )
        for cle, valeur in montants.items():
            totaux[cle] += valeur
        nombre = int(ligne.payment_count)
        nombre_total += nombre
        organisations.append(
            FundingSummaryOrganization(
                funding_organization_id=int(ligne.organization_id),
                name=ligne.current_name or ligne.stored_name or _NOM_INCONNU,
                category_name=categorie,
                **_schema(nombre, montants),
            )
        )

    return FundingSummaryResponse(
        organizations=organisations,
        totals=FundingSummaryAmounts(**_schema(nombre_total, totaux)),
    )
