"""Regression coverage for tenant DDL and raw SQL console controls."""

import time
from unittest.mock import patch

import pytest
from sqlalchemy.dialects.mysql import dialect

from app.core.config import settings
from app.core.exceptions import PermissionDeniedError
from app.schemas.db_query import DBQueryRequest
from app.services.db_query_service import _update_without_where, diagnostic_statement, execute_sql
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
            await execute_sql("local", "SELECT 1", limit=1)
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
    assert str(diagnostic_statement(sql)) == expected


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
            await execute_sql("local", sql, limit=1)
        engine.assert_not_called()
