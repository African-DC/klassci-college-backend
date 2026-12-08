"""Spotlight directory rules on real SQL: subtitles, namesakes, matricules, phones.

Runs on synthetic in-memory SQLite data only. The MySQL plans are documented in
docs/SPOTLIGHT-BENCHMARK.md and are not measured here.
"""

from datetime import date
from unittest.mock import AsyncMock, patch

from fastapi import Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base
from app.core.dependencies import TokenData
from app.models.academic import AcademicYear, Class, Level
from app.models.enrollment import Enrollment
from app.models.user import Parent, Student
from app.repositories.search_repository import (
    search_classes,
    search_enrollments,
    search_parents,
    search_students,
)
from app.repositories.search_totals import count_totals
from app.routers.search import search
from app.schemas.search import SearchRequest


async def _seed(db: AsyncSession) -> None:
    db.add_all(
        [
            AcademicYear(
                id=1,
                name="2025-2026",
                start_date=date(2025, 9, 1),
                end_date=date(2026, 7, 1),
                is_current=False,
            ),
            AcademicYear(
                id=2,
                name="2026-2027",
                start_date=date(2026, 9, 1),
                end_date=date(2027, 7, 1),
                is_current=True,
            ),
            Level(id=1, name="Collège", order=1),
        ]
    )
    await db.flush()
    db.add_all(
        [
            Class(id=1, name="6ème A", level_id=1, max_students=40),
            Class(id=2, name="6e B", level_id=1, max_students=40),
            Class(id=3, name="5ème A", level_id=1, max_students=40),
        ]
    )
    await db.flush()
    # Six namesakes. Student 1 was enrolled last year and again this year.
    db.add_all(
        [
            Student(id=1, first_name="Aminata", last_name="Koné", enrollment_number="2026-00412"),
            Student(id=2, first_name="Aminata", last_name="Koné", enrollment_number="2025-00101"),
            Student(id=3, first_name="Aminata", last_name="Koné", enrollment_number="2026-00413"),
            Student(id=4, first_name="Aminata", last_name="Koné", enrollment_number="2026-00414"),
            Student(id=5, first_name="Aminata", last_name="Koné", enrollment_number="2026-00415"),
            Student(id=6, first_name="Aminata", last_name="Koné", enrollment_number="2026-00416"),
        ]
    )
    await db.flush()
    db.add_all(
        [
            Enrollment(id=1, student_id=1, class_id=3, academic_year_id=1, status="valide"),
            Enrollment(id=2, student_id=1, class_id=1, academic_year_id=2, status="valide"),
            Enrollment(id=3, student_id=2, class_id=3, academic_year_id=1, status="valide"),
            Enrollment(id=4, student_id=4, class_id=2, academic_year_id=2, status="valide"),
        ]
    )
    await db.commit()


def _engine():
    return create_async_engine("sqlite+aiosqlite://")


async def test_student_subtitle_is_current_class_then_matricule() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await _seed(db)
            rows = {row.id: row.subtitle for row in await search_students(db, "Aminata Koné")}
            assert rows[1] == "6ème A · 2026-00412"
            assert rows[4] == "6e B · 2026-00414"
            # Student 2 has no enrollment this year: the in-force rule falls back to
            # last year's valid enrollment, and the subtitle shows that class.
            assert rows[2] == "5ème A · 2025-2026 · 2025-00101"
    finally:
        await engine.dispose()


async def test_namesakes_rank_current_year_first_and_total_is_reported() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await _seed(db)
            multi = await search_students(db, "Aminata Koné")
            assert len(multi) == 4
            assert [row.id for row in multi[:2]] == [1, 4]
            single = await search_students(db, "Koné")
            assert [row.id for row in single[:2]] == [1, 4]
            totals = await count_totals(
                db, "Aminata Koné", {"student": len(multi)}, parent_phone=False
            )
            assert totals == {"student": 6}
            single_total = await count_totals(db, "Koné", {"student": 4}, parent_phone=False)
            assert single_total == {"student": 6}
    finally:
        await engine.dispose()


async def test_student_with_two_enrollments_appears_once() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await _seed(db)
            students = await search_students(db, "Aminata Koné")
            assert [row.id for row in students].count(1) == 1
            # Enrollment rows are keyed by enrollment id: only the current-year record
            # of student 1 (id 2) is listed, once, next to student 4 (id 4).
            enrollments = await search_enrollments(db, "Aminata Koné")
            assert sorted(row.id for row in enrollments) == [2, 4]
            assert {row.subtitle for row in enrollments if row.id == 2} == {"6ème A · 2026-2027"}
    finally:
        await engine.dispose()


