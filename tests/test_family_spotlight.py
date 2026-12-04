"""Exercise actual SQL and ownership, not administrative search mocks."""

from datetime import date, datetime

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.core.exceptions import PermissionDeniedError
from app.models.academic import AcademicYear, Class, Level, Subject
from app.models.grade import Bulletin, Evaluation, Grade
from app.models.user import Parent, ParentStudent, Student, TeacherProfile
from app.repositories.family_spotlight_repository import (
    search_parent_records,
    search_student_records,
)


async def test_family_search_ownership_and_publication() -> None:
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
                    Level(id=1, name="Test", order=1),
                    Subject(id=1, name="Mathématiques", coefficient=1, hours_per_week=2),
                    TeacherProfile(id=1, first_name="Prof", last_name="Fictif"),
                    Parent(id=1, user_id=101, first_name="A", last_name="Parent"),
                    Parent(id=2, user_id=102, first_name="B", last_name="Parent"),
                ]
            )
            await db.flush()
            db.add(Class(id=1, name="6e A", level_id=1, max_students=40))
            for i in (1, 2, 3):
                db.add(
                    Student(
                        id=i,
                        user_id=200 + i,
                        first_name="Fictif",
                        last_name=f"Spot{i}",
                        enrollment_number=f"SP{i}",
                        archived_at=datetime(2026, 10, 1) if i == 3 else None,
                    )
                )
            await db.flush()
            db.add_all(
                [
                    ParentStudent(parent_id=1, student_id=1),
                    ParentStudent(parent_id=2, student_id=2),
                    ParentStudent(parent_id=1, student_id=3),
                ]
            )
            for i in (1, 2):
                db.add(
                    Evaluation(
                        id=i,
                        title=f"Devoir {i}",
                        type="devoir",
                        date=date(2026, 10, 1),
                        coefficient=1,
                        subject_id=1,
                        class_id=1,
                        teacher_id=1,
                        academic_year_id=1,
                        trimester=1,
                    )
                )
            await db.flush()
            db.add_all(
                [
                    Grade(id=1, student_id=1, evaluation_id=1, status="entered", value=14),
                    Grade(id=2, student_id=2, evaluation_id=2, status="entered", value=15),
                    Bulletin(
                        id=1,
                        student_id=1,
                        class_id=1,
                        academic_year_id=1,
                        trimester=1,
                        is_published=True,
                        average=14,
                        file_url="private.pdf",
                    ),
                    Bulletin(
                        id=2,
                        student_id=1,
                        class_id=1,
                        academic_year_id=1,
                        trimester=2,
                        is_published=False,
                    ),
                    Bulletin(
                        id=3,
                        student_id=2,
                        class_id=1,
                        academic_year_id=1,
                        trimester=1,
                        is_published=True,
                    ),
                ]
            )
            await db.commit()
            assert [r.id for r in (await search_parent_records(db, 101, "Spot")).results] == [1]
            assert [r.id for r in (await search_parent_records(db, 102, "Spot")).results] == [2]
            assert (await search_parent_records(db, 101, "SP2")).results == []
            own = await search_student_records(db, 201, "Devoir")
            assert [(r.type, r.id) for r in own.results] == [("evaluation", 1)]
            assert [r.id for r in (await search_student_records(db, 202, "Math")).results] == [2]
            bulletin = await search_student_records(db, 201, "bulletin")
            assert [r.id for r in bulletin.results] == [1]
            plural = await search_student_records(db, 201, "bulletins")
            assert plural == bulletin
            assert bulletin.results[0].model_dump() == {
                "type": "bulletin",
                "id": 1,
                "label": "Bulletin · Trimestre 1",
                "subtitle": "2026-2027",
            }
            with pytest.raises(PermissionDeniedError):
                await search_student_records(db, 203, "Devoir")
            with pytest.raises(PermissionDeniedError):
                await search_parent_records(db, 201, "Spot")
    finally:
        await engine.dispose()
