"""Bounded, current-year teacher search; never use administrative providers."""

from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import PermissionDeniedError
from app.models.academic import AcademicYear, Class, Subject
from app.models.attendance import AttendanceContext, AttendanceRecord
from app.models.enrollment import Enrollment, EnrollmentStatus
from app.models.grade import Evaluation, Grade, GradeStatus
from app.models.timetable import ScheduleEvent, Timetable, TimetableSlot
from app.models.user import Student, TeacherProfile
from app.repositories.search_repository import prefix, student_exact_name_order, student_predicates
from app.schemas.teacher_spotlight import (
    TeacherSearchResponse,
    TeacherSearchResult,
    TeacherSuggestionsResponse,
)
from app.services.search_class_aliases import class_prefixes

LIMIT = 4


async def search_teacher_records(
    db: AsyncSession, user_id: int, query: str, granted: set[str]
) -> TeacherSearchResponse:
    identity_statement = select(TeacherProfile.id).where(
        TeacherProfile.user_id == user_id, TeacherProfile.archived_at.is_(None)
    )
    teacher_id = (await db.execute(identity_statement)).scalar_one_or_none()
    if teacher_id is None:
        raise PermissionDeniedError("Teacher Spotlight")

    query = " ".join(query.split())
    if len(query) < 2 or not any(char.isalnum() for char in query):
        return TeacherSearchResponse(results=[])
    year_statement = select(AcademicYear.id).where(AcademicYear.is_current.is_(True)).limit(2)
    years = (await db.execute(year_statement)).scalars().all()
    if len(years) != 1:
        return TeacherSearchResponse(results=[])
    year_id = years[0]
    variants = class_prefixes(query)
    class_match = or_(*(Class.name.like(prefix(v), escape="!") for v in variants))
    results: list[TeacherSearchResult] = []
    active_slot = or_(TimetableSlot.timetable_id.is_(None), Timetable.is_active.is_(True))
    assigned_classes = (
        select(TimetableSlot.class_id)
        .outerjoin(Timetable, Timetable.id == TimetableSlot.timetable_id)
        .where(
            TimetableSlot.teacher_id == teacher_id,
            TimetableSlot.academic_year_id == year_id,
            active_slot,
        )
    )

    if "timetable:read" in granted:
        statement = (
            select(Class.id, Class.name)
            .join(TimetableSlot, TimetableSlot.class_id == Class.id)
            .join(Subject, Subject.id == TimetableSlot.subject_id)
            .outerjoin(Timetable, Timetable.id == TimetableSlot.timetable_id)
            .where(
                TimetableSlot.teacher_id == teacher_id,
                TimetableSlot.academic_year_id == year_id,
                active_slot,
                or_(class_match, Subject.name.like(prefix(query), escape="!")),
            )
            .distinct()
            .order_by(Class.name, Class.id)
            .limit(LIMIT)
        )
        rows = (await db.execute(statement)).all()
        results.extend(TeacherSearchResult(type="class", id=row.id, label=row.name) for row in rows)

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
    if "attendance:read" in granted:
        students = (
            select(
                Student.id,
                Student.first_name,
                Student.last_name,
                Enrollment.class_id,
                Class.name.label("class_name"),
            )
            .join(Enrollment, Enrollment.student_id == Student.id)
            .join(Class, Class.id == Enrollment.class_id)
            .where(
                Enrollment.academic_year_id == year_id,
                Enrollment.class_id.in_(assigned_classes),
                Enrollment.status == EnrollmentStatus.VALIDE,
                Enrollment.archived_at.is_(None),
                Student.archived_at.is_(None),
                student_predicates(query),
            )
            .order_by(
                (Student.enrollment_number == query).desc(),
                student_exact_name_order(query),
                Student.last_name_key,
                Student.first_name_key,
                Student.id,
            )
            .limit(LIMIT)
        )
        student_rows = (await db.execute(students)).all()
        results.extend(
            TeacherSearchResult(
                type="student",
                id=row.id,
                label=f"{row.last_name} {row.first_name}",
                subtitle=row.class_name,
                class_id=row.class_id,
            )
            for row in student_rows
        )

    if "timetable:read" in granted:
        courses = (
            select(
                TimetableSlot.id,
                TimetableSlot.day,
                TimetableSlot.start_time,
                TimetableSlot.end_time,
                Class.name.label("class_name"),
                Subject.name.label("subject"),
            )
            .join(Class, Class.id == TimetableSlot.class_id)
            .join(Subject, Subject.id == TimetableSlot.subject_id)
            .outerjoin(Timetable, Timetable.id == TimetableSlot.timetable_id)
            .where(
                TimetableSlot.teacher_id == teacher_id,
                TimetableSlot.academic_year_id == year_id,
                active_slot,
                or_(class_match, Subject.name.like(prefix(query), escape="!")),
            )
            .order_by(TimetableSlot.day, TimetableSlot.start_time, TimetableSlot.id)
            .limit(LIMIT)
        )
        days = {
            "monday": "Lundi",
            "tuesday": "Mardi",
            "wednesday": "Mercredi",
            "thursday": "Jeudi",
            "friday": "Vendredi",
            "saturday": "Samedi",
        }
        course_rows = (await db.execute(courses)).all()
        for row in course_rows:
            day = days.get(row.day, row.day)
            hours = f"{row.start_time:%H:%M}–{row.end_time:%H:%M}"
            results.append(
                TeacherSearchResult(
                    type="course",
                    id=row.id,
                    label=f"{row.subject} · {row.class_name}",
                    subtitle=f"{day} · {hours}",
                )
            )
    return TeacherSearchResponse(results=results)