async def test_partial_matricule_needs_three_digits_and_matches_both_ends() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await _seed(db)
            suffix = await search_students(db, "412")
            assert [row.id for row in suffix] == [1]
            prefix = await search_students(db, "2026")
            assert 1 in {row.id for row in prefix}
            exact = await search_students(db, "2026-00412")
            assert exact[0].id == 1
            # Two digits stay exact: no partial matricule, no name match.
            assert await search_students(db, "41") == []
            assert await search_students(db, "00") == []
    finally:
        await engine.dispose()


async def test_class_aliases_resolve_to_one_class() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await _seed(db)
            for query in ("6 A", "6A", "6e A", "6ème A", "6eme A", "sixième A"):
                assert [row.id for row in await search_classes(db, query)] == [1], query
            assert [row.id for row in await search_classes(db, "6 B")] == [2]
            assert [row.id for row in await search_classes(db, "5A")] == [3]
    finally:
        await engine.dispose()


async def _seed_parent(db: AsyncSession) -> None:
    db.add(Parent(id=1, first_name="Mariam", last_name="Koné", phone="+225 07 00 00 00 00"))
    await db.commit()


async def test_parent_phone_matches_only_with_eight_digits_and_permission() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await _seed_parent(db)
            assert await search_parents(db, "0700000000") == []
            matched = await search_parents(db, "0700000000", phone_match=True)
            assert [row.id for row in matched] == [1]
            assert await search_parents(db, "07000", phone_match=True) == []
            international = await search_parents(db, "+225 07 00 00 00 00", phone_match=True)
            assert [row.id for row in international] == [1]
    finally:
        await engine.dispose()


async def test_router_hides_parent_phone_from_callers_without_parent_permission() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await _seed_parent(db)
            user = TokenData(1, "local", "test@example.test")
            request = SearchRequest(q="0700000000")
            with patch(
                "app.core.dependencies.resolve_permissions", new_callable=AsyncMock
            ) as permission:
                permission.return_value = {"admin:students:read"}
                denied = await search(Response(), data=request, current_user=user, db=db)
                assert denied.results == []
                assert denied.totals == {}
                permission.return_value = {"admin:parents:read"}
                allowed = await search(Response(), data=request, current_user=user, db=db)
            assert [(row.type, row.label) for row in allowed.results] == [("parent", "Koné Mariam")]
            assert allowed.totals == {"parent": 1}
            payload = allowed.model_dump_json()
            assert "07" not in payload and "+225" not in payload
    finally:
        await engine.dispose()


async def test_totals_are_only_for_returned_kinds_and_never_below_them() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await _seed(db)
            # A list of two is complete: its total is what was returned, no count runs.
            totals = await count_totals(db, "Aminata Koné", {"student": 2}, parent_phone=False)
            assert totals == {"student": 2}
            full = await count_totals(db, "Aminata Koné", {"student": 4}, parent_phone=False)
            assert full == {"student": 6}
            assert await count_totals(db, "Aminata Koné", {}, parent_phone=False) == {}
            # A kind with approximate hits only reports at least what was returned.
            fuzzy = await count_totals(db, "Zzzzz", {"student": 3}, parent_phone=False)
            assert fuzzy == {"student": 3}
    finally:
        await engine.dispose()


