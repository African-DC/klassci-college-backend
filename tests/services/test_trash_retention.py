"""Corbeille : motif facultatif, refus de suppression, délai automatique, avertissement.

Ces tests exécutent le vrai code sur une base SQLite réelle, construite à partir
des modèles eux-mêmes. Chaque sorte de trace reçoit une vraie ligne, pour que
la règle « aucune trace » soit vérifiée contre les tables telles qu'elles sont.
"""

from collections.abc import AsyncIterator
from datetime import datetime, time, timedelta
from decimal import Decimal
from itertools import count
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    Numeric,
    String,
    Time,
    insert,
    select,
    update,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool

from app.core.archive_filter import INCLUDE_ARCHIVED
from app.core.audit import AuditAction, AuditLog
from app.core.database import Base
from app.core.exceptions import BusinessValidationError
from app.models.academic import SchoolSettings
from app.models.attachment import StudentDocument
from app.models.attendance import AttendanceRecord
from app.models.document_issuance import DocumentIssuance
from app.models.enrollment import Document, Enrollment
from app.models.fee import EnrollmentFee, Payment
from app.models.grade import Bulletin, CouncilStudentDecision, Grade, SubjectAverage
from app.models.school_life import ParentSummons, RetakeAuthorization
from app.models.trash_purge import TrashPurgeWarning
from app.models.user import Parent, Student
from app.schemas.admin import ArchiveRequest
from app.schemas.archive import TrashRetentionUpdate
from app.services import (
    archive_service,
    deletion_notice_service,
    matricule_service,
    recycle_bin,
    trash_retention_service,
)
from app.services.duplicates.detection import find_duplicates
from app.services.tenants.permissions import ROLE_DEFINITIONS

pytestmark = pytest.mark.asyncio


@compiles(BigInteger, "sqlite")
def _bigint_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    """Sous SQLite seul, un BIGINT clé primaire doit être INTEGER pour s'auto-incrémenter.

    MySQL, en production comme en CI, n'a pas ce problème : ce rendu ne vaut que pour ces tests.
    """
    return "INTEGER"


NOW = datetime(2026, 12, 8, 10, 0, 0)
_compteur = count(1)


def _valeur(colonne: Any) -> Any:
    """Une valeur valide pour une colonne NOT NULL que le test ne fixe pas."""
    t = colonne.type
    n = next(_compteur)
    if isinstance(t, SAEnum):
        return t.enums[0]
    if isinstance(t, Boolean):
        return False
    if isinstance(t, DateTime):
        return NOW
    if isinstance(t, Date):
        return NOW.date()
    if isinstance(t, Time):
        return time(8, 0)
    if isinstance(t, Float):
        return 0.0
    if isinstance(t, Numeric):
        return Decimal("0")
    if isinstance(t, JSON):
        return {}
    if isinstance(t, Integer):
        return 1
    if isinstance(t, String):
        return f"{colonne.name[:20]}-{n}"
    return f"{colonne.name}-{n}"


async def _ligne(db: AsyncSession, model: type, **fixes: Any) -> int:
    """Insère une ligne : les colonnes obligatoires reçoivent une valeur neutre."""
    table = model.__table__
    valeurs: dict[str, Any] = {}
    for colonne in table.columns:
        if colonne.name in fixes:
            continue
        if colonne.primary_key and colonne.autoincrement is not False:
            # SQLite n'auto-incrémente pas les BIGINT : l'identifiant est donné ici.
            valeurs[colonne.name] = next(_compteur)
            continue
        if colonne.nullable or colonne.server_default is not None or colonne.default is not None:
            continue
        valeurs[colonne.name] = _valeur(colonne)
    valeurs.update(fixes)
    resultat = await db.execute(insert(table).values(**valeurs))
    await db.commit()
    return int(resultat.inserted_primary_key[0])


@pytest_asyncio.fixture
async def db() -> AsyncIterator[AsyncSession]:
    moteur = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    async with moteur.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(moteur, expire_on_commit=False) as session:
        await _ligne(
            session,
            SchoolSettings,
            school_name="Collège Test",
            email="direction@college.test",
            trash_retention_days=90,
            trash_retention_since=NOW - timedelta(days=400),
        )
        yield session
    await moteur.dispose()


