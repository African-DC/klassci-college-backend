"""Filtered attendance history for the Spotlight daily absence shortcut."""

from datetime import date
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from sqlalchemy.dialects import mysql

from app.repositories.attendance_repository import class_history_statement
from app.schemas.attendance import AttendanceHistoryResponse


def test_history_query_filters_class_status_and_session_date() -> None:
    stmt = class_history_statement(
        class_id=7, status="absent", date_from=date(2026, 12, 3), date_to=date(2026, 12, 3)
    )
    sql = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "attendance_contexts.entity_type = 'class'" in sql
    assert "attendance_contexts.context_id = 7" in sql
    assert "attendance_records.status = 'absent'" in sql
    assert "attendance_contexts.date >= '2026-12-03'" in sql
    assert "attendance_contexts.date <= '2026-12-03'" in sql
    assert "students.archived_at IS NULL" in sql


def test_history_route_permission_and_pagination(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permission", new_callable=AsyncMock) as permission,
        patch(
            "app.routers.attendance.attendance_service.get_class_history",
            new_callable=AsyncMock,
        ) as history,
    ):
        permission.return_value = False
        assert client.get("/attendance/history").status_code == 403
        history.assert_not_awaited()
        permission.return_value = True
        history.return_value = AttendanceHistoryResponse(items=[], total=0, page=2, size=10)
        response = client.get(
            "/attendance/history?class_id=7&status=absent&date_from=2026-12-03"
            "&date_to=2026-12-03&page=2&size=10"
        )
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "private, no-store"
        assert response.json() == {"items": [], "total": 0, "page": 2, "size": 10}
        assert history.await_args.kwargs["class_id"] == 7
        assert history.await_args.kwargs["status"] == "absent"
        assert history.await_args.kwargs["date_from"] == date(2026, 12, 3)
        assert history.await_args.kwargs["page"] == 2
        assert client.get("/attendance/history?size=101").status_code == 422
