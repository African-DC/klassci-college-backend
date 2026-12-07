"""Le bandeau d'une catégorie de frais ne compte que la part imputée sur elle.

Un versement de 100 000 F, dont 60 000 sur la scolarité et 40 000 sur la tenue,
comptait 100 000 dans le bandeau filtré sur la scolarité. Le filtre ne retenait
bien que les versements qui touchent la catégorie, mais il additionnait leur
montant entier. Désormais, seule la part de la catégorie est sommée ; le nombre
de versements reste un comptage distinct.

Les tests exécutent la vraie agrégation sur SQLite.
"""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.orm import Session

from app.repositories.payment_filters import PaymentFilters
from app.services.payments import query
from tests.services.funding_sqlite import (
    AsyncBridge,
    ajouter_inscription,
    base_funding,
    jour,
    versement,
)

CAISSIERE = 10
SCOLARITE = 300
TENUE = 301
JOUR = date(2026, 9, 10)


@pytest.fixture
def base() -> Iterator[tuple[AsyncBridge, Session]]:
    with base_funding() as (db, session):
        ajouter_inscription(
            session,
            categories={
                SCOLARITE: ("Scolarité", Decimal("120000")),
                TENUE: ("Tenue", Decimal("18000")),
            },
        )
        quand = jour(JOUR)
        # 100 000 F encaissés : 60 000 sur la scolarité, 40 000 sur la tenue.
        versement(
            session,
            pid=1,
            montant="100000",
            statut="completed",
            par=CAISSIERE,
            quand=quand,
            imputations={SCOLARITE: "60000", TENUE: "40000"},
        )
        # 50 000 F en attente : 20 000 sur la scolarité, 30 000 sur la tenue.
        versement(
            session,
            pid=2,
            montant="50000",
            statut="pending",
            par=CAISSIERE,
            quand=quand,
            imputations={SCOLARITE: "20000", TENUE: "30000"},
        )
        # 10 000 F annulés, uniquement sur la scolarité.
        versement(
            session,
            pid=3,
            montant="10000",
            statut="cancelled",
            par=CAISSIERE,
            quand=quand,
            imputations={SCOLARITE: "10000"},
        )
        # 5 000 F encaissés, uniquement sur la tenue : hors du périmètre scolarité.
        versement(
            session,
            pid=4,
            montant="5000",
            statut="completed",
            par=CAISSIERE,
            quand=quand,
            imputations={TENUE: "5000"},
        )
        session.flush()
        yield AsyncBridge(session), session


def _recouvrement_neutralise():
    """Le recouvrement (dettes de l'école) ne se filtre pas par catégorie : hors sujet ici."""
    return (
        patch(
            "app.services.payments.query.installment_repository.mandatory_total_for_year",
            new=AsyncMock(return_value=Decimal("0")),
        ),
        patch(
            "app.services.payments.query.fees_paid.paid_on_mandatory_for_year",
            new=AsyncMock(return_value=Decimal("0")),
        ),
    )


async def _bilan(db: AsyncBridge, **filtres):
    a, b = _recouvrement_neutralise()
    with a, b:
        return await query.get_payments_summary(
            db,  # type: ignore[arg-type]
            filters=PaymentFilters(**filtres),
        )


async def test_sans_categorie_le_bilan_est_inchange(base: tuple[AsyncBridge, Session]) -> None:
    db, _ = base

    bilan = await _bilan(db)

    assert bilan.total_collected == 105000
    assert bilan.total_pending == 50000
    assert bilan.total_cancelled == 10000
    assert bilan.payment_count == 4


async def test_la_categorie_ne_somme_que_sa_part_encaissee(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    bilan = await _bilan(db, fee_category_id=SCOLARITE)

    # 60 000 sur la scolarité pour le versement de 100 000 ; pas 100 000.
    assert bilan.total_collected == 60000


async def test_la_categorie_ne_somme_que_sa_part_en_attente_et_annulee(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    bilan = await _bilan(db, fee_category_id=SCOLARITE)

    assert bilan.total_pending == 20000
    assert bilan.total_cancelled == 10000


async def test_le_nombre_de_versements_compte_chaque_versement_une_fois(
    base: tuple[AsyncBridge, Session],
) -> None:
    """Les versements 1, 2 et 3 touchent la scolarité, le 4 non : trois, pas quatre.

    Le comptage est celui des versements. Une même catégorie ne peut porter qu'une
    ligne d'inscription, donc une seule imputation par versement ici.
    """
    db, _ = base

    bilan = await _bilan(db, fee_category_id=SCOLARITE)

    assert bilan.payment_count == 3


async def test_la_categorie_tenue_donne_sa_propre_part(base: tuple[AsyncBridge, Session]) -> None:
    db, _ = base

    bilan = await _bilan(db, fee_category_id=TENUE)

    # 40 000 du versement 1 et 5 000 du versement 4 ; 30 000 en attente sur le 2.
    assert bilan.total_collected == 45000
    assert bilan.total_pending == 30000
    assert bilan.payment_count == 3


async def test_la_part_de_la_categorie_suit_le_cloisonnement_de_caisse(
    base: tuple[AsyncBridge, Session],
) -> None:
    """Vue d'une caissière : « encaissé par vous » est lui aussi la part de la catégorie."""
    db, _ = base

    a, b = _recouvrement_neutralise()
    with a, b:
        bilan = await query.get_payments_summary(
            db,  # type: ignore[arg-type]
            received_by=CAISSIERE,
            filters=PaymentFilters(fee_category_id=SCOLARITE, received_by=CAISSIERE),
        )

    assert bilan.total_paid == 60000
    assert bilan.total_collected == 60000
    assert bilan.payment_count == 3


async def test_une_inscription_sans_versement_sur_la_categorie_est_a_zero(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    bilan = await _bilan(db, fee_category_id=999)

    assert bilan.total_collected == 0
    assert bilan.payment_count == 0