async def _eleve(
    db: AsyncSession, *, archive_il_y_a: int | None, nom: str = "Traoré", **fixes: Any
) -> int:
    """Un élève, archivé `archive_il_y_a` jours avant NOW (ou actif si None)."""
    archive = NOW - timedelta(days=archive_il_y_a) if archive_il_y_a is not None else None
    donnees: dict[str, Any] = {
        "first_name": "Aminata",
        "last_name": nom,
        "enrollment_number": f"MAT-{next(_compteur)}",
        "archived_at": archive,
        "archived_by": 7 if archive else None,
        "archive_reason": "Doublon" if archive else None,
    }
    donnees.update(fixes)
    return await _ligne(db, Student, **donnees)


async def _fiche(db: AsyncSession, sid: int) -> Student | None:
    """La fiche, archivée ou non : `db.get` masquerait une fiche dans la corbeille."""
    stmt = select(Student).where(Student.id == sid).execution_options(**{INCLUDE_ARCHIVED: True})
    return (await db.execute(stmt)).scalar_one_or_none()


async def _existe(db: AsyncSession, sid: int) -> bool:
    return await _fiche(db, sid) is not None


async def _reglage(db: AsyncSession, *, days: int | None, since: datetime) -> None:
    school = (await db.execute(select(SchoolSettings))).scalar_one()
    school.trash_retention_days = days
    school.trash_retention_since = since
    await db.commit()


def _sans_envoi() -> AsyncMock:
    """Remplace l'envoi réel : le test observe ce qui serait parti."""
    return AsyncMock(return_value=True)


# ---------------------------------------------------------------------------
# Motif facultatif à la mise à la corbeille, obligatoire à la suppression
# ---------------------------------------------------------------------------


async def test_mise_a_la_corbeille_sans_motif_garde_une_mention_neutre(db: AsyncSession) -> None:
    sid = await _eleve(db, archive_il_y_a=None)
    with patch.object(archive_service, "notify", AsyncMock()) as notify:
        await archive_service.archive_record(db, _kind(), sid, reason=None, actor_id=7)
    fiche = await _fiche(db, sid)
    assert fiche is not None
    assert fiche.archived_at is not None
    assert fiche.archive_reason == archive_service.NEUTRAL_REASON
    notify.assert_awaited_once()


async def test_mise_a_la_corbeille_refuse_un_motif_trop_court(db: AsyncSession) -> None:
    sid = await _eleve(db, archive_il_y_a=None)
    with pytest.raises(HTTPException) as erreur:
        await archive_service.archive_record(db, _kind(), sid, reason="ok", actor_id=7)
    assert erreur.value.status_code == 422


async def test_suppression_definitive_sans_motif_est_refusee_en_francais(db: AsyncSession) -> None:
    sid = await _eleve(db, archive_il_y_a=60)
    with pytest.raises(HTTPException) as erreur:
        await archive_service.purge_record(db, _kind(), sid, reason=None, actor_id=1)
    assert erreur.value.status_code == 422
    assert "obligatoire" in erreur.value.detail
    assert await _existe(db, sid)


def test_le_corps_de_l_archivage_est_facultatif() -> None:
    assert ArchiveRequest().reason is None
    assert ArchiveRequest(reason="Doublon de la fiche 42").reason == "Doublon de la fiche 42"


def _kind() -> Any:
    from app.services import admin_service

    return admin_service.STUDENT_KIND


# ---------------------------------------------------------------------------
# Matricule d'un élève dans la corbeille
# ---------------------------------------------------------------------------


async def test_matricule_d_un_eleve_en_corbeille_renvoie_vers_la_corbeille(
    db: AsyncSession,
) -> None:
    await _eleve(db, archive_il_y_a=10, enrollment_number="2026-0042")
    with pytest.raises(HTTPException) as erreur:
        await matricule_service.ensure_matricule_free(db, "2026-0042")
    assert erreur.value.status_code == 409
    assert "corbeille" in erreur.value.detail


