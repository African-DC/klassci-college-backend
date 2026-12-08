"""Rapport des dossiers clos qui gardent de l'argent encaissé : lecture seule, filtres exacts."""

from datetime import date
from decimal import Decimal

import pytest

from app.models.academic import AcademicYear, Class, Level
from app.models.enrollment import Enrollment, EnrollmentStatus
from app.models.user import Student
from app.services import enrollment_closure_report
from tests.services.funding_sqlite import ajouter_inscription, base_funding, jour, versement

QUAND = jour(date(2026, 10, 3))


def _eleve(session, id_: int, prenom: str, nom: str) -> None:
    session.add(
        Student(
            id=id_,
            first_name=prenom,
            last_name=nom,
            first_name_key=prenom.lower(),
            last_name_key=nom.lower(),
        )
    )
    session.flush()


def _dossier(session, id_: int, student_id: int, statut: EnrollmentStatus) -> None:
    session.add(
        Enrollment(
            id=id_,
            student_id=student_id,
            class_id=1,
            academic_year_id=2026,
            status=statut,
        )
    )
    session.flush()


def _decor(session) -> None:
    session.add(Level(id=1, name="6e"))
    session.add(
        AcademicYear(
            id=2026, name="2025-2026", start_date=date(2025, 9, 1), end_date=date(2026, 7, 1)
        )
    )
    session.flush()
    session.add(Class(id=1, name="6e A", level_id=1))
    session.flush()
    _eleve(session, 1, "Awa", "Diallo")
    _eleve(session, 2, "Koffi", "Yao")
    _eleve(session, 3, "Mariam", "Traoré")
    _eleve(session, 4, "Ibrahim", "Koné")
    _eleve(session, 5, "Ama", "Bamba")
    # Le harnais crée l'inscription 500 (élève 1, validée) : on la fixe ci-dessous.
    ajouter_inscription(session, categories={11: ("Scolarité", Decimal("100000"))})
    session.query(Enrollment).filter(Enrollment.id == 500).update(
        {"status": EnrollmentStatus.REJETE}
    )
    _dossier(session, 501, 2, EnrollmentStatus.ANNULE)
    _dossier(session, 502, 3, EnrollmentStatus.VALIDE)
    _dossier(session, 503, 4, EnrollmentStatus.REJETE)
    _dossier(session, 504, 5, EnrollmentStatus.ANNULE)
    versement(
        session, pid=1, montant="30000", statut="completed", par=7, quand=QUAND, enrollment_id=500
    )
    versement(
        session, pid=2, montant="10000", statut="cancelled", par=7, quand=QUAND, enrollment_id=500
    )
    versement(
        session, pid=3, montant="5000", statut="completed", par=7, quand=QUAND, enrollment_id=501
    )
    versement(
        session, pid=4, montant="7000", statut="completed", par=7, quand=QUAND, enrollment_id=502
    )
    versement(
        session, pid=5, montant="4000", statut="pending", par=7, quand=QUAND, enrollment_id=503
    )


@pytest.mark.asyncio
async def test_seuls_les_dossiers_clos_avec_encaissement_figurent() -> None:
    with base_funding() as (db, session):
        _decor(session)
        rapport = await enrollment_closure_report.closed_enrollments_with_payments(db)

    assert rapport.total == 2
    assert rapport.total_amount == Decimal("35000")
    assert [item.enrollment_id for item in rapport.items] == [500, 501]


@pytest.mark.asyncio
async def test_une_ligne_porte_l_eleve_la_classe_l_annee_et_le_montant_encaisse() -> None:
    with base_funding() as (db, session):
        _decor(session)
        rapport = await enrollment_closure_report.closed_enrollments_with_payments(db)

    premiere = rapport.items[0]
    assert premiere.student_name == "Awa Diallo"
    assert premiere.class_name == "6e A"
    assert premiere.academic_year_name == "2025-2026"
    assert premiere.status == "rejete"
    assert premiere.payments_count == 1
    assert premiere.amount == Decimal("30000")


@pytest.mark.asyncio
async def test_la_pagination_ne_change_pas_les_totaux() -> None:
    with base_funding() as (db, session):
        _decor(session)
        page = await enrollment_closure_report.closed_enrollments_with_payments(db, page=2, size=1)

    assert [item.enrollment_id for item in page.items] == [501]
    assert page.total == 2
    assert page.total_amount == Decimal("35000")
    assert (page.page, page.size) == (2, 1)


@pytest.mark.asyncio
async def test_sans_dossier_concerne_le_rapport_est_vide() -> None:
    with base_funding() as (db, session):
        session.add(Level(id=1, name="6e"))
        session.flush()
        rapport = await enrollment_closure_report.closed_enrollments_with_payments(db)

    assert rapport.items == []
    assert rapport.total == 0
    assert rapport.total_amount == Decimal("0")
