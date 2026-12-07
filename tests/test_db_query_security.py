"""Regression coverage for tenant DDL and raw SQL console controls."""

import logging
import time
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.dialects.mysql import dialect
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.core.exceptions import PermissionDeniedError
from app.schemas.db_query import DBQueryRequest
from app.services import db_query_service
from app.services.db_query_service import _update_without_where, approved_diagnostic, execute_sql
from app.services.tenants._engine import short_lived_engine as real_engine
from app.services.tenants.provisioning import CreateTenantSchema, create_tenant_database


def test_schema_ddl_uses_quoted_identifier_and_fixed_encoding() -> None:
    sql = str(CreateTenantSchema("school-test").compile(dialect=dialect()))
    assert sql == (
        "CREATE SCHEMA IF NOT EXISTS `school-test` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
    )


@pytest.mark.parametrize("slug", ["school\n", "bad`name", "bad;name", "bad name"])
@pytest.mark.asyncio
async def test_invalid_schema_rejected_before_connection(slug: str) -> None:
    with patch("app.services.tenants.provisioning.short_lived_engine") as engine:
        with pytest.raises(ValueError):
            await create_tenant_database(slug)
        engine.assert_not_called()


@pytest.mark.parametrize(
    "sql,expected",
    [
        ("UPDATE students SET city = 'X'", True),
        ("UPDATE students SET city = 'X';", True),
        ("UPDATE students SET city = 'X' WHERE id = 1", False),
        ("SELECT 1", False),
        ("UPDATE students SET", False),
    ],
)
def test_update_warning_regression(sql: str, expected: bool) -> None:
    assert _update_without_where(sql) is expected


def test_update_header_analysis_is_bounded() -> None:
    sql = "UPDATE students SET" + "\t" * 500_000
    start = time.perf_counter()
    assert _update_without_where(sql)
    assert time.perf_counter() - start < 0.5


@pytest.mark.parametrize("slug", ["mysql", "sys", "school\n"])
def test_schema_rejects_invalid_target(slug: str) -> None:
    with pytest.raises(ValueError):
        DBQueryRequest(tenant_slug=slug, sql="SELECT 1")


@pytest.mark.asyncio
async def test_service_disabled_before_connect(monkeypatch) -> None:
    monkeypatch.setattr(settings, "DB_DIAGNOSTICS_ENABLED", False)
    with patch("app.services.db_query_service.short_lived_engine") as engine:
        with pytest.raises(PermissionDeniedError):
            await execute_sql("local", "SELECT 1", limit=1, actor_id=1)
        engine.assert_not_called()


@pytest.mark.parametrize(
    "sql,expected",
    [
        (" select 1 ", "SELECT 1"),
        ("SELECT COUNT(*) FROM students", "SELECT COUNT(*) FROM students"),
        ("SELECT COUNT(*) FROM enrollments", "SELECT COUNT(*) FROM enrollments"),
        ("SELECT COUNT(*) FROM payments", "SELECT COUNT(*) FROM payments"),
    ],
)
def test_diagnostics_compile_only_trusted_statements(sql: str, expected: str) -> None:
    statement = approved_diagnostic(sql)
    assert statement is not None
    assert str(statement) == expected


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT email FROM users",
        "SELECT 1 + 1",
        "SELECT COUNT(*) FROM other_school.students",
        "SELECT COUNT(*) FROM students WHERE id = 1",
        "UPDATE students SET city = 'X'",
    ],
)
@pytest.mark.asyncio
async def test_unapproved_sql_never_opens_connection(sql: str, monkeypatch) -> None:
    monkeypatch.setattr(settings, "DB_DIAGNOSTICS_ENABLED", True)
    with patch("app.services.db_query_service.short_lived_engine") as engine:
        with pytest.raises(PermissionDeniedError):
            await execute_sql("local", sql, limit=1, actor_id=1)
        engine.assert_not_called()


@pytest.mark.parametrize("sql", ["SELECT email FROM users", "UPDATE students SET city = 'X'"])
def test_preview_reports_unapproved_sql_as_none(sql: str) -> None:
    assert approved_diagnostic(sql) is None


async def _seed_students(db_file: Path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE students (id INTEGER PRIMARY KEY)"))
            await conn.execute(text("INSERT INTO students (id) VALUES (1), (2)"))
    finally:
        await engine.dispose()


def _tenant_on_sqlite(db_file: Path) -> Callable[..., object]:
    """Remplace la fabrique de moteur : la requête atteint une base SQLite temporaire."""
    return lambda url, **kwargs: real_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")


@pytest.mark.asyncio
async def test_approved_diagnostic_runs_fetch_and_serialise(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "tenant.db"
    await _seed_students(db_file)
    monkeypatch.setattr(settings, "DB_DIAGNOSTICS_ENABLED", True)
    monkeypatch.setattr(db_query_service, "short_lived_engine", _tenant_on_sqlite(db_file))

    outcome = await execute_sql("local", "select count(*) from students", limit=10, actor_id=7)

    assert outcome["columns"] == ["COUNT(*)"]
    assert outcome["rows"] == [[2]]
    assert outcome["rowcount"] == 1
    assert outcome["truncated"] is False


@pytest.mark.asyncio
async def test_database_error_yields_redacted_message(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "empty.db"  # aucune table students : l'erreur SQL ne doit pas fuiter
    monkeypatch.setattr(settings, "DB_DIAGNOSTICS_ENABLED", True)
    monkeypatch.setattr(db_query_service, "short_lived_engine", _tenant_on_sqlite(db_file))

    with pytest.raises(RuntimeError) as info:
        await execute_sql("local", "SELECT COUNT(*) FROM students", limit=10, actor_id=7)

    assert str(info.value) == "DB diagnostic failed"


@pytest.mark.asyncio
async def test_accepted_execution_is_audited_without_request_text(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    db_file = tmp_path / "tenant.db"
    await _seed_students(db_file)
    monkeypatch.setattr(settings, "DB_DIAGNOSTICS_ENABLED", True)
    monkeypatch.setattr(db_query_service, "short_lived_engine", _tenant_on_sqlite(db_file))

    with caplog.at_level(logging.WARNING, logger="klassci.audit"):
        await execute_sql("local", "  select   1 ", limit=1, actor_id=7)

    audit = [r.getMessage() for r in caplog.records if r.name == "klassci.audit"]
    assert audit == ["DB DIAGNOSTIC user_id=7 tenant=local operation=SELECT 1"]