async def test_matricule_d_un_eleve_actif_est_signale_sans_erreur_brute(db: AsyncSession) -> None:
    await _eleve(db, archive_il_y_a=None, enrollment_number="2026-0043")
    with pytest.raises(HTTPException) as erreur:
        await matricule_service.ensure_matricule_free(db, "2026-0043")
    assert "déjà attribué" in erreur.value.detail


async def test_matricule_libre_ou_porte_par_la_fiche_elle_meme(db: AsyncSession) -> None:
    sid = await _eleve(db, archive_il_y_a=10, enrollment_number="2026-0044")
    await matricule_service.ensure_matricule_free(db, "2026-9999")
    await matricule_service.ensure_matricule_free(db, "2026-0044", exclude_student_id=sid)
    await matricule_service.ensure_matricule_free(db, "   ")


async def test_la_recherche_de_doublon_ne_remonte_pas_la_fiche_en_corbeille(
    db: AsyncSession,
) -> None:
    """Contrat existant : une fiche archivée ne se signale pas à la détection.

    Le conflit de matricule n'est donc pas montré pendant la saisie, il est
    refusé à l'enregistrement avec un renvoi vers la corbeille.
    """
    await _eleve(db, archive_il_y_a=10, nom="Koné", enrollment_number="2026-0045")
    resultat = await find_duplicates(
        db, last_name=None, first_name=None, enrollment_number="2026-0045"
    )
    assert resultat.matches == []
    with pytest.raises(HTTPException) as erreur:
        await matricule_service.ensure_matricule_free(db, "2026-0045")
    assert "corbeille" in erreur.value.detail


# ---------------------------------------------------------------------------
# Refus de suppression en présence d'actes de vie scolaire
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model, champs",
    [
        (ParentSummons, {"trimester": 1, "reason": "Absences répétées"}),
        (
            RetakeAuthorization,
            {"trimester": 2, "period_start": NOW.date(), "period_end": NOW.date()},
        ),
    ],
)
async def test_suppression_refusee_si_un_acte_de_vie_scolaire_existe(
    db: AsyncSession, model: type, champs: dict[str, Any]
) -> None:
    sid = await _eleve(db, archive_il_y_a=90)
    await _ligne(db, model, student_id=sid, **champs)
    with patch.object(archive_service, "notify", AsyncMock()):
        with pytest.raises(BusinessValidationError) as erreur:
            await archive_service.purge_record(
                db, _kind(), sid, reason="Exclusion définitive prononcée", actor_id=1
            )
    assert "actes de vie scolaire" in erreur.value.detail
    assert await _existe(db, sid)
    lignes = (await db.execute(select(model).where(model.student_id == sid))).all()
    assert len(lignes) == 1


# ---------------------------------------------------------------------------
# Sorte de trace : chacune retient l'élève
# ---------------------------------------------------------------------------


async def _trace(db: AsyncSession, sid: int, kind: str) -> None:
    """Une vraie ligne de la sorte demandée, rattachée à l'élève `sid`."""
    if kind == "versements (inscription purgée)":
        # L'inscription n'existe plus : seul le matricule relie encore l'argent à l'élève.
        await db.execute(
            update(Student)
            .where(Student.id == sid)
            .values(enrollment_number="MAT-ORPHELIN")
            .execution_options(synchronize_session=False)
        )
        await _ligne(db, Payment, enrollment_id=None, student_matricule_snapshot="MAT-ORPHELIN")
        return
    if kind in ("versements", "frais d'élève", "documents déposés (inscription)"):
        eid = await _ligne(db, Enrollment, student_id=sid, class_id=1, academic_year_id=1)
        if kind == "versements":
            await _ligne(db, Payment, enrollment_id=eid)
        elif kind == "frais d'élève":
            await _ligne(db, EnrollmentFee, enrollment_id=eid)
        else:
            await _ligne(db, Document, enrollment_id=eid)
        return
    modeles = {
        "inscription": (Enrollment, {"class_id": 1, "academic_year_id": 1}),
        "notes": (Grade, {}),
        "moyennes": (SubjectAverage, {}),
        "bulletins": (Bulletin, {}),
        "décisions de conseil": (CouncilStudentDecision, {}),
        "présences": (AttendanceRecord, {}),
        "convocations": (ParentSummons, {"trimester": 1, "reason": "Convocation"}),
        "autorisations de rattrapage": (
            RetakeAuthorization,
            {"trimester": 1, "period_start": NOW.date(), "period_end": NOW.date()},
        ),
        "documents émis": (DocumentIssuance, {}),
        "documents déposés": (StudentDocument, {}),
    }
    modele, champs = modeles[kind]
    await _ligne(db, modele, student_id=sid, **champs)


