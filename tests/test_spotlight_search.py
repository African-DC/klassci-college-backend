"""Spotlight contract, indexed prefix and per-provider authorization."""

from unittest.mock import AsyncMock, patch

from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy.dialects import mysql

from app.models.user import Parent, TeacherProfile
from app.repositories.search_repository import (
    enrollment_statement,
    person_statement,
    prefix,
    student_statement,
)
from app.routers.search import search
from app.schemas.search import SearchRequest, SearchResult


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
    ):
        classes.return_value = [SearchResult(type="class", id=1, label="6ème A")]
        result = await search(
            response,
            data=SearchRequest(q="6ème"),
            _=None,
            students_allowed=False,
            classes_allowed=True,
            teachers_allowed=False,
            parents_allowed=False,
            enrollments_allowed=False,
            db=db,
        )
        students.assert_not_awaited()
        classes.assert_awaited_once_with(db, "6ème")
        assert [item.type for item in result.results] == ["class"]
        assert response.headers["Cache-Control"] == "private, no-store"


async def test_blank_or_wildcard_queries_do_not_hit_database() -> None:
    db = AsyncMock()
    for query in ("  ", "%%", "__"):
        result = await search(
            Response(),
            data=SearchRequest(q=query),
            _=None,
            students_allowed=True,
            classes_allowed=True,
            teachers_allowed=False,
            parents_allowed=False,
            enrollments_allowed=False,
            db=db,
        )
        assert result.results == []
    db.execute.assert_not_awaited()


def test_http_rejects_missing_permissions(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permission", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_students", new_callable=AsyncMock) as students,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
    ):
        permission.return_value = False
        response = client.post("/admin/search", json={"q": "Kouassi"})
        assert response.status_code == 403
        students.assert_not_awaited()
        classes.assert_not_awaited()


def test_http_returns_only_allowed_category(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permission", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_students", new_callable=AsyncMock) as students,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
    ):
        permission.side_effect = lambda user, db, slug: slug == "admin:classes:read"
        classes.return_value = [SearchResult(type="class", id=1, label="6ème A")]
        response = client.post("/admin/search", json={"q": "6ème"})
        assert response.status_code == 200
        assert response.json() == {
            "results": [{"type": "class", "id": 1, "label": "6ème A", "subtitle": None}]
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
        patch("app.core.dependencies.resolve_permission", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_students", new_callable=AsyncMock) as students,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
        patch("app.routers.search.search_teachers", new_callable=AsyncMock) as teachers,
        patch("app.routers.search.search_parents", new_callable=AsyncMock) as parents,
        patch("app.routers.search.search_enrollments", new_callable=AsyncMock) as enrollments,
    ):
        permission.side_effect = lambda user, db, slug: slug == "admin:teachers:read"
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
        patch("app.core.dependencies.resolve_permission", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_students", new_callable=AsyncMock) as students,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
        patch("app.routers.search.search_teachers", new_callable=AsyncMock) as teachers,
        patch("app.routers.search.search_parents", new_callable=AsyncMock) as parents,
        patch("app.routers.search.search_enrollments", new_callable=AsyncMock) as enrollments,
    ):
        permission.return_value = True
        classes.return_value = [SearchResult(type="class", id=1, label="6ème A")]
        response = client.post("/admin/search", json={"q": "6e A", "types": ["class"]})
        assert response.status_code == 200
        assert [row["type"] for row in response.json()["results"]] == ["class"]
        classes.assert_awaited_once()
        for unrequested in (students, teachers, parents, enrollments):
            unrequested.assert_not_awaited()


def test_requested_type_cannot_grant_permission(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permission", new_callable=AsyncMock) as permission,
        patch("app.routers.search.search_students", new_callable=AsyncMock) as students,
        patch("app.routers.search.search_classes", new_callable=AsyncMock) as classes,
    ):
        permission.side_effect = lambda user, db, slug: slug == "admin:students:read"
        response = client.post("/admin/search", json={"q": "6e A", "types": ["class"]})
        assert response.status_code == 200
        assert response.json() == {"results": []}
        students.assert_not_awaited()
        classes.assert_not_awaited()
        for types in ([], ["payment"], ["class"] * 6):
            response = client.post("/admin/search", json={"q": "6e A", "types": types})
            assert response.status_code == 422
