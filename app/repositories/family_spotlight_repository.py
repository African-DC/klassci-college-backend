"""Family search constrained to the existing portal ownership relationships."""

import unicodedata
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import PermissionDeniedError
from app.models.academic import AcademicYear, Subject
from app.models.attendance import AttendanceContext, AttendanceRecord, AttendanceStatus
from app.models.enrollment import Enrollment, EnrollmentStatus
from app.models.grade import Bulletin, Evaluation, Grade
from app.models.timetable import ScheduleEvent, Timetable, TimetableSlot
from app.models.user import Parent, ParentStudent, Student
from app.repositories.family_receipt_repository import (
    family_receipt_reference,
    parent_receipt_statement,
    search_family_receipts,
    student_receipt_statement,
)
from app.repositories.search_repository import prefix, student_exact_name_order, student_predicates
from app.schemas.family_spotlight import (
    FamilySearchResponse,
    FamilySearchResult,
    FamilySuggestionsResponse,
)

LIMIT = 4


def _query(value: str) -> str:
    value = " ".join(value.split())
    return value if len(value) >= 2 and any(char.isalnum() for char in value) else ""


async def search_parent_records(db: AsyncSession, user_id: int, query: str) -> FamilySearchResponse:
    identity = select(Parent.id).where(Parent.user_id == user_id, Parent.archived_at.is_(None))
    parent_id = (await db.execute(identity)).scalar_one_or_none()
    if parent_id is None:
        raise PermissionDeniedError("Family Spotlight")
    query = _query(query)
    if not query:
        return FamilySearchResponse(results=[])
    reference = family_receipt_reference(query)
    if reference is not None:
        stmt = parent_receipt_statement(parent_id)
        return FamilySearchResponse(results=await search_family_receipts(db, stmt, reference))

    stmt = (
        select(Student.id, Student.first_name, Student.last_name)
        .join(ParentStudent, ParentStudent.student_id == Student.id)
        .where(
            ParentStudent.parent_id == parent_id,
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
    rows = (await db.execute(stmt)).all()
    results = [
        FamilySearchResult(type="child", id=row.id, label=f"{row.last_name} {row.first_name}")
        for row in rows
    ]
    results.extend(await _parent_document_results(db, parent_id, query))
    return FamilySearchResponse(results=results)


def _document_query(query: str) -> str:
    return "".join(
        char
        for char in unicodedata.normalize("NFD", query.casefold())
        if not unicodedata.combining(char)
    )


async def _parent_document_results(
    db: AsyncSession, parent_id: int, query: str
) -> list[FamilySearchResult]:
    """Find only linked children's published bulletins or existing document actions."""
    normalized = _document_query(query)
    children = (
        select(Student.id)
        .join(ParentStudent, ParentStudent.student_id == Student.id)
        .where(ParentStudent.parent_id == parent_id, Student.archived_at.is_(None))
    )
    results: list[FamilySearchResult] = []
    if "bulletin".startswith(normalized) or normalized == "bulletins":
        stmt = (
            select(
                Bulletin.id,
                Bulletin.student_id,
                Bulletin.trimester,
                AcademicYear.name,
                Student.first_name,
                Student.last_name,
            )
            .join(Student, Student.id == Bulletin.student_id)
            .join(AcademicYear, AcademicYear.id == Bulletin.academic_year_id)
            .where(Bulletin.student_id.in_(children), Bulletin.is_published.is_(True))
            .order_by(
                Bulletin.academic_year_id.desc(), Bulletin.trimester.desc(), Bulletin.id.desc()
            )
            .limit(LIMIT)
        )
        for row in (await db.execute(stmt)).all():
            results.append(
                FamilySearchResult(
                    type="child_bulletin",
                    id=row.id,
                    child_id=row.student_id,
                    label=f"Bulletin · Trimestre {row.trimester}",
                    subtitle=f"{row.last_name} {row.first_name} · {row.name}",
                )
            )
    certificate = normalized == "documents" or "certificat de scolarite".startswith(normalized)
    attendance = normalized == "documents" or "attestation de frequentation".startswith(normalized)
    if not (certificate or attendance):
        return results
    year = await _current_year(db)
    if year is None:
        return results
    enrolled = (
        select(Student.id, Student.first_name, Student.last_name)
        .join(Enrollment, Enrollment.student_id == Student.id)
        .where(
            Student.id.in_(children),
            Enrollment.academic_year_id == year,
            Enrollment.status == EnrollmentStatus.VALIDE,
            Enrollment.archived_at.is_(None),
        )
        .order_by(Student.last_name_key, Student.first_name_key, Student.id)
        .limit(LIMIT)
    )
    for row in (await db.execute(enrolled)).all():
        subtitle = f"{row.last_name} {row.first_name} · Conditions à vérifier"
        if certificate:
            results.append(
                FamilySearchResult(
                    type="certificate",
                    id=row.id,
                    label="Certificat de scolarité",
                    subtitle=subtitle,
                )
            )
        if attendance:
            results.append(
                FamilySearchResult(
                    type="attendance_certificate",
                    id=row.id,
                    label="Attestation de fréquentation",
                    subtitle=subtitle,
                )
            )
    return results


async def search_student_records(
    db: AsyncSession, user_id: int, query: str
) -> FamilySearchResponse:
    identity = select(Student.id).where(Student.user_id == user_id, Student.archived_at.is_(None))
    student_id = (await db.execute(identity)).scalar_one_or_none()
    if student_id is None:
        raise PermissionDeniedError("Family Spotlight")
    query = _query(query)
    if not query:
        return FamilySearchResponse(results=[])
    reference = family_receipt_reference(query)
    if reference is not None:
        stmt = student_receipt_statement(student_id)
        return FamilySearchResponse(results=await search_family_receipts(db, stmt, reference))

    evaluations = (
        select(Evaluation.id, Evaluation.title, Subject.name, Evaluation.trimester)
        .join(Grade, Grade.evaluation_id == Evaluation.id)
        .join(Subject, Subject.id == Evaluation.subject_id)
        .where(
            Grade.student_id == student_id,
            or_(
                Evaluation.title.like(prefix(query), escape="!"),
                Subject.name.like(prefix(query), escape="!"),
            ),
        )
        .distinct()
        .order_by(Evaluation.id.desc())
        .limit(LIMIT)
    )
    rows = (await db.execute(evaluations)).all()
    results = [
        FamilySearchResult(
            type="evaluation",
            id=row.id,
            label=row.title,
            subtitle=f"{row.name} · Trimestre {row.trimester}",
        )
        for row in rows
    ]

    # Only the existence of an already published bulletin, as in the portal.
    # Never select its average, rank, mention, file URL or withholding amount.
    label = query.casefold()
    bulletin_query = query
    if "bulletin".startswith(label) or label == "bulletins":
        bulletin_query = ""
    elif label.startswith("bulletin "):
        bulletin_query = query[9:].strip()
    elif label.startswith("bulletins "):
        bulletin_query = query[10:].strip()
    bulletins = (
        select(Bulletin.id, Bulletin.trimester, AcademicYear.name)
        .join(AcademicYear, AcademicYear.id == Bulletin.academic_year_id)
        .where(
            Bulletin.student_id == student_id,
            Bulletin.is_published.is_(True),
            AcademicYear.name.like(prefix(bulletin_query), escape="!"),
        )
        .order_by(Bulletin.academic_year_id.desc(), Bulletin.trimester.desc(), Bulletin.id.desc())
        .limit(LIMIT)
    )
    bulletin_rows = (await db.execute(bulletins)).all()
    results.extend(
        FamilySearchResult(
            type="bulletin",
            id=row.id,
            label=f"Bulletin · Trimestre {row.trimester}",
            subtitle=row.name,
        )
        for row in bulletin_rows
    )
    return FamilySearchResponse(results=results)


async def _current_year(db: AsyncSession) -> int | None:
    stmt = select(AcademicYear.id).where(AcademicYear.is_current.is_(True)).limit(2)
    ids = (await db.execute(stmt)).scalars().all()
    return ids[0] if len(ids) == 1 else None


async def parent_suggestions(
    db: AsyncSession, user_id: int, today: date
) -> FamilySuggestionsResponse:
    identity = select(Parent.id).where(Parent.user_id == user_id, Parent.archived_at.is_(None))
    parent_id = (await db.execute(identity)).scalar_one_or_none()
    if parent_id is None:
        raise PermissionDeniedError("Family Spotlight")
    year = await _current_year(db)
    if year is None:
        return FamilySuggestionsResponse()
    children = (
        select(ParentStudent.student_id)
        .join(Student, Student.id == ParentStudent.student_id)
        .where(ParentStudent.parent_id == parent_id, Student.archived_at.is_(None))
    )
    bulletins = select(func.count(Bulletin.id)).where(
        Bulletin.student_id.in_(children),
        Bulletin.academic_year_id == year,
        Bulletin.is_published.is_(True),
    )
    absences = (
        select(func.count(func.distinct(AttendanceRecord.student_id)))
        .join(AttendanceContext, AttendanceContext.id == AttendanceRecord.context_id)
        .where(
            AttendanceRecord.student_id.in_(children),
            AttendanceContext.academic_year_id == year,
            AttendanceContext.date == today,
            AttendanceRecord.status == AttendanceStatus.ABSENT,
        )
    )
    return FamilySuggestionsResponse(
        published_bulletin_count=(await db.execute(bulletins)).scalar_one(),
        today_absence_count=(await db.execute(absences)).scalar_one(),
    )


async def student_suggestions(
    db: AsyncSession, user_id: int, today: date
) -> FamilySuggestionsResponse:
    identity = select(Student.id).where(Student.user_id == user_id, Student.archived_at.is_(None))
    student_id = (await db.execute(identity)).scalar_one_or_none()
    if student_id is None:
        raise PermissionDeniedError("Family Spotlight")
    year = await _current_year(db)
    if year is None:
        return FamilySuggestionsResponse()
    bulletins = select(func.count(Bulletin.id)).where(
        Bulletin.student_id == student_id,
        Bulletin.academic_year_id == year,
        Bulletin.is_published.is_(True),
    )
    evaluations = (
        select(func.count(func.distinct(Evaluation.id)))
        .join(Grade, Grade.evaluation_id == Evaluation.id)
        .where(
            Grade.student_id == student_id,
            Evaluation.academic_year_id == year,
            Evaluation.date >= today,
        )
    )
    classes = select(Enrollment.class_id).where(
        Enrollment.student_id == student_id,
        Enrollment.academic_year_id == year,
        Enrollment.status == EnrollmentStatus.VALIDE,
        Enrollment.archived_at.is_(None),
    )
    weekdays = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    blocked = (
        select(ScheduleEvent.id)
        .where(
            ScheduleEvent.academic_year_id == year,
            ScheduleEvent.blocks_courses.is_(True),
            ScheduleEvent.day == TimetableSlot.day,
            or_(ScheduleEvent.class_id.is_(None), ScheduleEvent.class_id == TimetableSlot.class_id),
            ScheduleEvent.start_time < TimetableSlot.end_time,
            ScheduleEvent.end_time > TimetableSlot.start_time,
        )
        .exists()
    )
    courses = (
        select(func.count(TimetableSlot.id))
        .outerjoin(Timetable, Timetable.id == TimetableSlot.timetable_id)
        .where(
            TimetableSlot.class_id.in_(classes),
            TimetableSlot.academic_year_id == year,
            TimetableSlot.day == weekdays[today.weekday()],
            or_(TimetableSlot.timetable_id.is_(None), Timetable.is_active.is_(True)),
            ~blocked,
        )
    )
    return FamilySuggestionsResponse(
        published_bulletin_count=(await db.execute(bulletins)).scalar_one(),
        today_course_count=(await db.execute(courses)).scalar_one(),
        upcoming_evaluation_count=(await db.execute(evaluations)).scalar_one(),
    )
