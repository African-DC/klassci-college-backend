"""Minimal, on-demand Spotlight previews; never load full ORM objects."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.models.academic import AcademicYear, Class, Level
from app.models.enrollment import Enrollment
from app.models.user import Parent, Student, TeacherProfile
from app.schemas.search import PreviewField, SearchKind, SearchPreview


async def load_preview(db: AsyncSession, kind: SearchKind, entity_id: int) -> SearchPreview:
    if kind == "student":
        stmt = select(Student.first_name, Student.last_name, Student.enrollment_number).where(
            Student.id == entity_id, Student.archived_at.is_(None)
        )
    elif kind == "teacher":
        stmt = select(
            TeacherProfile.first_name, TeacherProfile.last_name, TeacherProfile.speciality
        ).where(TeacherProfile.id == entity_id, TeacherProfile.archived_at.is_(None))
    elif kind == "parent":
        stmt = select(Parent.first_name, Parent.last_name).where(
            Parent.id == entity_id, Parent.archived_at.is_(None)
        )
    elif kind == "class":
        stmt = (
            select(Class.name, Level.name.label("level_name"), Class.max_students)
            .join(Level, Level.id == Class.level_id)
            .where(Class.id == entity_id)
        )
    else:
        stmt = (
            select(
                Student.first_name,
                Student.last_name,
                Class.name.label("class_name"),
                AcademicYear.name.label("year_name"),
                Enrollment.status,
            )
            .select_from(Enrollment)
            .join(Student, Student.id == Enrollment.student_id)
            .join(Class, Class.id == Enrollment.class_id)
            .join(AcademicYear, AcademicYear.id == Enrollment.academic_year_id)
            .where(
                Enrollment.id == entity_id,
                Enrollment.archived_at.is_(None),
                Student.archived_at.is_(None),
                AcademicYear.is_current.is_(True),
            )
        )
    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        raise NotFoundError(kind, entity_id)
    label = row.name if kind == "class" else f"{row.last_name} {row.first_name}"
    fields = []
    if kind == "student":
        values = [("Matricule", row.enrollment_number)]
    elif kind == "teacher":
        values = [("Spécialité", row.speciality)]
    elif kind == "parent":
        values = []
    elif kind == "class":
        values = [("Niveau", row.level_name), ("Capacité maximale", row.max_students)]
    else:
        status = getattr(row.status, "value", row.status)
        statuses = {
            "prospect": "Prospect",
            "en_validation": "En validation",
            "valide": "Validée",
            "rejete": "Rejetée",
            "annule": "Annulée",
        }
        values = [
            ("Classe", row.class_name),
            ("Année scolaire", row.year_name),
            ("Statut", statuses.get(status, status)),
        ]
    for key, value in values:
        if value is not None and str(value).strip():
            fields.append(PreviewField(label=key, value=str(value)))
    return SearchPreview(type=kind, id=entity_id, label=label, fields=fields)
