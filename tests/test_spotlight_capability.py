"""Read-only tenant capability, not an authorization bypass."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import Response
from sqlalchemy.dialects import mysql

from app.core.dependencies import TokenData
from app.models.academic import SchoolSettings
from app.routers.auth import my_spotlight_capability
from app.services._school_settings_helper import _PDF_EXCLUDE


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([], False),
        ([False], False),
        ([True], True),
        ([True, True], False),
        ([True, False], False),
    ],
)
async def test_capability_is_read_only_and_fails_closed(values, expected) -> None:
    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = values
    db.execute.return_value = result
    response = Response()
    actual = await my_spotlight_capability(
        response, TokenData(1, "school-a", "test@example.test"), db
    )
    assert actual.remote_enabled is expected
    assert response.headers["Cache-Control"] == "private, no-store"
    db.execute.assert_awaited_once()
    db.commit.assert_not_awaited()
    stmt = db.execute.await_args.args[0]
    sql = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "school_settings.spotlight_remote_enabled" in sql
    assert "LIMIT 2" in sql
    assert "school_settings.school_name" not in sql


def test_capability_is_default_off_and_not_exposed_in_pdf_settings() -> None:
    column = SchoolSettings.__table__.c.spotlight_remote_enabled
    assert column.nullable is False
    assert column.default.arg is False
    assert str(column.server_default.arg) == "0"
    assert column.name in _PDF_EXCLUDE
