"""Real SQL checks for teacher scope and current-year isolation."""

from datetime import UTC, date, datetime, time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.core.exceptions import PermissionDeniedError
from app.models.academic import AcademicYear, Class, Level, Subject
from app.models.attendance import AttendanceContext, AttendanceRecord
from app.models.enrollment import Enrollment, EnrollmentStatus
from app.models.grade import Evaluation, Grade
from app.models.timetable import ScheduleEvent, Timetable, TimetableSlot
from app.models.user import Student, TeacherProfile
from app.repositories.teacher_spotlight_repository import (
    search_teacher_records,
    teacher_suggestions,
)


async def test_teacher_search_is_scoped_to_profile_year_and_permissions() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            db.add_all(
                [
                    AcademicYear(
                        id=1,
                        name="2026-2027",
                        start_date=date(2026, 9, 1),
                        end_date=date(2027, 7, 1),
                        is_current=True,
                    ),
                    AcademicYear(
                        id=2,
                        name="2025-2026",
                        start_date=date(2025, 9, 1),
                        end_date=date(2026, 7, 1),
                        is_current=False,
                    ),
                    Level(id=1, name="Test", order=1),
                    Subject(id=1, name="Mathématiques", coefficient=1, hours_per_week=2),
                    TeacherProfile(id=1, user_id=101, first_name="A", last_name="Test"),
                    TeacherProfile(id=2, user_id=102, first_name="B", last_name="Test"),
                ]
            )
            await db.flush()
            db.add_all(
                [Class(id=i, name=f"Classe {i}", level_id=1, max_students=40) for i in (1, 2, 3, 4)]
            )
            await db.flush()
            db.add(Timetable(id=4, class_id=4, academic_year_id=1, is_active=False))
            await db.flush()
            for i, teacher, year in ((1, 1, 1), (2, 2, 1), (3, 1, 2), (4, 1, 1)):
                db.add(
                    TimetableSlot(
                        id=i,
                        class_id=i,
                        teacher_id=teacher,
                        subject_id=1,
                        academic_year_id=year,
                        timetable_id=4 if i == 4 else None,
                        day="monday",
                        start_time=time(8),
                        end_time=time(9),
                    )
                )
                if i == 4:
                    continue
                db.add(
                    Evaluation(
                        id=i,
                        title=f"Devoir {i}",
                        type="devoir",
                        date=date(2026, 10, 1),
                        coefficient=1,
                        subject_id=1,
                        class_id=i,
                        teacher_id=teacher,
                        academic_year_id=year,
                        trimester=1,
                    )
                )
            for i in range(1, 8):
                db.add(
                    Student(
                        id=i,
                        first_name="Fictif",
                        last_name=f"Spot{i}",
                        enrollment_number=f"SP{i}",
                        archived_at=datetime(2026, 10, 1) if i == 6 else None,
                    )
                )
            await db.flush()
            for i, class_id, year in (
                (1, 1, 1),
                (2, 2, 1),
                (3, 1, 2),
                (4, 4, 1),
                (5, 1, 1),
                (6, 1, 1),
                (7, 1, 1),
            ):
                db.add(
                    Enrollment(
                        id=i,
                        student_id=i,
                        class_id=class_id,
                        academic_year_id=year,
                        status=EnrollmentStatus.ANNULE if i == 5 else EnrollmentStatus.VALIDE,
                        archived_at=datetime(2026, 10, 1) if i == 7 else None,
                    )
                )
            await db.commit()
            grants = {"timetable:read", "grades:read", "attendance:read"}
            result = await search_teacher_records(db, 101, "Classe", grants)
            assert [(r.type, r.id) for r in result.results] == [
                ("class", 1),
                ("evaluation", 1),
                ("course", 1),
            ]
            result = await search_teacher_records(db, 102, "Classe", grants)
            assert [(r.type, r.id) for r in result.results] == [
                ("class", 2),
                ("evaluation", 2),
                ("course", 2),
            ]
            result = await search_teacher_records(db, 101, "Classe", {"grades:read"})
            assert [(r.type, r.id) for r in result.results] == [("evaluation", 1)]
            result = await search_teacher_records(db, 101, "Classe", {"timetable:read"})
            assert [(r.type, r.id) for r in result.results] == [("class", 1), ("course", 1)]
            result = await search_teacher_records(db, 101, "Spot", grants)
            assert [(r.type, r.id, r.class_id) for r in result.results] == [("student", 1, 1)]
            result = await search_teacher_records(db, 102, "Spot", grants)
            assert [(r.type, r.id) for r in result.results] == [("student", 2)]
            result = await search_teacher_records(db, 101, "SP1", {"attendance:read"})
            assert [r.id for r in result.results] == [1]
            result = await search_teacher_records(db, 101, "Spot", {"grades:read"})
            assert result.results == []
            with pytest.raises(PermissionDeniedError):
                await search_teacher_records(db, 999, "Classe", grants)

            db.add_all(
                [
                    Grade(id=1, evaluation_id=1, student_id=1, status="pending"),
                    Grade(id=2, evaluation_id=1, student_id=5, status="retake_allowed"),
                    Grade(id=3, evaluation_id=2, student_id=2, status="absent", value=0),
                    Grade(id=4, evaluation_id=3, student_id=3, status="pending"),
                    AttendanceContext(
                        id=1,
                        entity_type="class",
                        context_id=2,
                        date=date(2026, 10, 5),
                        academic_year_id=1,
                    ),
                ]
            )
            await db.flush()
            db.add(AttendanceRecord(id=1, context_id=1, student_id=2, status="present"))
            await db.commit()
            monday = datetime(2026, 10, 5, 7, tzinfo=UTC)
            own = await teacher_suggestions(db, 101, grants, monday)
            assert own.model_dump() == {
                "today_course_count": 1,
                "pending_evaluation_count": 1,
                "classes_without_call_count": 1,
            }
            other = await teacher_suggestions(db, 102, grants, monday)
            assert other.model_dump() == {
                "today_course_count": 1,
                "pending_evaluation_count": 0,
                "classes_without_call_count": 0,
            }
            restricted = await teacher_suggestions(db, 101, {"grades:read"}, monday)
            assert restricted.model_dump() == {
                "today_course_count": None,
                "pending_evaluation_count": 1,
                "classes_without_call_count": None,
            }
            sunday = datetime(2026, 10, 4, 7, tzinfo=UTC)
            assert (await teacher_suggestions(db, 101, grants, sunday)).today_course_count == 0
            with pytest.raises(PermissionDeniedError):
                await teacher_suggestions(db, 999, grants, monday)

            db.add_all(
                [
                    ScheduleEvent(
                        id=1,
                        academic_year_id=1,
                        class_id=1,
                        title="Activité bloquante",
                        category="other",
                        blocks_courses=True,
                        day="monday",
                        start_time=time(8),
                        end_time=time(9),
                    ),
                    ScheduleEvent(
                        id=2,
                        academic_year_id=1,
                        title="Information non bloquante",
                        category="other",
                        blocks_courses=False,
                        day="monday",
                        start_time=time(8),
                        end_time=time(9),
                    ),
                    ScheduleEvent(
                        id=3,
                        academic_year_id=1,
                        title="Pause après le cours",
                        category="recess",
                        blocks_courses=True,
                        day="monday",
                        start_time=time(9),
                        end_time=time(10),
                    ),
                ]
            )
            await db.commit()
            blocked = await teacher_suggestions(db, 101, grants, monday)
            assert blocked.today_course_count == 0
            assert blocked.classes_without_call_count == 0
            assert blocked.pending_evaluation_count == 1
            assert (await teacher_suggestions(db, 102, grants, monday)).today_course_count == 1
            db.add(
                ScheduleEvent(
                    id=4,
                    academic_year_id=1,
                    title="Activité établissement",
                    category="assembly",
                    blocks_courses=True,
                    day="monday",
                    start_time=time(8, 30),
                    end_time=time(9, 30),
                )
            )
            await db.commit()
            assert (await teacher_suggestions(db, 102, grants, monday)).today_course_count == 0
    finally:
        await engine.dispose()
