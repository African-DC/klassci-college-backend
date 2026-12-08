"""Spotlight statements per keystroke, and the bounds behind them, on synthetic SQLite data.

The counts are SQL statements issued by the search itself. Permission lookups are
patched out, so they are not part of the budget.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from unittest.mock import AsyncMock, patch

from fastapi import Response
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base
from app.core.dependencies import TokenData
from app.models.academic import AcademicYear, Class, Level
from app.models.enrollment import Enrollment
from app.models.user import Parent, Student
from app.repositories.search_repository import search_parents, search_students
from app.routers.search import search
from app.schemas.search import SearchRequest

USER = TokenData(1, "local", "test@example.test")
STUDENTS = "admin:students:read"
PARENTS = "admin:parents:read"
ENROLLMENTS = "enrollments:read"


class StatementCounter:
    def __init__(self, engine) -> None:
        self.count = 0
        event.listen(engine.sync_engine, "before_cursor_execute", self._on_execute)

    def _on_execute(self, *_args) -> None:
        self.count += 1

    def reset(self) -> None:
        self.count = 0


@asynccontextmanager
async def _database() -> AsyncIterator[tuple[AsyncSession, StatementCounter]]:
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        counter = StatementCounter(engine)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            yield db, counter
    finally:
        await engine.dispose()


async def _seed(db: AsyncSession, namesakes: int = 40) -> None:
    """`namesakes` students named Aminata Koné; only the last one is enrolled this year."""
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
            Class(id=2, name="5ème A", level_id=1, max_students=40),
        ]
    )
    await db.flush()
    db.add_all(
        [
            Student(
                id=index,
                first_name="Aminata",
                last_name="Koné",
                enrollment_number=f"2025-{index:05d}",
            )
            for index in range(1, namesakes + 1)
        ]
    )
    await db.flush()
    db.add(Enrollment(id=1, student_id=namesakes, class_id=1, academic_year_id=2, status="valide"))
    await db.commit()


async def _search(db: AsyncSession, counter: StatementCounter, query: str, permissions, types):
    """Router search with permissions stubbed; returns the response and its statement count."""
    counter.reset()
    with patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission:
        permission.return_value = set(permissions)
        response = await search(
            Response(), data=SearchRequest(q=query, types=types), current_user=USER, db=db
        )
    return response, counter.count


async def _seed_parents(db: AsyncSession) -> None:
    db.add_all(
        [
            Parent(id=1, first_name="Mariam", last_name="Koné", phone="+225 07 00 00 00 00"),
            Parent(id=2, first_name="Awa", last_name="Diallo", phone="01 02 03 04 05"),
        ]
    )
    await db.commit()


async def test_single_name_word_is_one_statement_plus_one_bounded_count() -> None:
    async with _database() as (db, counter):
        await _seed(db)
        response, statements = await _search(db, counter, "Koné", {STUDENTS}, ["student"])
        assert len(response.results) == 4
        assert response.totals == {"student": 40}
        assert statements == 2


async def test_multi_word_name_is_one_statement_plus_one_bounded_count() -> None:
    async with _database() as (db, counter):
        await _seed(db)
        response, statements = await _search(db, counter, "Aminata Koné", {STUDENTS}, ["student"])
        assert len(response.results) == 4
        assert response.totals == {"student": 40}
        assert statements == 2


async def test_unmatched_long_name_adds_only_the_fuzzy_statement() -> None:
    async with _database() as (db, counter):
        await _seed(db)
        response, statements = await _search(db, counter, "Zzqqxx", {STUDENTS}, ["student"])
        assert response.results == []
        assert response.totals == {}
        assert statements == 2


async def test_matricule_suffix_runs_only_after_an_empty_prefix_search() -> None:
    async with _database() as (db, counter):
        await _seed(db)
        # "00017" is no matricule prefix: the prefix statement is empty, so the suffix runs.
        response, statements = await _search(db, counter, "00017", {STUDENTS}, ["student"])
        assert [row.id for row in response.results] == [17]
        assert statements == 2


async def test_matricule_prefix_hit_never_runs_the_suffix() -> None:
    async with _database() as (db, counter):
        await _seed(db)
        # "2025" is a matricule prefix: the list is full, so one count follows, no suffix.
        response, statements = await _search(db, counter, "2025", {STUDENTS}, ["student"])
        assert len(response.results) == 4
        assert response.totals == {"student": 40}
        assert statements == 2


async def test_exact_matricule_with_separator_is_one_statement() -> None:
    async with _database() as (db, counter):
        await _seed(db)
        response, statements = await _search(db, counter, "2025-00017", {STUDENTS}, ["student"])
        assert [row.id for row in response.results] == [17]
        assert statements == 1


async def test_digit_batch_runs_one_suffix_statement_for_empty_matricule_kinds() -> None:
    async with _database() as (db, counter):
        await _seed(db)
        response, statements = await _search(
            db, counter, "00017", {STUDENTS, ENROLLMENTS}, ["student", "enrollment"]
        )
        assert [row.id for row in response.results] == [17]
        # One batch, and one suffix statement covering both empty matricule kinds.
        assert statements == 2


async def test_parent_phone_typed_alone_is_one_statement_without_names() -> None:
    async with _database() as (db, counter):
        await _seed_parents(db)
        response, statements = await _search(db, counter, "0700000000", {PARENTS}, ["parent"])
        assert [(row.type, row.label) for row in response.results] == [("parent", "Koné Mariam")]
        assert response.totals == {"parent": 1}
        assert statements == 1


async def test_digit_batch_with_parent_phone_adds_only_the_student_suffix() -> None:
    async with _database() as (db, counter):
        await _seed_parents(db)
        response, statements = await _search(
            db, counter, "0700000000", {STUDENTS, PARENTS}, ["student", "parent"]
        )
        assert [row.type for row in response.results] == ["parent"]
        # One batch, plus the student suffix because no student matched the prefix.
        assert statements == 2


async def test_namesake_outside_the_name_bound_is_still_returned_first() -> None:
    async with _database() as (db, _counter):
        await _seed(db, namesakes=40)
        # All 40 share the name, so the index-ordered branches stop at 32 by id.
        # The only current-year namesake (id 40) comes from the enrollment branch.
        for query in ("Koné", "Aminata Koné"):
            results = await search_students(db, query)
            assert results[0].id == 40, query
            assert results[0].subtitle == "6ème A · 2025-00040"


async def test_parent_phone_forms_reach_the_same_parent_only_with_permission() -> None:
    async with _database() as (db, _counter):
        await _seed_parents(db)
        for query in (
            "+225 07 00 00 00 00",
            "225 07 00 00 00 00",
            "00225 0700000000",
            "0700000000",
            "07 00 00 00 00",
            "+2250700000000",
        ):
            matched = await search_parents(db, query, phone_match=True)
            assert [row.id for row in matched] == [1], query
        for query in ("+225 01 02 03 04 05", "0102030405"):
            matched = await search_parents(db, query, phone_match=True)
            assert [row.id for row in matched] == [2], query
        assert await search_parents(db, "0700000000") == []
