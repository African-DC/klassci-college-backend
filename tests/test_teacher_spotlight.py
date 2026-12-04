"""Real SQL checks for teacher scope and current-year isolation."""

from datetime import date, time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.core.exceptions import PermissionDeniedError
from app.models.academic import AcademicYear, Class, Level, Subject
from app.models.grade import Evaluation
from app.models.timetable import TimetableSlot
from app.models.user import TeacherProfile
from app.repositories.teacher_spotlight_repository import search_teacher_records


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
                [Class(id=i, name=f"Classe {i}", level_id=1, max_students=40) for i in (1, 2, 3)]
            )
            await db.flush()
            for i, teacher, year in ((1, 1, 1), (2, 2, 1), (3, 1, 2)):
                db.add(
                    TimetableSlot(
                        id=i,
                        class_id=i,
                        teacher_id=teacher,
                        subject_id=1,
                        academic_year_id=year,
                        day="lundi",
                        start_time=time(8),
                        end_time=time(9),
                    )
                )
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
            await db.commit()
            grants = {"timetable:read", "grades:read"}
            result = await search_teacher_records(db, 101, "Classe", grants)
            assert [(r.type, r.id) for r in result.results] == [("class", 1), ("evaluation", 1)]
            result = await search_teacher_records(db, 102, "Classe", grants)
            assert [(r.type, r.id) for r in result.results] == [("class", 2), ("evaluation", 2)]
            result = await search_teacher_records(db, 101, "Classe", {"grades:read"})
            assert [(r.type, r.id) for r in result.results] == [("evaluation", 1)]
            result = await search_teacher_records(db, 101, "Classe", {"timetable:read"})
            assert [(r.type, r.id) for r in result.results] == [("class", 1)]
            with pytest.raises(PermissionDeniedError):
                await search_teacher_records(db, 999, "Classe", grants)
    finally:
        await engine.dispose()
