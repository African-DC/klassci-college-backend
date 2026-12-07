"""Une prise en charge validée ne se défait pas par celui qui l'a saisie.

Le trou : une fois validée, une prise en charge restait annulable et réimputable
par l'encaisseur qui l'avait saisie, le jour même, sans que le contrôleur le sache.
La règle partagée (`_correction.ensure_may_correct`) exige désormais le même
contrôle que la validation, y compris pour le détenteur du droit « tout corriger »
lorsqu'il est lui-même le créateur.

Les tests exécutent les vrais services sur une base SQLite aux tables du modèle.
Seuls l'audit, les notifications et le rendu de la réponse sont patchés.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.dependencies import TokenData
from app.core.exceptions import PermissionDeniedError
from app.models.academic import SchoolSettings
from app.models.fee import Payment, PaymentAllocation
from app.services.payments import lifecycle, reallocation
from tests.services.funding_sqlite import (
    AsyncBridge,
    ajouter_droits,
    ajouter_inscription,
    ajouter_reglages,
    base_funding,
    jour,
    versement,
)

CAISSIERE = 10
AUTRE_CAISSE = 11
CONTROLEUR = 20
DIRIGEANT = 30

FRAIS_RAM = 300
FRAIS_SCOLARITE = 301
VERSEMENT = 900
MOTIF = "Versement saisi deux fois sur le même dossier."

DROITS = {
    CAISSIERE: {"payments:create"},
    AUTRE_CAISSE: {"payments:create"},
    CONTROLEUR: {"payments:create", "funding:validate"},
    DIRIGEANT: {
        "payments:create",
        "payments:cancel:any",
        "funding:validate",
        "funding:validate:self",
    },
}


def acteur(user_id: int) -> TokenData:
    return TokenData(user_id=user_id, tenant_id="test", email=f"u{user_id}@example.invalid")


@pytest.fixture
def base() -> Iterator[tuple[AsyncBridge, Session]]:
    with base_funding() as (db, session):
        ajouter_reglages(session, validation=True, auto_validation=False)
        ajouter_droits(session, DROITS)
        ajouter_inscription(
            session,
            categories={
                FRAIS_RAM: ("Paquet de RAM", Decimal("3000")),
                FRAIS_SCOLARITE: ("Scolarité", Decimal("120000")),
            },
        )
        yield db, session


@pytest.fixture
def audit() -> Iterator[AsyncMock]:
    """Le journal d'audit est une écriture hors de ce test : on en garde l'appel."""
    mock = AsyncMock()
    with (
        patch("app.services.payments.lifecycle.audit_log", new=mock),
        patch("app.services.payments.reallocation.audit_log", new=mock),
        patch("app.services.payments.lifecycle.payment_to_response", new=lambda p: p),
        patch("app.services.payments.reallocation.payment_to_response", new=lambda p: p),
        patch("app.services.payments.lifecycle.dispatch_payment_notification", new=AsyncMock()),
    ):
        yield mock


def _relecture(session: Session):
    """`get_payment_with_allocations` relit le versement après commit : on le relit en base."""

    async def relire(_db: Any, payment_id: int) -> Payment:
        return session.get(Payment, payment_id)

    return patch(
        "app.services.payments.lifecycle.repo.get_payment_with_allocations",
        new=AsyncMock(side_effect=relire),
    )


def _validee_par(session: Session, *, saisie_par: int, validee_par: int) -> Payment:
    """Une prise en charge COMPLETED, validée par `validee_par`, imputée sur le RAM."""
    return versement(
        session,
        pid=VERSEMENT,
        montant="3000",
        statut="completed",
        methode="institutional_funding",
        par=saisie_par,
        quand=jour(date.today()),
        imputations={FRAIS_RAM: "3000"},
        funding_validated_by=validee_par,
        funding_validated_at=datetime.now(UTC).replace(tzinfo=None),
        funding_validation_reason="Accord du financeur reçu par courriel.",
    )


def _en_attente(session: Session, *, saisie_par: int) -> Payment:
    """Une prise en charge PENDING : l'imputation existe, rien n'est encore encaissé."""
    return versement(
        session,
        pid=VERSEMENT,
        montant="3000",
        statut="pending",
        methode="institutional_funding",
        par=saisie_par,
        quand=jour(date.today()),
        imputations={FRAIS_RAM: "3000"},
    )


async def _annuler(db: AsyncBridge, *, par: TokenData, tout: bool = False, **kwargs: Any):
    return await lifecycle.cancel_payment(
        db,  # type: ignore[arg-type]
        VERSEMENT,
        reason=MOTIF,
        cancelled_by=par.user_id,
        may_cancel_any=tout,
        actor=par,
        **kwargs,
    )


async def _reimputer(db: AsyncBridge, *, par: TokenData, tout: bool = False):
    return await reallocation.reallocate_payment(
        db,  # type: ignore[arg-type]
        VERSEMENT,
        from_fee_id=FRAIS_RAM,
        to_fee_id=FRAIS_SCOLARITE,
        amount=Decimal("1000"),
        reason=MOTIF,
        reallocated_by=par.user_id,
        may_reallocate_any=tout,
        actor=par,
    )


def _imputations(session: Session) -> dict[int, Decimal]:
    lignes = session.query(PaymentAllocation).filter_by(payment_id=VERSEMENT).all()
    return {int(ligne.enrollment_fee_id): Decimal(str(ligne.amount)) for ligne in lignes}


# --- La règle : une prise en charge validée se corrige par le contrôleur ---------


async def test_la_caissiere_qui_l_a_saisie_ne_peut_pas_l_annuler(
    base: tuple[AsyncBridge, Session], audit: AsyncMock
) -> None:
    db, session = base
    _validee_par(session, saisie_par=CAISSIERE, validee_par=CONTROLEUR)

    with _relecture(session), pytest.raises(PermissionDeniedError) as exc:
        await _annuler(db, par=acteur(CAISSIERE))

    assert exc.value.status_code == 403
    assert session.get(Payment, VERSEMENT).status == "completed"
    audit.assert_not_awaited()


async def test_la_caissiere_qui_l_a_saisie_ne_peut_pas_la_reimputer(
    base: tuple[AsyncBridge, Session], audit: AsyncMock
) -> None:
    db, session = base
    _validee_par(session, saisie_par=CAISSIERE, validee_par=CONTROLEUR)
    avant = _imputations(session)

    with _relecture(session), pytest.raises(PermissionDeniedError):
        await _reimputer(db, par=acteur(CAISSIERE))

    assert _imputations(session) == avant


async def test_le_controleur_peut_annuler_une_prise_en_charge_validee(
    base: tuple[AsyncBridge, Session], audit: AsyncMock
) -> None:
    db, session = base
    _validee_par(session, saisie_par=CAISSIERE, validee_par=CONTROLEUR)

    with _relecture(session):
        await _annuler(db, par=acteur(CONTROLEUR))

    assert session.get(Payment, VERSEMENT).status == "cancelled"
    new_values = audit.call_args.kwargs["new_values"]
    assert new_values["funding_decision"] == "cancelled"


async def test_le_controleur_peut_reimputer_une_prise_en_charge_validee(
    base: tuple[AsyncBridge, Session], audit: AsyncMock
) -> None:
    db, session = base
    _validee_par(session, saisie_par=CAISSIERE, validee_par=CONTROLEUR)

    with _relecture(session):
        await _reimputer(db, par=acteur(CONTROLEUR))

    assert _imputations(session) == {FRAIS_RAM: Decimal("2000"), FRAIS_SCOLARITE: Decimal("1000")}


async def test_le_createur_avec_le_droit_d_annuler_tout_reste_refuse(
    base: tuple[AsyncBridge, Session], audit: AsyncMock
) -> None:
    """Le dirigeant a « annuler tout » et a saisi lui-même : la validation d'un autre
    ne lui donne pas le droit de défaire sa propre prise en charge."""
    db, session = base
    _validee_par(session, saisie_par=DIRIGEANT, validee_par=CONTROLEUR)

    with _relecture(session), pytest.raises(PermissionDeniedError):
        await _annuler(db, par=acteur(DIRIGEANT), tout=True)

    assert session.get(Payment, VERSEMENT).status == "completed"


async def test_la_derogation_d_auto_validation_couvre_le_createur_avec_le_droit(
    base: tuple[AsyncBridge, Session], audit: AsyncMock
) -> None:
    db, session = base
    session.get(SchoolSettings, 1).funding_allow_self_validation = True
    session.flush()
    _validee_par(session, saisie_par=DIRIGEANT, validee_par=DIRIGEANT)

    with _relecture(session):
        await _annuler(db, par=acteur(DIRIGEANT), tout=True)

    assert session.get(Payment, VERSEMENT).status == "cancelled"


async def test_sans_validation_la_regle_caissiere_reste_inchangee(
    base: tuple[AsyncBridge, Session], audit: AsyncMock
) -> None:
    """Politique désactivée : encaissé tout de suite, jamais validé. Comme avant,
    la caissière qui l'a saisi peut le corriger le jour même."""
    db, session = base
    versement(
        session,
        pid=VERSEMENT,
        montant="3000",
        statut="completed",
        methode="institutional_funding",
        par=CAISSIERE,
        quand=jour(date.today()),
        imputations={FRAIS_RAM: "3000"},
    )

    with _relecture(session):
        await _annuler(db, par=acteur(CAISSIERE))

    assert session.get(Payment, VERSEMENT).status == "cancelled"


