"""Synthetic MySQL search smoke benchmark; never run on a production database.

CI already migrates klassci_test. Locally use a dedicated migrated database
ending in _test, RUN_MYSQL_TESTS=1 and pytest -s to see timings and plans.
The timings are observations, not a production latency guarantee.
"""

import os
from collections.abc import Iterator
from time import perf_counter

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects import mysql
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.orm import Session

from app.core.names import compact
from app.models.user import Student
from app.repositories.search_repository import CANDIDATE_CAP, search_students, student_statement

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


async def test_spotlight_mysql_synthetic_1000(conn: Connection) -> None:
    rows = [
        {
            "first_name": "Test",
            "last_name": f"Zzbench{i:04d}",
            "first_name_key": "test",
            "last_name_key": f"zzbench{i:04d}",
            "enrollment_number": f"SPOTBENCH{i:04d}",
        }
        for i in range(999)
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
    conn.execute(Student.__table__.insert(), rows)

    with Session(bind=conn) as session:
        bridge = SessionBridge(session)
        for query in ("SPOTBENCHTARGET", "Zqfictf", "Zzbench"):
            durations = []
            for _ in range(20):
                start = perf_counter()
                matches = await search_students(bridge, query)
                durations.append((perf_counter() - start) * 1000)
                assert 0 < len(matches) <= 4
                if query != "Zzbench":
                    assert matches[0].subtitle == "SPOTBENCHTARGET"
            ordered = sorted(durations)
            print(f"spotlight {query}: p50={ordered[9]:.2f}ms p95={ordered[18]:.2f}ms")

        for fuzzy, query in ((False, "SPOTBENCHTARGET"), (True, "Zqfictf")):
            statement = student_statement(query, CANDIDATE_CAP, fuzzy=fuzzy)
            sql = str(
                statement.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True})
            )
            plan = conn.exec_driver_sql("EXPLAIN " + sql).mappings().all()
            assert plan
            print(f"spotlight explain fuzzy={fuzzy}: {[dict(row) for row in plan]}")
