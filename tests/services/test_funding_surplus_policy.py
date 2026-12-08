"""La politique du trop-perçu : seule la mise en refus s'enregistre, et une mise à jour
qui ne la mentionne pas garde la valeur en base."""

from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.core.dependencies import TokenData
from app.core.exceptions import BusinessValidationError
from app.models.academic import SchoolSettings
from app.schemas.funding_policy import FundingPolicy, FundingSurplusPolicy
from app.services import funding_policy
from tests.services.funding_sqlite import ajouter_reglages, base_funding

ACTOR = TokenData(user_id=7, tenant_id="local", email="direction@college.ci")


def _corps(**extra: object) -> FundingPolicy:
    base: dict[str, object] = {
        "funding_enabled": True,
        "funding_validation_required": True,
        "funding_allow_self_validation": False,
    }
    base.update(extra)
    return FundingPolicy(**base)  # type: ignore[arg-type]


def test_sans_le_champ_la_politique_est_refuser() -> None:
    assert _corps().funding_surplus_policy is FundingSurplusPolicy.REFUSER


def test_les_trois_valeurs_se_lisent() -> None:
    for valeur in ("refuser", "rembourser_financeur", "garder_eleve"):
        assert _corps(funding_surplus_policy=valeur).funding_surplus_policy.value == valeur


def test_une_valeur_inconnue_est_refusee_par_le_schema() -> None:
    with pytest.raises(ValidationError):
        _corps(funding_surplus_policy="rembourser_famille")


def test_un_client_sans_le_champ_n_ecrit_pas_la_politique() -> None:
    """Un client d'avant ce champ ne doit pas remettre la valeur en base à `refuser`."""
    assert funding_policy.valeurs_a_ecrire(_corps()) == {
        "funding_enabled": True,
        "funding_validation_required": True,
        "funding_allow_self_validation": False,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("valeur", ["rembourser_financeur", "garder_eleve"])
async def test_les_deux_autres_politiques_sont_refusees_sans_toucher_la_base(valeur: str) -> None:
    db = AsyncMock()
    with pytest.raises(BusinessValidationError, match="Disponible prochainement"):
        await funding_policy.update_settings(db, _corps(funding_surplus_policy=valeur), actor=ACTOR)
    db.execute.assert_not_awaited()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_la_mise_a_jour_garde_la_politique_stockee_et_ne_la_remet_pas_a_refuser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(funding_policy.admin_service, "get_school_settings", AsyncMock())
    journal = AsyncMock()
    monkeypatch.setattr(funding_policy, "audit_log", journal)
    with base_funding() as (db, session):
        ajouter_reglages(session, validation=True, activé=True)
        ligne = session.query(SchoolSettings).one()
        ligne.funding_surplus_policy = "garder_eleve"
        session.flush()

        apres = await funding_policy.update_settings(db, _corps(funding_enabled=False), actor=ACTOR)

        assert apres.funding_enabled is False
        assert apres.funding_surplus_policy is FundingSurplusPolicy.GARDER_ELEVE
        session.refresh(ligne)
        assert ligne.funding_surplus_policy == "garder_eleve"
        assert journal.await_args.kwargs["new_values"]["funding_surplus_policy"] == "garder_eleve"


@pytest.mark.asyncio
async def test_la_politique_se_lit_refuser_sans_ligne_de_reglage() -> None:
    with base_funding() as (db, _session):
        lue = await funding_policy.get_settings(db)
    assert lue.funding_surplus_policy is FundingSurplusPolicy.REFUSER
