"""Corbeille : suppression définitive automatique des élèves sans aucune trace.

Une seule règle, écrite une fois ici, et lue par l'écran de la corbeille comme
par le balayage quotidien :

- seul un **élève** dans la corbeille peut être supprimé automatiquement ;
- il ne doit porter **aucune trace** : ni versement, ni inscription, ni frais,
  ni note, ni moyenne, ni bulletin, ni décision de conseil, ni présence, ni
  convocation, ni autorisation de rattrapage, ni document émis ou déposé ;
- le délai court à partir du plus tard entre son archivage et le dernier
  changement du réglage (`trash_retention_since`), jamais avant ;
- la direction doit avoir reçu un avertissement par courriel, enregistré, au
  moins sept jours avant la suppression.

Tout ce qui ne répond pas à ces conditions reste dans la corbeille, pour un
humain. La règle est un **critère d'autorisation** (une fiche part seulement si
rien ne la retient), jamais une liste d'exclusions à compléter.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.archive_filter import INCLUDE_ARCHIVED
from app.core.audit import AuditAction, audit_log
from app.core.datetimes import utcnow_naive
from app.models.academic import SchoolSettings
from app.models.attachment import StudentDocument
from app.models.attendance import AttendanceRecord
from app.models.document_issuance import DocumentIssuance
from app.models.enrollment import Document, Enrollment
from app.models.fee import EnrollmentFee, Payment
from app.models.grade import Bulletin, CouncilStudentDecision, Grade, SubjectAverage
from app.models.school_life import ParentSummons, RetakeAuthorization
from app.models.trash_purge import TrashPurgeWarning
from app.models.user import Student
from app.services import deletion_notice_service
from app.services.deletion_notice_service import PendingPurge

logger = logging.getLogger(__name__)

#: Avertissement envoyé au moins ce nombre de jours avant la suppression.
WARNING_DAYS = 7

#: Plafond de suppressions par établissement et par passage. Un balayage qui
#: rattrape un retard énorme ne doit pas effacer une école en une seule nuit.
MAX_PURGES_PER_RUN = 25


def auto_reason(days: int) -> str:
    """Le motif écrit au journal pour une suppression faite par le système."""
    return f"Suppression automatique : élève sans trace, au-delà de {days} jours dans la corbeille."


def _traces() -> list[tuple[str, ColumnElement[bool]]]:
    """Chaque sorte de trace, avec son libellé français et sa sous-requête.

    Une ligne par sorte : c'est la seule liste à tenir à jour quand un nouveau
    registre rattache des données à un élève. Les inscriptions ouvrent aussi
    les frais, les échéances, les options, les pièces et les transferts, qui
    ne peuvent exister sans elles.
    """
    return [
        (
            "versements",
            or_(
                exists().where(
                    Payment.enrollment_id == Enrollment.id, Enrollment.student_id == Student.id
                ),
                # L'inscription purgée, le versement ne garde que le matricule.
                exists().where(Payment.student_matricule_snapshot == Student.enrollment_number),
            ),
        ),
        (
            "frais d'élève",
            exists().where(
                EnrollmentFee.enrollment_id == Enrollment.id, Enrollment.student_id == Student.id
            ),
        ),
        ("inscription", exists().where(Enrollment.student_id == Student.id)),
        ("notes", exists().where(Grade.student_id == Student.id)),
        ("moyennes", exists().where(SubjectAverage.student_id == Student.id)),
        ("bulletins", exists().where(Bulletin.student_id == Student.id)),
        ("décisions de conseil", exists().where(CouncilStudentDecision.student_id == Student.id)),
        ("présences", exists().where(AttendanceRecord.student_id == Student.id)),
        ("convocations", exists().where(ParentSummons.student_id == Student.id)),
        (
            "autorisations de rattrapage",
            exists().where(RetakeAuthorization.student_id == Student.id),
        ),
        ("documents émis", exists().where(DocumentIssuance.student_id == Student.id)),
        (
            "documents déposés",
            or_(
                exists().where(StudentDocument.student_id == Student.id),
                exists().where(
                    Document.enrollment_id == Enrollment.id, Enrollment.student_id == Student.id
                ),
            ),
        ),
    ]


def _trace_free() -> ColumnElement[bool]:
    """Vrai seulement quand AUCUNE trace ne retient l'élève."""
    return and_(*[~clause for _, clause in _traces()])