TRACES = [
    "versements",
    "versements (inscription purgée)",
    "frais d'élève",
    "documents déposés (inscription)",
    "inscription",
    "notes",
    "moyennes",
    "bulletins",
    "décisions de conseil",
    "présences",
    "convocations",
    "autorisations de rattrapage",
    "documents émis",
    "documents déposés",
]


@pytest.mark.parametrize("kind", TRACES)
async def test_chaque_sorte_de_trace_retient_l_eleve(db: AsyncSession, kind: str) -> None:
    """Une fiche archivée depuis longtemps, délai échu, ne part jamais si une trace la retient."""
    await _reglage(db, days=90, since=NOW - timedelta(days=400))
    sid = await _eleve(db, archive_il_y_a=300)
    await _trace(db, sid, kind)

    labels = await trash_retention_service.trace_labels(db, [sid])
    assert labels[sid], f"la trace « {kind} » n'est pas reconnue"

    with patch.object(deletion_notice_service, "send_purge_warning", _sans_envoi()) as envoi:
        rapport = await trash_retention_service.sweep_tenant(db, now=NOW)
    envoi.assert_not_awaited()
    assert rapport.warned == 0 and rapport.purged == 0
    assert await _existe(db, sid)


async def test_un_eleve_sans_aucune_trace_est_eligible(db: AsyncSession) -> None:
    await _reglage(db, days=90, since=NOW - timedelta(days=400))
    sid = await _eleve(db, archive_il_y_a=300)
    assert await trash_retention_service.trace_labels(db, [sid]) == {sid: ()}
    with patch.object(deletion_notice_service, "send_purge_warning", _sans_envoi()) as envoi:
        rapport = await trash_retention_service.sweep_tenant(db, now=NOW)
    envoi.assert_awaited_once()
    assert rapport.warned == 1


# ---------------------------------------------------------------------------
# Point de départ du délai, « jamais »
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "archive_il_y_a, depuis_il_y_a, attendu_avertie",
    [
        (100, 100, True),  # archivé et réglé il y a 100 j : délai de 90 j échu
        (100, 5, False),  # réglage récent : le délai court depuis 5 jours
        (5, 400, False),  # archivé récemment : le délai court depuis l'archivage
    ],
)
async def test_le_delai_court_depuis_le_plus_tard_des_deux_points(
    db: AsyncSession, archive_il_y_a: int, depuis_il_y_a: int, attendu_avertie: bool
) -> None:
    await _reglage(db, days=90, since=NOW - timedelta(days=depuis_il_y_a))
    await _eleve(db, archive_il_y_a=archive_il_y_a)
    with patch.object(deletion_notice_service, "send_purge_warning", _sans_envoi()) as envoi:
        rapport = await trash_retention_service.sweep_tenant(db, now=NOW)
    assert (rapport.warned == 1) is attendu_avertie
    assert envoi.await_count == (1 if attendu_avertie else 0)


async def test_jamais_ne_supprime_ni_n_avertit_rien(db: AsyncSession) -> None:
    await _reglage(db, days=None, since=NOW - timedelta(days=400))
    sid = await _eleve(db, archive_il_y_a=900)
    with patch.object(deletion_notice_service, "send_purge_warning", _sans_envoi()) as envoi:
        rapport = await trash_retention_service.sweep_tenant(db, now=NOW)
    envoi.assert_not_awaited()
    assert rapport.disabled is True
    assert await _existe(db, sid)
    assert trash_retention_service.annotate(archived_at=NOW, since=None, days=None, labels=()) == (
        None,
        None,
    )


