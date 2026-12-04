"""Bounded, current-year teacher search; never use administrative providers."""

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import PermissionDeniedError
from app.models.academic import AcademicYear, Class, Subject
from app.models.grade import Evaluation
from app.models.timetable import Timetable, TimetableSlot
from app.models.user import TeacherProfile
from app.repositories.search_repository import prefix
from app.schemas.teacher_spotlight import TeacherSearchResponse, TeacherSearchResult
from app.services.search_class_aliases import class_prefixes

LIMIT = 4


async def search_teacher_records(
    db: AsyncSession, user_id: int, query: str, granted: set[str]
) -> TeacherSearchResponse:
    teacher_id = (
        await db.execute(
            select(TeacherProfile.id).where(
                TeacherProfile.user_id == user_id, TeacherProfile.archived_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if teacher_id is None:
        raise PermissionDeniedError("Teacher Spotlight")

    query = " ".join(query.split())
    if len(query) < 2 or not any(char.isalnum() for char in query):
        return TeacherSearchResponse(results=[])
    years = (
        await db.execute(
            select(AcademicYear.id).where(AcademicYear.is_current.is_(True)).limit(2)
        )
    ).scalars().all()
    if len(years) != 1:
        return TeacherSearchResponse(results=[])
    year_id = years[0]
    variants = class_prefixes(query)
    class_match = or_(*(Class.name.like(prefix(v), escape="!") for v in variants))
    results: list[TeacherSearchResult] = []

    if "timetable:read" in granted:
        statement = (
            select(Class.id, Class.name)
            .join(TimetableSlot, TimetableSlot.class_id == Class.id)
            .join(Subject, Subject.id == TimetableSlot.subject_id)
            .outerjoin(Timetable, Timetable.id == TimetableSlot.timetable_id)
            .where(
                TimetableSlot.teacher_id == teacher_id,
                TimetableSlot.academic_year_id == year_id,
                or_(TimetableSlot.timetable_id.is_(None), Timetable.is_active.is_(True)),
                or_(class_match, Subject.name.like(prefix(query), escape="!")),
            )
            .distinct()
            .order_by(Class.name, Class.id)
            .limit(LIMIT)
        )
        rows = (await db.execute(statement)).all()
        results.extend(
            TeacherSearchResult(type="class", id=row.id, label=row.name) for row in rows
        )

    if "grades:read" in granted:
        statement = (
            select(Evaluation.id, Evaluation.title, Class.name, Subject.name.label("subject"))
            .join(Class, Class.id == Evaluation.class_id)
            .join(Subject, Subject.id == Evaluation.subject_id)
            .where(
                Evaluation.teacher_id == teacher_id,
                Evaluation.academic_year_id == year_id,
                or_(
                    Evaluation.title.like(prefix(query), escape="!"),
                    class_match,
                    Subject.name.like(prefix(query), escape="!"),
                ),
            )
            .order_by(Evaluation.date.desc(), Evaluation.id.desc())
            .limit(LIMIT)
        )
        rows = (await db.execute(statement)).all()
        results.extend(
            TeacherSearchResult(
                type="evaluation",
                id=row.id,
                label=row.title,
                subtitle=f"{row.name} · {row.subject}",
            )
            for row in rows
        )
    return TeacherSearchResponse(results=results)
