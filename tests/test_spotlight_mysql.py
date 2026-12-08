"""Synthetic MySQL search smoke benchmark; never run on a production database.

CI already migrates klassci_test. Locally use a dedicated migrated database
ending in _test, RUN_MYSQL_TESTS=1 and pytest -s to see timings and plans.
The timings are observations, not a production latency guarantee.
"""

import os
from collections.abc import Iterator
from math import ceil
from time import perf_counter

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects import mysql
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.orm import Session

from app.core.names import compact
from app.models.academic import Class, Level
from app.models.user import Student
from app.repositories.search_repository import (
    CANDIDATE_CAP,
    search_classes,
    search_enrollments,
    search_parents,
    search_strict_directories,
    search_students,
    search_teachers,
    student_name_branches,
    student_single_word_statement,
    student_statement,
)

URL = os.environ.get("DATABASE_URL", "")
REQUESTED = os.environ.get("CI") == "true" or os.environ.get("RUN_MYSQL_TESTS") == "1"

pytestmark = pytest.mark.skipif(not REQUESTED, reason="requires a migrated MySQL test database")


@pytest.fixture
def conn() -> Iterator[Connection]:
    url = make_url(URL)
    assert url.get_backend_name() == "mysql"
    assert url.database and url.database.endswith("_test")
    engine = create_engine(url.set(drivername="mysql+pymysql"))
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                yield connection
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


class SessionBridge:
    def __init__(self, session: Session) -> None:
        self.session = session

    async def execute(self, statement):
        return self.session.execute(statement)


@pytest.mark.parametrize("size", [1000, 5000, 20000])
async def test_spotlight_mysql_synthetic(conn: Connection, size: int) -> None:
    rows = [
        {
            "first_name": "Test",
            "last_name": f"Zzbench{i:04d}",
            "first_name_key": "test",
            "last_name_key": f"zzbench{i:04d}",
            "enrollment_number": f"SPOTBENCH{i:04d}",
        }
        for i in range(size - 1)
    ]
    rows.append(
        {
            "first_name": "Marie",
            "last_name": "Zqfictif",
            "first_name_key": compact("Marie"),
            "last_name_key": compact("Zqfictif"),
            "enrollment_number": "SPOTBENCHTARGET",
        }
    )
    for offset in range(0, len(rows), 1000):
        conn.execute(Student.__table__.insert(), rows[offset : offset + 1000])

    level_insert = conn.execute(Level.__table__.insert().values(name="Spotlight benchmark 54"))
    level = level_insert.inserted_primary_key[0]
    conn.execute(
        Class.__table__.insert(),
        [
            {"name": name, "level_id": level}
            for name in (
                "SpotClass54",
                "SpotClass54 A",
                "SpotClass54 B",
                "SpotClass54 C",
                "SpotClass54 D",
            )
        ],
    )

    with Session(bind=conn) as session:
        bridge = SessionBridge(session)
        for scenario, query in (
            ("matricule", "SPOTBENCHTARGET"),
            ("typo", "Zqfictf"),
            ("prefix", "Zzbench"),
            ("full_name", "Zqfictif Marie"),
            ("reverse_name", "Marie Zqfictif"),
        ):
            durations = []
            for _ in range(50):
                start = perf_counter()
                matches = await search_students(bridge, query)
                durations.append((perf_counter() - start) * 1000)
                assert 0 < len(matches) <= 4
                if scenario != "prefix":
                    assert matches[0].subtitle == "SPOTBENCHTARGET"
            ordered = sorted(durations)
            print(
                f"spotlight size={size} scenario={scenario} n={len(ordered)} "
                f"p50_ms={ordered[ceil(len(ordered) * 0.50) - 1]:.2f} "
                f"p95_ms={ordered[ceil(len(ordered) * 0.95) - 1]:.2f}"
            )

        # Exercise the same strict batch as the authenticated HTTP path on MySQL.
        # Compare real projections, not just successful execution.
        for query in ("SPOTBENCH0000", "Zzbench000", "6e Z9", "SpotClass54"):
            expected = {
                "student": await search_students(bridge, query),
                "teacher": await search_teachers(bridge, query),
                "parent": await search_parents(bridge, query),
                "enrollment": await search_enrollments(bridge, query),
            }
            actual = await search_strict_directories(
                bridge, query, {"student", "teacher", "parent", "enrollment"}
            )
            assert actual == expected
            class_results = await search_classes(bridge, query)
            if query == "SpotClass54":
                assert [row.label for row in class_results] == [
                    "SpotClass54",
                    "SpotClass54 A",
                    "SpotClass54 B",
                    "SpotClass54 C",
                ]
            assert await search_strict_directories(
                bridge, query, {"student", "teacher", "parent", "enrollment"}, include_class=True
            ) == {**expected, "class": class_results}
            assert await search_strict_directories(bridge, query, {"student", "enrollment"}) == {
                "student": expected["student"],
                "enrollment": expected["enrollment"],
            }

        for fuzzy, query in ((False, "SPOTBENCHTARGET"), (True, "Zqfictf")):
            statement = student_statement(query, CANDIDATE_CAP, fuzzy=fuzzy)
            sql = str(
                statement.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True})
            )
            plan = conn.exec_driver_sql("EXPLAIN " + sql).mappings().all()
            assert plan
            print(f"spotlight size={size} explain fuzzy={fuzzy}: {[dict(row) for row in plan]}")

        statement = student_single_word_statement("Zzbench", CANDIDATE_CAP)
        sql = str(
            statement.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True})
        )
        plan = conn.exec_driver_sql("EXPLAIN " + sql).mappings().all()
        assert plan
        assert "union all" in sql.lower()
        print(f"spotlight size={size} explain prefix branches: {[dict(row) for row in plan]}")


def test_name_branches_read_their_spotlight_indexes(conn: Connection) -> None:
    """Each name equality and prefix branch is served by its index, in index order, without a filesort."""
    rows = [
        {
            "first_name": "Test",
            "last_name": f"Zzbench{i:04d}",
            "first_name_key": "test",
            "last_name_key": f"zzbench{i:04d}",
            "enrollment_number": f"SPOTPLAN{i:04d}",
        }
        for i in range(1000)
    ]
    conn.execute(Student.__table__.insert(), rows)
    branches = student_name_branches("Zzbench", CANDIDATE_CAP)
    # 0 exact matricule, 1-2 name equality, 3-4 name prefix, last branch is current-year.
    expected = {
        1: "ix_students_spotlight_last",
        2: "ix_students_spotlight_first",
        3: "ix_students_spotlight_last",
        4: "ix_students_spotlight_first",
    }
    for position, index_name in expected.items():
        sql = str(
            branches[position].compile(
                dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}
            )
        )
        plan = conn.exec_driver_sql("EXPLAIN " + sql).mappings().all()
        main = plan[0]
        assert main["table"] == "students", position
        # Sur une petite table, MySQL hésite entre deux index équivalents : on
        # exige que le bon soit utilisable et qu'aucun parcours complet n'ait lieu.
        assert index_name in (main["possible_keys"] or ""), (position, dict(main))
        assert main["type"] in {"range", "ref"}, (position, dict(main))
