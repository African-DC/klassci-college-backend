"""Refuser ou annuler une inscription ne fait pas disparaître l'argent qui lui est rattaché.

Le vrai code de la garde et du PATCH tourne sur la base SQLite de test ; seuls
les effets de bord hors base (journal d'audit, lecture de réponse) sont doublés.
"""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessValidationError, NotFoundError
from app.models.enrollment import Enrollment, EnrollmentStatus
from app.schemas.enrollment import EnrollmentUpdate
from app.services import enrollment_closure, enrollment_service
from tests.services.funding_sqlite import (
    INSCRIPTION,
    base_funding,
    jour,
    versement,
)

QUAND = jour(datetime(2026, 10, 3).date())


def _inscription_ouverte(
    session: Session, statut: EnrollmentStatus = EnrollmentStatus.VALIDE
) -> None:
    """La ligne 500 est déjà créée par le harnais ; on ne fait que fixer son statut."""
    session.query(Enrollment).filter(Enrollment.id == INSCRIPTION).update({"status": statut})
    session.flush()


def _frais_et_versements(session: Session, *, encaisse: str | None, attente: str | None) -> None:
    from tests.services.funding_sqlite import ajouter_inscription

    ajouter_inscription(session, categories={11: ("Scolarité", Decimal("100000"))})
    if encaisse is not None:
        versement(session, pid=1, montant=encaisse, statut="completed", par=7, quand=QUAND)
    if attente is not None:
        versement(session, pid=2, montant=attente, statut="pending", par=7, quand=QUAND)


def test_le_message_nomme_les_montants_et_la_marche_a_suivre() -> None:
    message = enrollment_closure.refus_message(Decimal("30000"), Decimal("20000"))
    assert message is not None
    assert "30 000 FCFA" in message
    assert "20 000 FCFA" in message
    assert "Annulez" in message
    assert "réimputation" in message


def test_sans_argent_il_n_y_a_pas_de_message() -> None:
    assert enrollment_closure.refus_message(Decimal(0), Decimal(0)) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("cible", ["annule", "rejete"])
async def test_une_inscription_ouverte_avec_un_versement_encaisse_ne_se_clot_pas(
    cible: str,
) -> None:
    with base_funding() as (db, session):
        _frais_et_versements(session, encaisse="30000", attente=None)
        with pytest.raises(BusinessValidationError, match="30 000 FCFA"):
            await enrollment_closure.ensure_closable(db, INSCRIPTION, cible)


@pytest.mark.asyncio
async def test_un_versement_en_attente_bloque_aussi_la_clôture() -> None:
    with base_funding() as (db, session):
        _frais_et_versements(session, encaisse=None, attente="20000")
        with pytest.raises(BusinessValidationError, match="en attente de validation"):
            await enrollment_closure.ensure_closable(db, INSCRIPTION, "annule")


@pytest.mark.asyncio
async def test_un_versement_annule_ne_bloque_pas() -> None:
    with base_funding() as (db, session):
        _frais_et_versements(session, encaisse=None, attente=None)
        versement(session, pid=3, montant="30000", statut="cancelled", par=7, quand=QUAND)
        await enrollment_closure.ensure_closable(db, INSCRIPTION, "annule")


@pytest.mark.asyncio
async def test_l_argent_d_une_autre_inscription_ne_bloque_pas() -> None:
    with base_funding() as (db, session):
        _frais_et_versements(session, encaisse=None, attente=None)
        versement(
            session,
            pid=4,
            montant="30000",
            statut="completed",
            par=7,
            quand=QUAND,
            enrollment_id=999,
        )
        await enrollment_closure.ensure_closable(db, INSCRIPTION, "rejete")


@pytest.mark.asyncio
async def test_une_cible_qui_n_est_pas_une_cloture_ne_lit_rien() -> None:
    """Valider ou corriger une inscription n'est pas une clôture : la garde s'efface."""
    with base_funding() as (db, session):
        _frais_et_versements(session, encaisse="30000", attente=None)
        await enrollment_closure.ensure_closable(db, INSCRIPTION, "valide")
        await enrollment_closure.ensure_closable(db, INSCRIPTION, None)


@pytest.mark.asyncio
async def test_une_inscription_deja_close_n_est_pas_refusee_ici() -> None:
    with base_funding() as (db, session):
        _frais_et_versements(session, encaisse="30000", attente=None)
        _inscription_ouverte(session, EnrollmentStatus.ANNULE)
        await enrollment_closure.ensure_closable(db, INSCRIPTION, "rejete")


@pytest.mark.asyncio
async def test_inscription_inconnue_leve_404() -> None:
    with base_funding() as (db, _session):
        with pytest.raises(NotFoundError):
            await enrollment_closure.ensure_closable(db, 4242, "annule")


def _dossier(statut: EnrollmentStatus) -> SimpleNamespace:
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=INSCRIPTION,
        student_id=1,
        class_id=1,
        academic_year_id=2026,
        status=statut,
        notes=None,
        is_new_student=None,
        assignment_status=None,
        assignment_decision_number=None,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_le_patch_vers_annule_est_refuse_et_n_ecrit_rien(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Le chemin réel de l'édition : refus avant toute écriture de statut."""
    monkeypatch.setattr(
        enrollment_service.repo,
        "get_enrollment_by_id",
        AsyncMock(return_value=_dossier(EnrollmentStatus.VALIDE)),
    )
    ecrire = AsyncMock()
    journal = AsyncMock()
    monkeypatch.setattr(enrollment_service.repo, "update_enrollment", ecrire)
    monkeypatch.setattr(enrollment_service, "audit_log", journal)
    with base_funding() as (db, session):
        _frais_et_versements(session, encaisse="30000", attente=None)
        with pytest.raises(BusinessValidationError, match="30 000 FCFA"):
            await enrollment_service.update_enrollment(
                db, INSCRIPTION, EnrollmentUpdate(status="annule"), 7, peut_valider=False
            )
    ecrire.assert_not_awaited()
    journal.assert_not_awaited()
