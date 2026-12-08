"""Spotlight contract, indexed prefix and per-provider authorization."""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy.dialects import mysql

from app.core.dependencies import TokenData, resolve_permissions
from app.models.user import Parent, TeacherProfile
from app.repositories.search_repository import (
    enrollment_statement,
    person_statement,
    prefix,
    student_statement,
)
from app.routers.search import search
from app.schemas.search import SearchRequest, SearchResult
from app.services.spotlight_timing import SpotlightTiming

pytestmark = pytest.mark.usefixtures("spotlight_enabled")


@pytest.fixture(autouse=True)
def no_totals_query():
    """Routing tests use mocked providers; totals are covered on real SQL elsewhere."""
    with patch("app.routers.search.count_totals", new_callable=AsyncMock, return_value={}):
        yield


def test_literal_prefix() -> None:
    assert prefix("a%_!") == "a!%!_!!%"


def test_query_uses_stored_keys_and_bounded_projection() -> None:
    sql = str(
        student_statement("N’Guessan Marie", 10).compile(
            dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}
        )
    ).lower()
    assert "last_name_key like" in sql
    assert "first_name_key like" in sql
    assert "archived_at is null" in sql
    assert "limit 10" in sql
    assert "birth_date" not in sql
    assert "count(" not in sql
    assert "lower(" not in sql


async def test_only_authorized_provider_is_called() -> None:
    db = AsyncMock()
    response = Response()
    with (
        patch("app.routers.search.search_students", new_callable=AsyncMock) as students,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
    ):
        permission.return_value = {"admin:classes:read"}
        classes.return_value = [SearchResult(type="class", id=1, label="6ème A")]
        result = await search(
            response,
            data=SearchRequest(q="6ème"),
            current_user=TokenData(1, "local", "test@example.test"),
            db=db,
        )
        students.assert_not_awaited()
        classes.assert_awaited_once_with(db, "6ème")
        assert [item.type for item in result.results] == ["class"]
        assert response.headers["Cache-Control"] == "private, no-store"


async def test_blank_or_wildcard_queries_do_not_hit_database() -> None:
    db = AsyncMock()
    with patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission:
        permission.return_value = {"admin:students:read"}
        for query in ("  ", "%%", "__"):
            result = await search(
                Response(),
                data=SearchRequest(q=query),
                current_user=TokenData(1, "local", "test@example.test"),
                db=db,
            )
            assert result.results == []
    db.execute.assert_not_awaited()


def test_http_rejects_missing_permissions(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_students", new_callable=AsyncMock) as students,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
    ):
        permission.return_value = set()
        response = client.post("/admin/search", json={"q": "Kouassi"})
        assert response.status_code == 403
        students.assert_not_awaited()
        classes.assert_not_awaited()


def test_http_returns_only_allowed_category(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_students", new_callable=AsyncMock) as students,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
    ):
        permission.return_value = {"admin:classes:read"}
        classes.return_value = [SearchResult(type="class", id=1, label="6ème A")]
        response = client.post("/admin/search", json={"q": "6ème"})
        assert response.status_code == 200
        assert response.json() == {
            "results": [{"type": "class", "id": 1, "label": "6ème A", "subtitle": None}],
            "totals": {},
        }
        students.assert_not_awaited()
        assert response.headers["Cache-Control"] == "private, no-store"


def test_new_queries_project_only_authorized_directory_fields() -> None:
    for model in (TeacherProfile, Parent):
        sql = str(
            person_statement(model, "Kouassi Jean").compile(
                dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}
            )
        ).lower()
        assert "archived_at is null" in sql
        assert "limit 32" in sql
        assert "phone" not in sql
        assert "email" not in sql
    sql = str(
        enrollment_statement("Kouassi").compile(
            dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}
        )
    ).lower()
    assert "students.archived_at is null" in sql
    assert "enrollments.archived_at is null" in sql
    assert "academic_years.is_current" in sql
    assert "limit 32" in sql
    assert "payments" not in sql


def test_http_teacher_permission_does_not_unlock_other_providers(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_students", new_callable=AsyncMock) as students,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
        patch("app.routers.search.search_teachers", new_callable=AsyncMock) as teachers,
        patch("app.routers.search.search_parents", new_callable=AsyncMock) as parents,
        patch("app.routers.search.search_enrollments", new_callable=AsyncMock) as enrollments,
    ):
        permission.return_value = {"admin:teachers:read"}
        teachers.return_value = [SearchResult(type="teacher", id=1, label="Kouassi Jean")]
        response = client.post("/admin/search", json={"q": "Kouassi"})
        assert response.status_code == 200
        assert [row["type"] for row in response.json()["results"]] == ["teacher"]
        for denied in (students, classes, parents, enrollments):
            denied.assert_not_awaited()


