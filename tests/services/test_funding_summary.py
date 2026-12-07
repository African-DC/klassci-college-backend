"""Le bilan des prises en charge : quatre états qui additionnent le total enregistré.

Un bilan par financeur, en une requête. Les quatre états (en attente, validé,
rejeté, annulé) rendent exactement ce qui a été enregistré. Un état qui ne rentre
dans aucun des quatre fait échouer le bilan, au lieu de disparaître.

Les tests exécutent `funding_summary` sur une base SQLite aux tables du modèle.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.funding import FundingCategory, FundingOrganization
from app.repositories.payment_filters import PaymentFilters
from app.services.payments.funding_summary import funding_summary
from tests.services.funding_sqlite import (
    AsyncBridge,
    ajouter_inscription,
    base_funding,
    jour,
    versement,
)

CAISSIERE = 10
AUTRE_CAISSE = 11
CONTROLEUR = 20
SCOLARITE = 300
JOUR = date(2026, 9, 10)
MAINTENANT = datetime.now(UTC).replace(tzinfo=None)
VALIDATION = {"funding_validated_by": CONTROLEUR, "funding_validated_at": MAINTENANT}


@pytest.fixture
def base() -> Iterator[tuple[AsyncBridge, Session]]:
    with base_funding() as (db, session):
        ajouter_inscription(session, categories={SCOLARITE: ("Scolarité", Decimal("120000"))})
        session.add(FundingCategory(id=1, code="collectivite", name="Collectivité", active=True))
        session.flush()
        session.add_all(
            [
                FundingOrganization(
                    id=1, code="mairie", name="Mairie actuelle", category_id=1, active=True
                ),
                FundingOrganization(
                    id=2, code="fondation", name="Fondation", category_id=1, active=True
                ),
            ]
        )
        session.flush()

        quand = jour(JOUR)
        funding = {"methode": "institutional_funding", "par": CAISSIERE, "quand": quand}
        # Organisme 1, nom historique différent du nom actuel.
        versement(
            session,
            pid=1,
            montant="10000",
            statut="pending",
            funding_organization_id=1,
            funding_organization_name="Mairie historique",
            imputations={SCOLARITE: "4000"},
            **funding,
        )
        versement(
            session,
            pid=2,
            montant="20000",
            statut="completed",
            funding_organization_id=1,
            funding_organization_name="Mairie historique",
            imputations={SCOLARITE: "12000"},
            **VALIDATION,
            **funding,
        )
        # Encaissé sans validation (politique désactivée) : c'est un validé.
        versement(
            session,
            pid=3,
            montant="5000",
            statut="completed",
            funding_organization_id=1,
            funding_organization_name="Mairie historique",
            **funding,
        )
        # Refusé par le contrôleur : jamais validé.
        versement(
            session,
            pid=4,
            montant="8000",
            statut="cancelled",
            funding_organization_id=1,
            funding_organization_name="Mairie historique",
            par=AUTRE_CAISSE,
            quand=quand,
            methode="institutional_funding",
        )
        # Validé puis annulé : une trace de validation existe.
        versement(
            session,
            pid=5,
            montant="7000",
            statut="cancelled",
            funding_organization_id=1,
            funding_organization_name="Mairie historique",
            par=AUTRE_CAISSE,
            quand=quand,
            methode="institutional_funding",
            **VALIDATION,
        )
        # Organisme 2 : son nom actuel doit s'afficher, pas le nom historique.
        versement(
            session,
            pid=6,
            montant="4000",
            statut="completed",
            funding_organization_id=2,
            funding_organization_name="Fondation ancienne",
            **VALIDATION,
            **funding,
        )
        # Financeur sans ligne d'organisme : le nom historique sert de repli.
        versement(
            session,
            pid=7,
            montant="1000",
            statut="pending",
            funding_organization_id=3,
            funding_organization_name="Ancien financeur",
            **funding,
        )
        # Un encaissement ordinaire : hors du bilan des prises en charge.
        versement(
            session,
            pid=8,
            montant="99000",
            statut="completed",
            methode="cash",
            par=CAISSIERE,
            quand=quand,
        )
        yield AsyncBridge(session), session


def _par_id(bilan, identifiant: int):
    return next(o for o in bilan.organizations if o.funding_organization_id == identifiant)


async def test_les_quatre_etats_additionnent_le_total_enregistre(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    bilan = await funding_summary(db, filters=PaymentFilters())  # type: ignore[arg-type]

    mairie = _par_id(bilan, 1)
    assert mairie.payment_count == 5
    assert mairie.total_recorded == 50000
    assert mairie.total_pending == 10000
    assert mairie.total_validated == 25000
    assert mairie.total_rejected == 8000
    assert mairie.total_cancelled == 7000
    assert (
        mairie.total_pending
        + mairie.total_validated
        + mairie.total_rejected
        + mairie.total_cancelled
        == mairie.total_recorded
    )


async def test_le_total_additionne_les_financeurs(base: tuple[AsyncBridge, Session]) -> None:
    db, _ = base

    bilan = await funding_summary(db, filters=PaymentFilters())  # type: ignore[arg-type]

    # 5 versements à l'organisme 1, 1 à l'organisme 2, 1 au financeur sans ligne.
    assert bilan.totals.payment_count == 7
    assert bilan.totals.total_recorded == 55000
    assert bilan.totals.total_pending == 11000
    assert bilan.totals.total_validated == 29000
    assert bilan.totals.total_rejected == 8000
    assert bilan.totals.total_cancelled == 7000


async def test_le_nom_affiche_est_celui_de_l_organisme_actuel(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    bilan = await funding_summary(db, filters=PaymentFilters())  # type: ignore[arg-type]

    assert _par_id(bilan, 1).name == "Mairie actuelle"
    assert _par_id(bilan, 2).name == "Fondation"


async def test_sans_organisme_le_nom_historique_sert_de_repli(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    bilan = await funding_summary(db, filters=PaymentFilters())  # type: ignore[arg-type]

    assert _par_id(bilan, 3).name == "Ancien financeur"
    assert _par_id(bilan, 3).total_pending == 1000


async def test_un_encaissement_ordinaire_est_hors_du_bilan(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    bilan = await funding_summary(db, filters=PaymentFilters())  # type: ignore[arg-type]

    # Le versement de 99 000 espèces n'entre pas : le total reste celui des prises en charge.
    assert bilan.totals.total_recorded == 55000
    assert all(o.funding_organization_id in {1, 2, 3} for o in bilan.organizations)


async def test_sans_filtre_de_categorie_le_nom_de_categorie_est_absent(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    bilan = await funding_summary(db, filters=PaymentFilters())  # type: ignore[arg-type]

    assert all(o.category_name is None for o in bilan.organizations)


async def test_un_etat_inconnu_fait_echouer_le_bilan(
    base: tuple[AsyncBridge, Session],
) -> None:
    """REFUNDED n'est posé par rien aujourd'hui. S'il apparaît, il ne doit pas
    disparaître du bilan sans qu'on le voie."""
    db, session = base
    versement(
        session,
        pid=9,
        montant="1000",
        statut="refunded",
        funding_organization_id=2,
        funding_organization_name="Fondation",
        methode="institutional_funding",
        par=CAISSIERE,
        quand=jour(JOUR),
    )

    with pytest.raises(RuntimeError, match="incohérent"):
        await funding_summary(db, filters=PaymentFilters())  # type: ignore[arg-type]


