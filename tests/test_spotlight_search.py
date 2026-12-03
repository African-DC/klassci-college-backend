"""Spotlight contract, indexed prefix and per-provider authorization."""

from unittest.mock import AsyncMock, patch

from fastapi import Response
from sqlalchemy.dialects import mysql

from app.repositories.search_repository import prefix, student_statement
from app.routers.search import search
from app.schemas.search import SearchResult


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
            response, q="6ème", _=None, students_allowed=False, classes_allowed=True, db=db
        )
        students.assert_not_awaited()
        classes.assert_awaited_once_with(db, "6ème")
        assert [item.type for item in result.results] == ["class"]
        assert response.headers["Cache-Control"] == "private, no-store"


async def test_blank_or_wildcard_queries_do_not_hit_database() -> None:
    db = AsyncMock()
    for query in ("  ", "%%", "__"):
        result = await search(
            Response(), q=query, _=None, students_allowed=True, classes_allowed=True, db=db
        )
        assert result.results == []
    db.execute.assert_not_awaited()