def due_at(archived_at: datetime, since: datetime, days: int) -> datetime:
    """Le moment où le délai expire : `days` après le plus tard des deux points."""
    return max(archived_at, since) + timedelta(days=days)


def annotate(
    *,
    archived_at: datetime,
    since: datetime | None,
    days: int | None,
    labels: tuple[str, ...],
) -> tuple[datetime | None, str | None]:
    """(date de suppression automatique, motif de conservation) pour l'écran.

    Une trace prime sur le délai : la fiche reste, et l'écran le dit. Sans
    trace, la date n'existe que si le délai est activé.
    """
    if labels:
        return None, f"Conservé pour décision humaine : {', '.join(labels)}."
    if days is None or since is None:
        return None, None
    return due_at(archived_at, since, days), None


async def trace_labels(db: AsyncSession, student_ids: list[int]) -> dict[int, tuple[str, ...]]:
    """Les traces de chaque élève, en une seule requête pour toute la liste."""
    ids = sorted({int(i) for i in student_ids})
    if not ids:
        return {}
    traces = _traces()
    stmt = (
        select(Student.id, *[clause.label(f"t{n}") for n, (_, clause) in enumerate(traces)])
        .where(Student.id.in_(ids))
        .execution_options(**{INCLUDE_ARCHIVED: True})
    )
    result: dict[int, tuple[str, ...]] = {}
    for row in (await db.execute(stmt)).all():
        flags = row[1:]
        result[int(row[0])] = tuple(
            label for (label, _), flag in zip(traces, flags, strict=True) if flag
        )
    return result


async def current_policy(
    db: AsyncSession, *, lock: bool = False
) -> tuple[int | None, datetime | None]:
    """Le délai de l'école et son point de départ. `(None, None)` = jamais."""
    stmt = select(SchoolSettings).order_by(SchoolSettings.id).limit(1)
    if lock:
        stmt = stmt.with_for_update(read=True).execution_options(populate_existing=True)
    school = (await db.execute(stmt)).scalar_one_or_none()
    if school is None:
        return None, None
    return school.trash_retention_days, school.trash_retention_since


async def update_retention(db: AsyncSession, days: int | None, *, actor_id: int) -> SchoolSettings:
    """Change le délai. Un changement remet le point de départ à maintenant.

    Sans cela, passer de 365 à 30 jours ferait disparaître d'un coup tout ce
    qui dormait depuis plus d'un mois. `null` désactive le balayage.
    """
    from app.services.admin_service import get_school_settings

    school = await get_school_settings(db)
    avant = school.trash_retention_days
    if avant != days or school.trash_retention_since is None:
        school.trash_retention_since = utcnow_naive()
    school.trash_retention_days = days
    await audit_log(
        db,
        entity_type="school_settings",
        action=AuditAction.UPDATE,
        user_id=actor_id,
        entity_id=school.id,
        old_values={"trash_retention_days": avant},
        new_values={"trash_retention_days": days},
    )
    await db.commit()
    return school


@dataclass(frozen=True, slots=True)
class SweepReport:
    """Ce que le balayage a fait, pour les journaux et le totalisateur."""

    warned: int = 0
    purged: int = 0
    failed: int = 0
    skipped: int = 0
    deferred: int = 0
    disabled: bool = False


def _candidate_stmt(*, cutoff: datetime) -> Select[Any]:
    """Les élèves archivés sans trace, avec leur avertissement éventuel.

    Une seule requête pour les deux décisions (avertir, supprimer). Le
    filtre `archived_at <= cutoff` ne fait que réduire l'ensemble ; le délai
    exact se calcule ensuite, car il dépend aussi du point de départ.
    """
    return (
        select(
            Student.id,
            Student.first_name,
            Student.last_name,
            Student.archived_at,
            TrashPurgeWarning.warned_at,
        )
        .select_from(Student)
        .outerjoin(
            TrashPurgeWarning,
            and_(
                TrashPurgeWarning.student_id == Student.id,
                TrashPurgeWarning.archived_at == Student.archived_at,
            ),
        )
        .where(Student.archived_at.is_not(None), Student.archived_at <= cutoff, _trace_free())
        .order_by(Student.archived_at, Student.id)
        .execution_options(**{INCLUDE_ARCHIVED: True})
    )