async def test_un_versement_ordinaire_reste_a_la_caisse_qui_l_a_saisi(
    base: tuple[AsyncBridge, Session], audit: AsyncMock
) -> None:
    db, session = base
    versement(
        session,
        pid=VERSEMENT,
        montant="3000",
        statut="completed",
        methode="cash",
        par=CAISSIERE,
        quand=jour(date.today()),
        imputations={FRAIS_RAM: "3000"},
    )

    with _relecture(session):
        with pytest.raises(HTTPException) as exc:
            await _annuler(db, par=acteur(AUTRE_CAISSE))
        assert exc.value.status_code == 403
        assert "autre caisse" in exc.value.detail

        await _annuler(db, par=acteur(CAISSIERE))

    assert session.get(Payment, VERSEMENT).status == "cancelled"


# --- Audit : un refus du contrôleur est un rejet, et l'auto-validation est signalée ---


async def test_le_refus_du_controleur_est_journalise_comme_un_rejet(
    base: tuple[AsyncBridge, Session], audit: AsyncMock
) -> None:
    db, session = base
    _en_attente(session, saisie_par=CAISSIERE)

    with _relecture(session):
        await lifecycle.cancel_payment(
            db,  # type: ignore[arg-type]
            VERSEMENT,
            reason=MOTIF,
            cancelled_by=CONTROLEUR,
            may_cancel_any=False,
            funding_actor=acteur(CONTROLEUR),
        )

    assert session.get(Payment, VERSEMENT).status == "cancelled"
    assert audit.call_args.kwargs["new_values"]["funding_decision"] == "rejected"