async def teacher_suggestions(
    db: AsyncSession, user_id: int, granted: set[str], now: datetime
) -> TeacherSuggestionsResponse:
    """Read fresh counts; None means no permission or no unambiguous school year."""
    identity = select(TeacherProfile.id).where(
        TeacherProfile.user_id == user_id, TeacherProfile.archived_at.is_(None)
    )
    teacher_id = (await db.execute(identity)).scalar_one_or_none()
    if teacher_id is None:
        raise PermissionDeniedError("Teacher Spotlight")

    today = now.date()
    years = select(AcademicYear.id).where(AcademicYear.is_current.is_(True)).limit(2)
    year_ids = (await db.execute(years)).scalars().all()
    if len(year_ids) != 1:
        return TeacherSuggestionsResponse()

    year_id = year_ids[0]
    result = TeacherSuggestionsResponse()
    weekdays = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    blocked = (
        select(ScheduleEvent.id)
        .where(
            ScheduleEvent.academic_year_id == year_id,
            ScheduleEvent.blocks_courses.is_(True),
            ScheduleEvent.day == TimetableSlot.day,
            or_(ScheduleEvent.class_id.is_(None), ScheduleEvent.class_id == TimetableSlot.class_id),
            ScheduleEvent.start_time < TimetableSlot.end_time,
            ScheduleEvent.end_time > TimetableSlot.start_time,
        )
        .exists()
    )
    today_slots = (
        select(TimetableSlot.id, TimetableSlot.class_id)
        .outerjoin(Timetable, Timetable.id == TimetableSlot.timetable_id)
        .where(
            TimetableSlot.teacher_id == teacher_id,
            TimetableSlot.academic_year_id == year_id,
            TimetableSlot.day == weekdays[now.weekday()],
            or_(TimetableSlot.timetable_id.is_(None), Timetable.is_active.is_(True)),
            ~blocked,
        )
        .subquery()
    )
    if "timetable:read" in granted:
        stmt = select(func.count()).select_from(today_slots)
        result.today_course_count = (await db.execute(stmt)).scalar_one()

    if "grades:read" in granted:
        stmt = (
            select(func.count(func.distinct(Evaluation.id)))
            .join(Grade, Grade.evaluation_id == Evaluation.id)
            .where(
                Evaluation.teacher_id == teacher_id,
                Evaluation.academic_year_id == year_id,
                Evaluation.date <= today,
                Grade.status.in_([GradeStatus.PENDING, GradeStatus.RETAKE_ALLOWED]),
            )
        )
        result.pending_evaluation_count = (await db.execute(stmt)).scalar_one()

    if "attendance:read" in granted:
        recorded_classes = (
            select(AttendanceContext.context_id)
            .join(AttendanceRecord, AttendanceRecord.context_id == AttendanceContext.id)
            .where(
                AttendanceContext.entity_type == "class",
                AttendanceContext.academic_year_id == year_id,
                AttendanceContext.date == today,
            )
        )
        stmt = select(func.count(func.distinct(today_slots.c.class_id))).where(
            today_slots.c.class_id.not_in(recorded_classes)
        )
        result.classes_without_call_count = (await db.execute(stmt)).scalar_one()

    return result