def _label(row: object) -> str:
    nom = f"{getattr(row, 'last_name', '')} {getattr(row, 'first_name', '')}".strip()
    return f"L'élève {nom}".strip()


async def _warn(
    db: AsyncSession, pending: list[tuple[object, datetime]], *, now: datetime, days: int
) -> int:
    """Envoie UN courriel groupé, puis enregistre la trace seulement s'il est parti."""
    items = [
        PendingPurge(
            label=_label(row),
            purge_on=max(due, now + timedelta(days=WARNING_DAYS)),
        )
        for row, due in pending
    ]
    delivered = await deletion_notice_service.send_purge_warning(
        db, items, days=days, warning_days=WARNING_DAYS
    )
    if not delivered:
        logger.warning(
            "Avertissement de suppression automatique non remis : %s élève(s) non avertis",
            len(items),
        )
        return 0
    for row, _ in pending:
        db.add(
            TrashPurgeWarning(
                student_id=row.id,  # type: ignore[attr-defined]
                archived_at=row.archived_at,  # type: ignore[attr-defined]
                warned_at=now,
            )
        )
    await db.commit()
    return len(pending)


async def _purge_one(db: AsyncSession, student_id: int, *, now: datetime) -> bool:
    """Supprime un élève après l'avoir revérifié sous verrou. Retourne `False` s'il ne faut plus le toucher."""
    from app.services import admin_service, archive_service

    # Relu à chaque élève : la direction peut allonger le délai pendant le passage.
    days, since = await current_policy(db, lock=True)
    if days is None or since is None:
        return False
    recheck = (
        await db.execute(
            _candidate_stmt(cutoff=now + timedelta(days=WARNING_DAYS - days))
            .where(Student.id == student_id)
            .with_for_update()
        )
    ).first()
    if recheck is None:
        return False
    if recheck.warned_at is None or recheck.warned_at > now - timedelta(days=WARNING_DAYS):
        return False
    if due_at(recheck.archived_at, since, days) > now:
        return False
    await archive_service.purge_record(
        db,
        admin_service.STUDENT_KIND,
        student_id,
        reason=auto_reason(days),
        actor_id=None,
    )
    return True


async def sweep_tenant(
    db: AsyncSession, *, now: datetime, max_purges: int = MAX_PURGES_PER_RUN
) -> SweepReport:
    """Un passage pour un établissement : avertir, puis supprimer ce qui est dû."""
    days, since = await current_policy(db)
    if days is None or since is None:
        return SweepReport(disabled=True)

    horizon = now + timedelta(days=WARNING_DAYS)
    rows = (await db.execute(_candidate_stmt(cutoff=horizon - timedelta(days=days)))).all()

    a_avertir: list[tuple[object, datetime]] = []
    a_supprimer: list[object] = []
    for row in rows:
        due = due_at(row.archived_at, since, days)
        if due > horizon:
            continue
        if row.warned_at is None:
            a_avertir.append((row, due))
        elif row.warned_at <= now - timedelta(days=WARNING_DAYS) and due <= now:
            a_supprimer.append(row)

    warned = await _warn(db, a_avertir, now=now, days=days) if a_avertir else 0

    purged = failed = skipped = 0
    for row in a_supprimer[:max_purges]:
        try:
            done = await _purge_one(db, row.id, now=now)  # type: ignore[attr-defined]
        except Exception:
            await db.rollback()
            logger.exception("Suppression automatique échouée pour l'élève %s", row.id)  # type: ignore[attr-defined]
            failed += 1
            continue
        if done:
            purged += 1
        else:
            skipped += 1

    return SweepReport(
        warned=warned,
        purged=purged,
        failed=failed,
        skipped=skipped,
        deferred=max(0, len(a_supprimer) - max_purges),
    )