async def test_rejected_and_cancelled_enrollments_never_drive_subtitle_or_boost() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await _seed(db)
            db.add_all(
                [
                    Student(
                        id=10, first_name="Awa", last_name="Diallo", enrollment_number="2026-00500"
                    ),
                    Student(
                        id=11, first_name="Awa", last_name="Diallo", enrollment_number="2026-00501"
                    ),
                    Student(
                        id=12, first_name="Awa", last_name="Diallo", enrollment_number="2026-00502"
                    ),
                    Student(
                        id=13, first_name="Awa", last_name="Diallo", enrollment_number="2026-00503"
                    ),
                ]
            )
            await db.flush()
            db.add_all(
                [
                    # Valid this year: drives the subtitle and the namesake boost.
                    Enrollment(
                        id=5, student_id=11, class_id=1, academic_year_id=2, status="valide"
                    ),
                    # Rejected this year: must neither show nor boost.
                    Enrollment(
                        id=6, student_id=12, class_id=2, academic_year_id=2, status="rejete"
                    ),
                    # Cancelled this year, valid last year: last year's class shows.
                    Enrollment(
                        id=7, student_id=13, class_id=2, academic_year_id=2, status="annule"
                    ),
                    Enrollment(
                        id=8, student_id=13, class_id=3, academic_year_id=1, status="valide"
                    ),
                ]
            )
            await db.commit()
            results = await search_students(db, "Awa Diallo")
            assert [row.id for row in results] == [11, 10, 12, 13]
            subtitles = {row.id: row.subtitle for row in results}
            assert subtitles[11] == "6ème A · 2026-00501"
            assert subtitles[10] == "2026-00500"
            assert subtitles[12] == "2026-00502"
            assert subtitles[13] == "5ème A · 2025-2026 · 2026-00503"
    finally:
        await engine.dispose()


async def test_two_current_year_rows_for_one_student_give_one_result() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            # Two academic years both flagged current (no DB constraint). Both are past,
            # so the later-starting one is in force and the subquery still yields one row.
            db.add_all(
                [
                    AcademicYear(
                        id=1,
                        name="2020-2021",
                        start_date=date(2020, 9, 1),
                        end_date=date(2021, 7, 1),
                        is_current=True,
                    ),
                    AcademicYear(
                        id=2,
                        name="2021-2022",
                        start_date=date(2021, 9, 1),
                        end_date=date(2022, 7, 1),
                        is_current=True,
                    ),
                    Level(id=1, name="Collège", order=1),
                ]
            )
            await db.flush()
            db.add_all(
                [
                    Class(id=1, name="6ème A", level_id=1, max_students=40),
                    Class(id=2, name="6e B", level_id=1, max_students=40),
                ]
            )
            await db.flush()
            db.add(
                Student(
                    id=1, first_name="Fan", last_name="Ouattara", enrollment_number="2026-00900"
                )
            )
            await db.flush()
            db.add_all(
                [
                    Enrollment(id=1, student_id=1, class_id=1, academic_year_id=1, status="valide"),
                    Enrollment(id=2, student_id=1, class_id=2, academic_year_id=2, status="valide"),
                ]
            )
            await db.commit()
            results = await search_students(db, "Fan Ouattara")
            assert [row.id for row in results] == [1]
            # The later-starting year is in force: class 6e B, not 6ème A.
            assert results[0].subtitle == "6e B · 2026-00900"
            assert await count_totals(db, "Fan Ouattara", {"student": 1}, parent_phone=False) == {
                "student": 1
            }
    finally:
        await engine.dispose()


async def test_total_is_capped_at_fifty_on_real_rows() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            db.add_all(
                [
                    Student(
                        id=index,
                        first_name="Fanny",
                        last_name="Zadi",
                        enrollment_number=f"2026-{index:05d}",
                    )
                    for index in range(1, 61)
                ]
            )
            await db.commit()
            capped = await count_totals(db, "Fanny Zadi", {"student": 4}, parent_phone=False)
            assert capped == {"student": 50}
            results = await search_students(db, "Fanny Zadi")
            assert len(results) == 4
            assert capped["student"] >= len(results)
    finally:
        await engine.dispose()


async def test_admin_phone_match_returns_parent_entry_and_no_phone() -> None:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await _seed_parent(db)
            user = TokenData(1, "local", "test@example.test")
            request = SearchRequest(q="0700000000")
            with patch(
                "app.core.dependencies.resolve_permissions", new_callable=AsyncMock
            ) as permission:
                # Students and parents: digit query takes the batched directory path.
                permission.return_value = {"admin:students:read", "admin:parents:read"}
                batched = await search(Response(), data=request, current_user=user, db=db)
                # Parents only: the text path.
                permission.return_value = {"admin:parents:read"}
                textual = await search(Response(), data=request, current_user=user, db=db)
            for response in (batched, textual):
                assert [(row.type, row.id, row.label) for row in response.results] == [
                    ("parent", 1, "Koné Mariam")
                ]
                payload = response.model_dump_json()
                assert "07" not in payload
                assert "+225" not in payload
                assert "225" not in payload
    finally:
        await engine.dispose()