async def test_changer_le_delai_remet_le_point_de_depart(db: AsyncSession) -> None:
    avant = NOW - timedelta(days=400)
    await _reglage(db, days=90, since=avant)
    ecole = await trash_retention_service.update_retention(db, 30, actor_id=1)
    assert ecole.trash_retention_days == 30
    assert ecole.trash_retention_since is not None and ecole.trash_retention_since > avant

    premier = ecole.trash_retention_since
    await trash_retention_service.update_retention(db, 30, actor_id=1)
    assert ecole.trash_retention_since == premier, "un réglage identique ne redémarre pas le délai"

    await trash_retention_service.update_retention(db, None, actor_id=1)
    assert ecole.trash_retention_days is None


def test_le_delai_n_accepte_que_les_valeurs_proposees() -> None:
    assert TrashRetentionUpdate(trash_retention_days=None).trash_retention_days is None
    assert TrashRetentionUpdate(trash_retention_days=365).trash_retention_days == 365
    with pytest.raises(ValidationError):
        TrashRetentionUpdate(trash_retention_days=45)
    with pytest.raises(ValidationError):
        TrashRetentionUpdate.model_validate({})


# ---------------------------------------------------------------------------
# Avertissement avant suppression
# ---------------------------------------------------------------------------


async def test_avertissement_enregistre_puis_suppression_au_plus_tot_sept_jours_apres(
    db: AsyncSession,
) -> None:
    await _reglage(db, days=90, since=NOW - timedelta(days=400))
    sid = await _eleve(db, archive_il_y_a=300)

    with patch.object(deletion_notice_service, "send_purge_warning", _sans_envoi()) as envoi:
        premier = await trash_retention_service.sweep_tenant(db, now=NOW)
    assert premier.warned == 1 and premier.purged == 0
    envoi.assert_awaited_once()
    trace = (await db.execute(select(TrashPurgeWarning))).scalar_one()
    assert trace.student_id == sid and trace.warned_at == NOW

    # Le délai est échu mais l'avertissement n'a que trois jours : on attend.
    with patch.object(deletion_notice_service, "send_purge_warning", _sans_envoi()) as envoi:
        attente = await trash_retention_service.sweep_tenant(db, now=NOW + timedelta(days=3))
    envoi.assert_not_awaited()
    assert attente.purged == 0
    assert await _existe(db, sid)

    with patch.object(archive_service, "notify", AsyncMock()):
        apres = await trash_retention_service.sweep_tenant(db, now=NOW + timedelta(days=8))
    assert apres.purged == 1
    assert not await _existe(db, sid)


async def test_un_avertissement_non_remis_n_ouvre_aucune_suppression(db: AsyncSession) -> None:
    await _reglage(db, days=90, since=NOW - timedelta(days=400))
    sid = await _eleve(db, archive_il_y_a=300)
    with patch.object(deletion_notice_service, "send_purge_warning", AsyncMock(return_value=False)):
        rapport = await trash_retention_service.sweep_tenant(db, now=NOW + timedelta(days=30))
    assert rapport.warned == 0 and rapport.purged == 0
    assert (await db.execute(select(TrashPurgeWarning))).all() == []
    assert await _existe(db, sid)


async def test_le_courriel_d_avertissement_nomme_chaque_eleve_et_sa_date() -> None:
    school = SchoolSettings(school_name="Collège Test")
    subject, texte, html = deletion_notice_service.compose_purge_warning(
        [
            deletion_notice_service.PendingPurge("L'élève Traoré Aminata", NOW + timedelta(days=7)),
            deletion_notice_service.PendingPurge("L'élève Koné Ibrahim", NOW + timedelta(days=9)),
        ],
        school=school,
        days=90,
        warning_days=7,
    )
    assert "2 élèves" in subject
    assert "Traoré Aminata" in texte and "15/12/2026" in texte
    assert "Koné Ibrahim" in html
    assert "restaurez-la" in texte


# ---------------------------------------------------------------------------
# Plafond par passage et isolement des échecs
# ---------------------------------------------------------------------------


