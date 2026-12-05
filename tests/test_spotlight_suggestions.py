"""Spotlight review aggregate: permissions, unknown year and exact cohort."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import mysql

from app.repositories.enrollment_repository import count_current_review_enrollments
from app.repositories.grades_repository import count_current_pending_evaluations
from app.services.fee_category_ledger import count_current_unpaid_fee_lines

pytestmark = pytest.mark.usefixtures("spotlight_enabled")


def test_suggestions_require_both_permissions(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch(
            "app.routers.search.count_current_review_enrollments", new_callable=AsyncMock
        ) as count,
    ):
        for granted in (set(), {"enrollments:read"}, {"enrollments:validate"}):
            permission.return_value = granted
            response = client.get("/admin/search/suggestions")
            assert response.status_code == 403
        count.assert_not_awaited()
        permission.return_value = {"enrollments:read", "enrollments:validate"}
        for expected in (12, 0, None):
            count.return_value = expected
            response = client.get("/admin/search/suggestions")
            assert response.status_code == 200
            assert response.json() == {
                "enrollment_review_count": expected,
                "attendance_absent_count": None,
                "pending_evaluation_count": None,
                "unpaid_fee_line_count": None,
            }
            assert response.headers["Cache-Control"] == "private, no-store"


async def test_review_count_does_not_guess_current_year() -> None:
    for years in ([], [1, 2]):
        db = AsyncMock()
        year_result = MagicMock()
        year_result.scalars.return_value.all.return_value = years
        db.execute.return_value = year_result
        assert await count_current_review_enrollments(db) is None
        db.execute.assert_awaited_once()


async def test_review_count_reuses_cohort_and_excludes_archived_records() -> None:
    db = AsyncMock()
    year_result = MagicMock()
    year_result.scalars.return_value.all.return_value = [7]
    count_result = MagicMock()
    count_result.scalar_one.return_value = 13
    db.execute.side_effect = [year_result, count_result]
    assert await count_current_review_enrollments(db) == 13
    assert db.execute.await_count == 2
    stmt = db.execute.await_args_list[1].args[0]
    sql = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True})).lower()
    assert "count(enrollments.id)" in sql
    assert "enrollments.academic_year_id = 7" in sql
    assert "'prospect'" in sql and "'en_validation'" in sql
    assert "enrollments.archived_at is null" in sql
    assert "students.archived_at is null" in sql


def test_suggestions_resolve_each_aggregate_independently(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch(
            "app.routers.search.count_current_review_enrollments", new_callable=AsyncMock
        ) as review,
        patch("app.routers.search.count_class_absences", new_callable=AsyncMock) as absences,
    ):
        permission.return_value = {"attendance:read"}
        assert client.get("/admin/search/suggestions").status_code == 403
        absences.assert_not_awaited()
        review.assert_not_awaited()
        permission.return_value = {"attendance:read", "admin:students:read"}
        absences.return_value = 0
        response = client.get("/admin/search/suggestions")
        assert response.status_code == 200
        assert response.json() == {
            "enrollment_review_count": None,
            "attendance_absent_count": 0,
            "pending_evaluation_count": None,
            "unpaid_fee_line_count": None,
        }
        absences.assert_awaited_once()
        review.assert_not_awaited()
        permission.return_value.update({"enrollments:read", "enrollments:validate"})
        absences.return_value = 7
        review.return_value = 12
        response = client.get("/admin/search/suggestions")
        assert response.json() == {
            "enrollment_review_count": 12,
            "attendance_absent_count": 7,
            "pending_evaluation_count": None,
            "unpaid_fee_line_count": None,
        }
        review.assert_awaited_once()


def test_grade_suggestions_require_administrative_scope(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch(
            "app.routers.search.count_current_pending_evaluations", new_callable=AsyncMock
        ) as count,
    ):
        permission.return_value = {"grades:read", "grades:write"}
        assert client.get("/admin/search/suggestions").status_code == 403
        count.assert_not_awaited()
        permission.return_value.add("admin:students:read")
        for expected in (4, 0, None):
            count.return_value = expected
            response = client.get("/admin/search/suggestions")
            assert response.status_code == 200
            assert response.json() == {
                "enrollment_review_count": None,
                "attendance_absent_count": None,
                "pending_evaluation_count": expected,
                "unpaid_fee_line_count": None,
            }


async def test_pending_evaluations_unknown_year() -> None:
    for years in ([], [1, 2]):
        db = AsyncMock()
        year_result = MagicMock()
        year_result.scalars.return_value.all.return_value = years
        db.execute.return_value = year_result
        assert await count_current_pending_evaluations(db) is None
        db.execute.assert_awaited_once()


async def test_pending_evaluations_count_once_and_only_actionable_grades() -> None:
    db = AsyncMock()
    year_result = MagicMock()
    year_result.scalars.return_value.all.return_value = [7]
    count_result = MagicMock()
    count_result.scalar_one.return_value = 3
    db.execute.side_effect = [year_result, count_result]
    assert await count_current_pending_evaluations(db) == 3
    assert db.execute.await_count == 2
    stmt = db.execute.await_args_list[1].args[0]
    sql = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True})).lower()
    assert "count(evaluations.id)" in sql
    assert "evaluations.academic_year_id = 7" in sql
    assert "exists" in sql
    assert "grades.evaluation_id = evaluations.id" in sql
    assert "'pending'" in sql and "'retake_allowed'" in sql
    assert "'absent'" not in sql and "'entered'" not in sql
    assert "students.archived_at is null" in sql


def test_finance_suggestions_require_consolidated_read(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch("app.routers.search.count_current_unpaid_fee_lines", new_callable=AsyncMock) as count,
    ):
        for granted in ({"payments:read"}, {"payments:read:all"}):
            permission.return_value = granted
            assert client.get("/admin/search/suggestions").status_code == 403
        count.assert_not_awaited()
        permission.return_value = {"payments:read", "payments:read:all"}
        for expected in (2, 0, None):
            count.return_value = expected
            response = client.get("/admin/search/suggestions")
            assert response.status_code == 200
            assert response.headers["Cache-Control"] == "private, no-store"
            assert response.json() == {
                "enrollment_review_count": None,
                "attendance_absent_count": None,
                "pending_evaluation_count": None,
                "unpaid_fee_line_count": expected,
            }


async def test_unpaid_fee_lines_unknown_year() -> None:
    for years in ([], [1, 2]):
        db = AsyncMock()
        year_result = MagicMock()
        year_result.scalars.return_value.all.return_value = years
        db.execute.return_value = year_result
        assert await count_current_unpaid_fee_lines(db) is None
        db.execute.assert_awaited_once()


async def test_unpaid_fee_lines_reuse_ledger_bucket() -> None:
    db = AsyncMock()
    year_result = MagicMock()
    year_result.scalars.return_value.all.return_value = [7]
    count_result = MagicMock()
    count_result.scalar_one.return_value = 2
    db.execute.side_effect = [year_result, count_result]
    assert await count_current_unpaid_fee_lines(db) == 2
    assert db.execute.await_count == 2
    stmt = db.execute.await_args_list[1].args[0]
    sql = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "count(enrollment_fees.id)" in sql.lower()
    assert "enrollments.academic_year_id = 7" in sql
    assert "enrollments.status NOT IN" in sql
    assert "enrollment_fees.status IN ('pending', 'partial')" in sql


async def test_resolved_year_avoids_repeat_reads() -> None:
    for count in (
        count_current_review_enrollments,
        count_current_pending_evaluations,
        count_current_unpaid_fee_lines,
    ):
        db = AsyncMock()
        result = MagicMock()
        result.scalar_one.return_value = 7
        db.execute.return_value = result
        assert await count(db, academic_year_id=42) == 7
        db.execute.assert_awaited_once()
        stmt = db.execute.await_args.args[0]
        sql = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
        assert "academic_year_id = 42" in sql


def test_suggestions_share_only_one_current_year_read(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch("app.routers.search._unique_current_year_id", new_callable=AsyncMock) as year,
        patch(
            "app.routers.search.count_current_review_enrollments", new_callable=AsyncMock
        ) as review,
        patch(
            "app.routers.search.count_current_pending_evaluations", new_callable=AsyncMock
        ) as grades,
        patch(
            "app.routers.search.count_current_unpaid_fee_lines", new_callable=AsyncMock
        ) as finance,
        patch("app.routers.search.count_class_absences", new_callable=AsyncMock) as absences,
    ):
        permission.return_value = {
            "enrollments:read",
            "enrollments:validate",
            "grades:read",
            "grades:write",
            "admin:students:read",
            "attendance:read",
            "payments:read",
            "payments:read:all",
        }
        year.return_value = 42
        review.return_value = 1
        grades.return_value = 2
        finance.return_value = 3
        absences.return_value = 4
        response = client.get("/admin/search/suggestions")
        assert response.status_code == 200
        assert response.json() == {
            "enrollment_review_count": 1,
            "attendance_absent_count": 4,
            "pending_evaluation_count": 2,
            "unpaid_fee_line_count": 3,
        }
        year.assert_awaited_once()
        for count in (review, grades, finance):
            count.assert_awaited_once()
            assert count.await_args.kwargs == {"academic_year_id": 42}
            count.reset_mock()
        year.reset_mock()
        year.return_value = None
        response = client.get("/admin/search/suggestions")
        assert response.status_code == 200
        assert response.json() == {
            "enrollment_review_count": None,
            "attendance_absent_count": 4,
            "pending_evaluation_count": None,
            "unpaid_fee_line_count": None,
        }
        year.assert_awaited_once()
        for count in (review, grades, finance):
            count.assert_not_awaited()