async def test_le_filtre_de_categorie_ne_somme_que_la_part_de_la_categorie(
    base: tuple[AsyncBridge, Session],
) -> None:
    """Seuls les versements 1 et 2 portent une imputation sur la scolarité.

    Le 1 est en attente (4 000), le 2 est validé (12 000). Les autres versements
    de l'organisme 1 ne touchent pas la catégorie et disparaissent du bilan.
    """
    db, _ = base

    bilan = await funding_summary(
        db,  # type: ignore[arg-type]
        filters=PaymentFilters(fee_category_id=SCOLARITE),
    )

    mairie = _par_id(bilan, 1)
    assert mairie.category_name == "Scolarité"
    assert mairie.payment_count == 2
    assert mairie.total_recorded == 16000
    assert mairie.total_pending == 4000
    assert mairie.total_validated == 12000
    assert mairie.total_rejected == 0
    assert mairie.total_cancelled == 0
    assert [o.funding_organization_id for o in bilan.organizations] == [1]
    assert bilan.totals.payment_count == 2


async def test_le_filtre_de_caisse_restreint_le_bilan(
    base: tuple[AsyncBridge, Session],
) -> None:
    """Une caissière ne lit que ses propres prises en charge, comme la liste."""
    db, _ = base

    bilan = await funding_summary(
        db,  # type: ignore[arg-type]
        filters=PaymentFilters(received_by=CAISSIERE),
    )

    mairie = _par_id(bilan, 1)
    assert mairie.payment_count == 3
    assert mairie.total_recorded == 35000
    assert mairie.total_rejected == 0
    assert mairie.total_cancelled == 0


async def test_le_bilan_tient_en_une_requete_par_etat(
    base: tuple[AsyncBridge, Session],
) -> None:
    """Pas de N+1 : une requête groupée par financeur, aucune par organisme."""
    db, session = base
    executees: list[str] = []
    moteur = session.get_bind()

    def compter(_conn, _cursor, statement, *_args):
        executees.append(statement)

    event.listen(moteur, "before_cursor_execute", compter)
    try:
        await funding_summary(db, filters=PaymentFilters())  # type: ignore[arg-type]
    finally:
        event.remove(moteur, "before_cursor_execute", compter)

    assert len(executees) == 1