async def test_plafond_par_passage_et_un_echec_n_arrete_pas_les_autres(db: AsyncSession) -> None:
    await _reglage(db, days=90, since=NOW - timedelta(days=400))
    ids = []
    for _ in range(3):
        sid = await _eleve(db, archive_il_y_a=300)
        await _ligne(
            db,
            TrashPurgeWarning,
            student_id=sid,
            archived_at=NOW - timedelta(days=300),
            warned_at=NOW - timedelta(days=10),
        )
        ids.append(sid)
    echoue = ids[0]
    original = archive_service.purge_record

    async def _capricieux(db_: AsyncSession, kind: Any, record_id: int, **kw: Any) -> None:
        if record_id == echoue:
            raise RuntimeError("panne simulée")
        await original(db_, kind, record_id, **kw)

    with (
        patch.object(archive_service, "purge_record", _capricieux),
        patch.object(archive_service, "notify", AsyncMock()),
    ):
        rapport = await trash_retention_service.sweep_tenant(db, now=NOW, max_purges=2)
    assert rapport.failed == 1
    assert rapport.purged == 1
    assert rapport.deferred == 1
    assert await _existe(db, echoue)
    survivants = [sid for sid in ids[1:] if not await _existe(db, sid)]
    assert len(survivants) == 1


async def test_la_suppression_automatique_est_journalisee_sans_auteur(db: AsyncSession) -> None:
    await _reglage(db, days=90, since=NOW - timedelta(days=400))
    sid = await _eleve(db, archive_il_y_a=300)
    await _ligne(
        db,
        TrashPurgeWarning,
        student_id=sid,
        archived_at=NOW - timedelta(days=300),
        warned_at=NOW - timedelta(days=10),
    )
    with patch.object(archive_service, "notify", AsyncMock()):
        await trash_retention_service.sweep_tenant(db, now=NOW)
    ligne = (
        await db.execute(
            select(AuditLog).where(
                AuditLog.entity_type == "student", AuditLog.action == AuditAction.DELETE
            )
        )
    ).scalar_one()
    assert ligne.user_id is None
    assert "automatique" in (ligne.notes or "")


# ---------------------------------------------------------------------------
# Liste de la corbeille
# ---------------------------------------------------------------------------


async def test_la_corbeille_annote_le_delai_et_la_trace_qui_retient(db: AsyncSession) -> None:
    await _reglage(db, days=90, since=NOW - timedelta(days=400))
    libre = await _eleve(db, archive_il_y_a=10, nom="Libre")
    retenu = await _eleve(db, archive_il_y_a=10, nom="Retenu")
    await _trace(db, retenu, "notes")

    page = await recycle_bin.list_bin(db, entity_type="student")
    par_id = {item.entity_id: item for item in page.items}
    assert par_id[libre].auto_delete_at == NOW - timedelta(days=10) + timedelta(days=90)
    assert par_id[libre].kept_reason is None
    assert par_id[retenu].auto_delete_at is None
    assert par_id[retenu].kept_reason is not None and "notes" in par_id[retenu].kept_reason


async def test_la_corbeille_ne_donne_jamais_de_date_aux_autres_fiches(db: AsyncSession) -> None:
    await _reglage(db, days=90, since=NOW - timedelta(days=400))
    await _ligne(
        db,
        Parent,
        first_name="Awa",
        last_name="Diallo",
        archived_at=NOW - timedelta(days=10),
        archived_by=7,
    )
    page = await recycle_bin.list_bin(db, entity_type="parent")
    assert page.items and page.items[0].auto_delete_at is None and page.items[0].kept_reason is None


# ---------------------------------------------------------------------------
# Rôle comptable : versement de financeur, sans validation
# ---------------------------------------------------------------------------


def test_le_comptable_saisit_un_versement_de_financeur_sans_le_valider() -> None:
    droits = set(ROLE_DEFINITIONS["accountant"]["permissions"])
    assert "payments:method:institutional_funding" in droits
    assert "payments:create" in droits
    assert "funding:validate:self" not in droits
    assert "funding:validate" not in droits


def test_la_direction_garde_ses_droits_de_validation_de_financeur() -> None:
    for role in ("admin", "director"):
        droits = set(ROLE_DEFINITIONS[role]["permissions"])
        assert "funding:validate" in droits
        assert "funding:validate:self" not in droits
