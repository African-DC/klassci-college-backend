"""Le total de la caisse du jour ne compte pas une prise en charge en attente.

Une prise en charge en attente n'est pas un encaissement : le contrôleur ne l'a
pas encore acceptée. Elle n'entre donc ni dans le total de la journée, ni dans le
théorique espèces. Les autres versements en attente restent comptés comme avant.

Les trois agrégats de la caisse (journée, toutes caisses, plusieurs journées)
partagent le même prédicat : ils sont vérifiés ensemble.
"""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.repositories import cash_session_repository as repo
from tests.services.funding_sqlite import AsyncBridge, base_funding, jour, versement

CAISSIERE = 10
JOUR = date(2026, 9, 10)


@pytest.fixture
def base() -> Iterator[tuple[AsyncBridge, Session]]:
    with base_funding() as (db, session):
        # Un jour de caisse : deux espèces (dont une en attente), une prise en charge
        # validée, une prise en charge en attente, une prise en charge annulée, un
        # wave, et un versement d'une autre journée qui ne doit jamais entrer.
        versement(
            session,
            pid=1,
            montant="10000",
            statut="completed",
            methode="cash",
            par=CAISSIERE,
            quand=jour(JOUR, 8),
        )
        versement(
            session,
            pid=2,
            montant="5000",
            statut="pending",
            methode="cash",
            par=CAISSIERE,
            quand=jour(JOUR, 9),
        )
        versement(
            session,
            pid=3,
            montant="40000",
            statut="pending",
            methode="institutional_funding",
            par=CAISSIERE,
            quand=jour(JOUR, 9),
        )
        versement(
            session,
            pid=4,
            montant="20000",
            statut="completed",
            methode="institutional_funding",
            par=CAISSIERE,
            quand=jour(JOUR, 10),
        )
        versement(
            session,
            pid=5,
            montant="9000",
            statut="cancelled",
            methode="institutional_funding",
            par=CAISSIERE,
            quand=jour(JOUR, 11),
        )
        versement(
            session,
            pid=6,
            montant="7000",
            statut="completed",
            methode="wave",
            par=CAISSIERE,
            quand=jour(JOUR, 12),
        )
        versement(
            session,
            pid=7,
            montant="99000",
            statut="completed",
            methode="cash",
            par=CAISSIERE,
            quand=jour(date(2026, 9, 9), 10),
        )
        yield db, session


async def test_la_journee_exclut_la_prise_en_charge_en_attente(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    journee = await repo.aggregate_day(db, CAISSIERE, JOUR)  # type: ignore[arg-type]

    # 10 000 espèces + 5 000 espèces en attente + 20 000 validée + 7 000 wave.
    # Les 40 000 en attente et les 9 000 annulés n'y sont pas.
    assert journee.total == Decimal("42000")
    assert journee.count == 4


async def test_le_theorique_especes_ne_bouge_pas(base: tuple[AsyncBridge, Session]) -> None:
    """Le tiroir ne contient que des espèces : une prise en charge n'y entre jamais."""
    db, _ = base

    journee = await repo.aggregate_day(db, CAISSIERE, JOUR)  # type: ignore[arg-type]

    assert journee.cash_total == Decimal("15000")


async def test_une_espece_en_attente_reste_comptee(base: tuple[AsyncBridge, Session]) -> None:
    db, _ = base

    journee = await repo.aggregate_day(db, CAISSIERE, JOUR)  # type: ignore[arg-type]

    assert journee.by_method["cash"].total == Decimal("15000")
    assert journee.by_method["cash"].count == 2


async def test_la_prise_en_charge_validee_reste_comptee(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    journee = await repo.aggregate_day(db, CAISSIERE, JOUR)  # type: ignore[arg-type]

    assert journee.by_method["institutional_funding"].total == Decimal("20000")
    assert journee.by_method["institutional_funding"].count == 1


async def test_toutes_les_caisses_excluent_la_meme_prise_en_charge(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    par_caisse = await repo.aggregate_date_by_cashier(db, JOUR)  # type: ignore[arg-type]
    journee = await repo.aggregate_day(db, CAISSIERE, JOUR)  # type: ignore[arg-type]

    assert par_caisse[CAISSIERE].total == journee.total == Decimal("42000")
    assert par_caisse[CAISSIERE].count == journee.count == 4


async def test_plusieurs_journees_excluent_la_meme_prise_en_charge(
    base: tuple[AsyncBridge, Session],
) -> None:
    db, _ = base

    agregats = await repo.aggregate_days_by_cashier(db, [(CAISSIERE, JOUR)])  # type: ignore[arg-type]

    assert agregats[(CAISSIERE, JOUR)].total == Decimal("42000")
    assert agregats[(CAISSIERE, JOUR)].cash_total == Decimal("15000")