def test_fuzzy_candidates_are_prefix_only_and_capped() -> None:
    sql = str(
        student_statement("Kouasi", 32, fuzzy=True).compile(
            dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}
        )
    ).lower()
    assert "like 'ko%" in sql
    assert "like '%%" not in sql
    assert "limit 32" in sql


def test_class_only_search_skips_unrequested_providers(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_students", new_callable=AsyncMock) as students,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
        patch("app.routers.search.search_teachers", new_callable=AsyncMock) as teachers,
        patch("app.routers.search.search_parents", new_callable=AsyncMock) as parents,
        patch("app.routers.search.search_enrollments", new_callable=AsyncMock) as enrollments,
    ):
        permission.return_value = {
            "admin:students:read",
            "admin:classes:read",
            "admin:teachers:read",
            "admin:parents:read",
            "enrollments:read",
        }
        classes.return_value = [SearchResult(type="class", id=1, label="6ème A")]
        response = client.post("/admin/search", json={"q": "6e A", "types": ["class"]})
        assert response.status_code == 200
        assert [row["type"] for row in response.json()["results"]] == ["class"]
        classes.assert_awaited_once()
        permission.assert_awaited_once()
        for unrequested in (students, teachers, parents, enrollments):
            unrequested.assert_not_awaited()


def test_requested_type_cannot_grant_permission(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_students", new_callable=AsyncMock) as students,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
    ):
        permission.return_value = {"admin:students:read"}
        response = client.post("/admin/search", json={"q": "6e A", "types": ["class"]})
        assert response.status_code == 200
        assert response.json() == {"results": [], "totals": {}}
        students.assert_not_awaited()
        classes.assert_not_awaited()
        for types in ([], ["payment"], ["class"] * 6):
            response = client.post("/admin/search", json={"q": "6e A", "types": types})
            assert response.status_code == 422


async def test_bulk_permissions_use_one_fresh_read_and_intersect_slugs() -> None:
    db = AsyncMock()
    user = TokenData(1, "local", "test@example.test")
    slugs = ("admin:students:read", "admin:classes:read")
    with patch(
        "app.repositories.permission_repository.list_user_permissions", new_callable=AsyncMock
    ) as permissions:
        permissions.side_effect = [
            ["admin:students:read", "payments:read"],
            ["admin:classes:read"],
        ]
        assert await resolve_permissions(user, db, slugs) == {"admin:students:read"}
        permissions.assert_awaited_once_with(db, 1, slugs=slugs)
        assert await resolve_permissions(user, db, slugs) == {"admin:classes:read"}
        assert permissions.await_count == 2


async def test_bulk_pat_permissions_do_not_inherit_owner_permissions() -> None:
    db = AsyncMock()
    user = TokenData(
        1, "local", "test@example.test", auth_method="pat", pat_scopes=["admin:classes:read"]
    )
    with patch(
        "app.repositories.permission_repository.list_user_permissions", new_callable=AsyncMock
    ) as permissions:
        granted = await resolve_permissions(user, db, ("admin:classes:read", "admin:students:read"))
        assert granted == {"admin:classes:read"}
        permissions.assert_not_awaited()


async def test_digit_batch_receives_only_authorized_requested_directories() -> None:
    db = AsyncMock()
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_strict_directories", new_callable=AsyncMock) as batch,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
    ):
        permission.return_value = {
            "admin:students:read",
            "admin:classes:read",
            "admin:teachers:read",
            "enrollments:read",
        }
        batch.return_value = {
            "student": [SearchResult(type="student", id=1, label="Test")],
            "enrollment": [SearchResult(type="enrollment", id=1, label="Test")],
            "class": [SearchResult(type="class", id=1, label="6e A")],
        }
        result = await search(
            Response(),
            data=SearchRequest(q="6e A", types=["student", "class", "parent", "enrollment"]),
            current_user=TokenData(1, "local", "test@example.test"),
            db=db,
        )
        batch.assert_awaited_once_with(
            db, "6e A", {"student", "enrollment"}, include_class=True, parent_phone=False
        )
        classes.assert_not_awaited()
        assert [row.type for row in result.results] == ["student", "class", "enrollment"]


