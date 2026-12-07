"""Exercise actual SQL and ownership, not administrative search mocks."""

from datetime import date, datetime, time
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.core.exceptions import NotFoundError, PermissionDeniedError
from app.models.academic import AcademicYear, Class, Level, Subject
from app.models.attendance import AttendanceContext, AttendanceRecord
from app.models.enrollment import Enrollment
from app.models.fee import Payment
from app.models.grade import Bulletin, Evaluation, Grade
from app.models.timetable import TimetableSlot
from app.models.user import Parent, ParentStudent, Student, TeacherProfile
from app.repositories.family_receipt_repository import (
    load_family_receipt,
    parent_receipt_preview,
    student_receipt_preview,
)
from app.repositories.family_spotlight_repository import (
    parent_suggestions,
    search_parent_records,
    search_student_records,
    student_suggestions,
)
from app.services.payments.receipt import get_family_receipt_pdf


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
                    TeacherProfile(id=1, user_id=301, first_name="Prof", last_name="Fictif"),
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
            parent_bulletins = await search_parent_records(db, 101, "bulletins")
            assert [(r.type, r.id, r.child_id) for r in parent_bulletins.results] == [
                ("child_bulletin", 1, 1)
            ]
            other_bulletins = await search_parent_records(db, 102, "bulletins")
            assert [r.id for r in other_bulletins.results] == [3]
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
                "child_id": None,
            }
            with pytest.raises(PermissionDeniedError):
                await search_student_records(db, 203, "Devoir")
            with pytest.raises(PermissionDeniedError):
                await search_parent_records(db, 201, "Spot")
            db.add_all(
                [
                    Enrollment(id=1, student_id=1, class_id=1, academic_year_id=1, status="valide"),
                    TimetableSlot(
                        id=1,
                        class_id=1,
                        teacher_id=1,
                        subject_id=1,
                        academic_year_id=1,
                        day="thursday",
                        start_time=time(8),
                        end_time=time(9),
                    ),
                    AttendanceContext(
                        id=1,
                        entity_type="class",
                        context_id=1,
                        date=date(2026, 10, 1),
                        academic_year_id=1,
                    ),
                ]
            )
            await db.flush()
            db.add_all(
                [
                    AttendanceRecord(id=1, context_id=1, student_id=1, status="absent"),
                    AttendanceRecord(id=2, context_id=1, student_id=2, status="present"),
                    AttendanceRecord(id=3, context_id=1, student_id=3, status="absent"),
                ]
            )
            await db.commit()
            certificates = await search_parent_records(db, 101, "certificat de scolarité")
            assert [(r.type, r.id) for r in certificates.results] == [("certificate", 1)]
            docs = await search_parent_records(db, 101, "documents")
            assert [(r.type, r.id) for r in docs.results] == [
                ("certificate", 1),
                ("attendance_certificate", 1),
            ]
            assert (await search_parent_records(db, 102, "documents")).results == []
            today = date(2026, 10, 1)
            first = await parent_suggestions(db, 101, today)
            second = await parent_suggestions(db, 102, today)
            assert first.today_absence_count == 1
            assert second.today_absence_count == 0
            assert first.published_bulletin_count == second.published_bulletin_count == 1
            assert first.today_course_count is None
            own = await student_suggestions(db, 201, today)
            other = await student_suggestions(db, 202, today)
            assert own.today_course_count == 1
            assert other.today_course_count == 0
            assert own.upcoming_evaluation_count == other.upcoming_evaluation_count == 1
            assert own.published_bulletin_count == 1
            assert own.today_absence_count is None
            with pytest.raises(PermissionDeniedError):
                await student_suggestions(db, 203, today)
            db.add(Enrollment(id=2, student_id=2, class_id=1, academic_year_id=1, status="valide"))
            await db.flush()
            fixtures = [
                (1, 1, "completed"),
                (2, 2, "completed"),
                (3, 1, "cancelled"),
                (4, None, "completed"),
            ]
            for i, enrollment, status in fixtures:
                db.add(
                    Payment(
                        id=i,
                        enrollment_id=enrollment,
                        amount=100,
                        method="cash",
                        status=status,
                        reference=f"REC-FAMILY-{i}",
                        notes="Note interne de caisse",
                    )
                )
            await db.commit()
            for query in ("reçus", "REC-FAMILY", "reçu REC-FAMILY-1"):
                rows = (await search_parent_records(db, 101, query)).results
                assert [(row.type, row.id) for row in rows] == [("receipt", 1)]
            assert (await search_parent_records(db, 101, "REC-FAMILY-2")).results == []
            assert [r.id for r in (await search_student_records(db, 202, "reçus")).results] == [2]
            assert (await parent_receipt_preview(db, 101, 1)).child_id == 1
            assert (await student_receipt_preview(db, 201, 1)).id == 1
            assert (await load_family_receipt(db, 101, 1, parent=True)).id == 1
            assert (await load_family_receipt(db, 202, 2, parent=False)).id == 2
            with (
                patch(
                    "app.services.payments.receipt._get_school_settings",
                    new_callable=AsyncMock,
                    return_value={},
                ),
                patch(
                    "app.services.payments.receipt._build_situation",
                    new_callable=AsyncMock,
                    return_value={},
                ),
                patch(
                    "app.services.payments.receipt._build_schedule",
                    new_callable=AsyncMock,
                    return_value={},
                ),
                patch(
                    "app.services.payments.receipt.generate_receipt_pdf",
                    return_value=b"%PDF-1.4",
                ) as render,
            ):
                assert await get_family_receipt_pdf(db, 101, 1, parent=True) == b"%PDF-1.4"
                assert render.call_args.args[0]["notes"] is None
                assert render.call_args.args[0]["reference"] == "REC-FAMILY-1"
                for forbidden in (2, 3, 4):
                    with pytest.raises(NotFoundError):
                        await get_family_receipt_pdf(db, 101, forbidden, parent=True)
                    with pytest.raises(NotFoundError):
                        await get_family_receipt_pdf(db, 201, forbidden, parent=False)
                assert render.call_count == 1
            for forbidden in (2, 3, 4):
                with pytest.raises(NotFoundError):
                    await parent_receipt_preview(db, 101, forbidden)
                with pytest.raises(NotFoundError):
                    await student_receipt_preview(db, 201, forbidden)
    finally:
        await engine.dispose()
