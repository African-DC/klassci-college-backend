"""Spotlight review aggregate: permissions, unknown year and exact cohort."""

from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy.dialects import mysql

from app.repositories.enrollment_repository import count_current_review_enrollments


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
        assert response.json() == {"enrollment_review_count": None, "attendance_absent_count": 0}
        absences.assert_awaited_once()
        review.assert_not_awaited()
        permission.return_value.update({"enrollments:read", "enrollments:validate"})
        absences.return_value = 7
        review.return_value = 12
        response = client.get("/admin/search/suggestions")
        assert response.json() == {"enrollment_review_count": 12, "attendance_absent_count": 7}
        review.assert_awaited_once()