def test_spotlight_timing_is_test_only_and_opt_in() -> None:
    for environment, enabled in (("production", True), ("test", False), ("test", True)):
        response = Response()
        with (
            patch("app.services.spotlight_timing.settings.APP_ENV", environment),
            patch("app.services.spotlight_timing.settings.SPOTLIGHT_TIMING_ENABLED", enabled),
        ):
            timing = SpotlightTiming(response, auth_ms=12.34, tenant_gate_ms=5.67)
            timing.mark("permissions")
            timing.mark("directories")
            timing.finish()
        if environment == "test" and enabled:
            assert response.headers["X-Spotlight-Worker"].isdigit()
            header = response.headers["Server-Timing"]
            assert "auth;dur=12.34" in header
            assert "tenant_gate;dur=5.67" in header
            assert [entry.split(";dur=", 1)[0].strip() for entry in header.split(",")] == [
                "auth",
                "tenant_gate",
                "permissions",
                "directories",
                "handler",
            ]
            assert ", directories;dur=" in header
            assert ", handler;dur=" in header
        else:
            assert "Server-Timing" not in response.headers
            assert "X-Spotlight-Worker" not in response.headers


def test_events_require_timetable_permission(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_events", new_callable=AsyncMock) as events,
    ):
        permission.return_value = {"admin:students:read"}
        denied = client.post("/admin/search", json={"q": "événement Récréation"})
        assert denied.status_code == 403
        events.assert_not_awaited()
        permission.return_value = {"timetable:read"}
        events.return_value = [SearchResult(type="event", id=1, label="Récréation")]
        allowed = client.post("/admin/search", json={"q": "événement Récréation"})
        assert allowed.status_code == 200
        assert allowed.headers["Cache-Control"] == "private, no-store"
        events.assert_awaited_once()
        assert allowed.json()["results"][0]["type"] == "event"


async def test_bounded_permissions_are_filtered_in_sql() -> None:
    from app.repositories.permission_repository import list_user_permissions

    db = AsyncMock()
    result = await list_user_permissions(db, 1, slugs=())
    assert result == []
    db.execute.assert_not_awaited()
    # Inspect the exact statement rather than only the Python intersection.
    from unittest.mock import MagicMock

    db.execute.return_value = MagicMock()
    db.execute.return_value.all.return_value = [("timetable:read",)]
    assert await list_user_permissions(db, 1, slugs=("timetable:read",)) == ["timetable:read"]
    stmt = db.execute.await_args.args[0]
    sql = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "permissions.slug IN ('timetable:read')" in sql


async def test_digit_batch_excludes_ungranted_class_provider() -> None:
    db = AsyncMock()
    with (
        patch("app.core.dependencies.resolve_permissions", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_strict_directories", new_callable=AsyncMock) as batch,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
    ):
        permission.return_value = {"admin:students:read", "enrollments:read"}
        batch.return_value = {}
        await search(
            Response(),
            data=SearchRequest(q="6e A", types=["student", "enrollment", "class"]),
            current_user=TokenData(1, "local", "test@example.test"),
            db=db,
        )
        batch.assert_awaited_once_with(
            db, "6e A", {"student", "enrollment"}, include_class=False, parent_phone=False
        )
        classes.assert_not_awaited()


async def test_batch_nested_timing_preserves_results_and_single_read() -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from app.repositories.search_repository import search_strict_directories

    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.all.return_value = [
        SimpleNamespace(
            kind="student",
            id=1,
            first_name="Test",
            last_name="Fictif",
            enrollment_number="T123",
            class_name=None,
            year_name=None,
            current_year=0,
        ),
        SimpleNamespace(kind="class", id=2, class_name="T123", class_position=1),
    ]
    phases: list[tuple[str, float]] = []

    def record(name: str, duration: float) -> None:
        phases.append((name, duration))

    expected = await search_strict_directories(db, "T123", {"student"}, include_class=True)
    db.execute.reset_mock()
    actual = await search_strict_directories(
        db, "T123", {"student"}, include_class=True, record=record
    )
    assert actual == expected
    db.execute.assert_awaited_once()
    assert [name for name, _ in phases] == ["directory_build", "directory_sql", "directory_rank"]
    assert all(duration >= 0 for _, duration in phases)


def test_nested_timing_does_not_move_outer_boundary() -> None:
    response = Response()
    with (
        patch("app.services.spotlight_timing.settings.APP_ENV", "test"),
        patch("app.services.spotlight_timing.settings.SPOTLIGHT_TIMING_ENABLED", True),
        patch("app.services.spotlight_timing.perf_counter", side_effect=[0.0, 0.01, 0.04, 0.05]),
    ):
        timing = SpotlightTiming(response)
        timing.mark("permissions")
        timing.record("directory_sql", 20.0)
        timing.mark("directories")
        timing.finish()
    assert response.headers["Server-Timing"] == (
        "permissions;dur=10.00, directory_sql;dur=20.00, directories;dur=30.00, handler;dur=50.00"
    )