async def test_la_validation_par_le_createur_sous_derogation_est_signalee(
    base: tuple[AsyncBridge, Session], audit: AsyncMock
) -> None:
    db, session = base
    session.get(SchoolSettings, 1).funding_allow_self_validation = True
    session.flush()
    _en_attente(session, saisie_par=DIRIGEANT)

    with patch(
        "app.services.payments.lifecycle.repo.get_payment_with_allocations",
        new=AsyncMock(side_effect=lambda _db, pid: session.get(Payment, pid)),
    ):
        await lifecycle.validate_payment(
            db,  # type: ignore[arg-type]
            VERSEMENT,
            validated_by=DIRIGEANT,
            funding_actor=acteur(DIRIGEANT),
            reason="Accord du financeur reçu par courriel.",
        )

    new_values = audit.call_args.kwargs["new_values"]
    assert new_values["funding_decision"] == "validated"
    assert new_values["funding_self_validation"] is True


async def test_la_validation_par_un_autre_controleur_n_est_pas_signalee(
    base: tuple[AsyncBridge, Session], audit: AsyncMock
) -> None:
    db, session = base
    _en_attente(session, saisie_par=CAISSIERE)

    with patch(
        "app.services.payments.lifecycle.repo.get_payment_with_allocations",
        new=AsyncMock(side_effect=lambda _db, pid: session.get(Payment, pid)),
    ):
        await lifecycle.validate_payment(
            db,  # type: ignore[arg-type]
            VERSEMENT,
            validated_by=CONTROLEUR,
            funding_actor=acteur(CONTROLEUR),
            reason="Accord du financeur reçu par courriel.",
        )

    assert audit.call_args.kwargs["new_values"]["funding_self_validation"] is False
