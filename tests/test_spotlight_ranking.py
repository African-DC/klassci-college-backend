"""Real SQL regression cases on synthetic, isolated SQLite data."""

from datetime import datetime

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.models.user import Student
from app.repositories.search_repository import search_students
from app.services.search_ranking import candidate_anchors, name_score


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("N’Guessan", 98),
        ("Marie Nguessan", 100),
        ("Nguess", 95),
    ],
)
def test_exact_and_prefix_scores(query: str, expected: int) -> None:
    assert name_score(query, "Marie", "N’GUESSAN") == expected


def test_fuzzy_anchors_are_small_and_never_identifiers() -> None:
    assert candidate_anchors("Kouasi", compact_keys=True) == ("ko",)
    assert candidate_anchors("KL-2026-042", compact_keys=True) == ()
    assert candidate_anchors("Yao", compact_keys=True) == ()
    assert len(candidate_anchors("Alpha Bravo Charlie Delta Echo", compact_keys=True)) == 4


async def test_real_search_handles_typo_exact_id_and_archive() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            db.add_all(
                [
                    Student(
                        id=1, first_name="Marie", last_name="KOUASSI", enrollment_number="SP01"
                    ),
                    Student(id=2, first_name="Jean", last_name="KOUASSI", enrollment_number="SP02"),
                    Student(
                        id=3,
                        first_name="Marie",
                        last_name="KOUASI",
                        enrollment_number="SP03",
                        archived_at=datetime(2026, 1, 1),
                    ),
                    Student(id=4, first_name="Kouassi", last_name="YAO", enrollment_number="SP04"),
                ]
            )
            await db.commit()
            exact = await search_students(db, "SP02")
            assert [row.id for row in exact] == [2]
            typo = await search_students(db, "Kouasi")
            assert 1 in {row.id for row in typo}
            assert 3 not in {row.id for row in typo}
            assert len(typo) <= 4
            full = await search_students(db, "Marie Kouassi")
            assert full[0].id == 1
            assert await search_students(db, "Zzzzz") == []
    finally:
        await engine.dispose()


async def test_common_prefix_does_not_crowd_out_exact_names_or_matricule() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            db.add_all(
                [
                    Student(
                        id=i,
                        first_name="Marie",
                        last_name=f"Kouame{i:03d}",
                        enrollment_number=f"TEST{i:03d}",
                    )
                    for i in range(1, 81)
                ]
                + [
                    Student(id=101, first_name="Jean", last_name="Kouamé"),
                    Student(id=102, first_name="Kouamé", last_name="Yao"),
                    Student(id=103, first_name="Kouamé", last_name="Kouamé"),
                    Student(
                        id=104, first_name="Paul", last_name="Zadi", enrollment_number="KOUAME"
                    ),
                    Student(
                        id=105,
                        first_name="A",
                        last_name="Kouamé",
                        archived_at=datetime(2026, 1, 1),
                    ),
                ]
            )
            await db.commit()
            matches = await search_students(db, "kouamé")
            assert matches[0].id in (101, 103, 102)
            assert {row.id for row in matches[:3]} == {101, 102, 103}
            assert len({row.id for row in matches}) == len(matches) == 4
            exact = await search_students(db, "KOUAME")
            assert exact[0].id == 104
            assert {row.id for row in exact[1:]} == {101, 102, 103}
    finally:
        await engine.dispose()
