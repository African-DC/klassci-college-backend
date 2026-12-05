"""Platform pilot authorization and transactional mutation regression tests."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.core.audit import Actor, current_actor
from app.core.config import settings
from app.core.dependencies import TokenData
from app.core.exceptions import ConflictError, PermissionDeniedError
from app.routers.super_admin.spotlight import PilotChange, platform_actor
from app.services.tenants.permissions import ROLE_DEFINITIONS
from app.services.tenants.spotlight import write_pilot

ACTOR = Actor(42, "operator@example.test", "super_admin")


def test_permission_is_not_granted_to_school_roles() -> None:
    slug = "super-admin:tenants:spotlight:write"
    assert slug in ROLE_DEFINITIONS["super_admin"]["permissions"]
    assert all(
        slug not in entry["permissions"]
        for name, entry in ROLE_DEFINITIONS.items()
        if name != "super_admin"
    )


def test_platform_identity_required() -> None:
    token = current_actor.set(ACTOR)
    try:
        assert platform_actor(TokenData(42, settings.LOCAL_TENANT_ID, ACTOR.email)) == ACTOR
        with pytest.raises(PermissionDeniedError):
            platform_actor(TokenData(42, "school-other", ACTOR.email))
        with pytest.raises(PermissionDeniedError):
            platform_actor(
                TokenData(42, settings.LOCAL_TENANT_ID, ACTOR.email, auth_method="pat")
            )
        with pytest.raises(PermissionDeniedError):
            platform_actor(TokenData(43, settings.LOCAL_TENANT_ID, ACTOR.email))
    finally:
        current_actor.reset(token)


@pytest.mark.parametrize(
    "payload",
    [
        {"expected_enabled": False, "remote_enabled": "true", "reason": "Pilot approved"},
        {"expected_enabled": False, "remote_enabled": True, "reason": "    "},
        {"expected_enabled": False, "remote_enabled": True, "reason": "Pilot\nreason"},
    ],
)
def test_confirmation_requires_strict_boolean_and_reason(payload) -> None:
    with pytest.raises(ValidationError):
        PilotChange.model_validate(payload)


@pytest.mark.parametrize("mode", ["change", "stale", "unchanged", "audit_failure"])
async def test_write_transaction(mode) -> None:
    conn = AsyncMock()
    row = MagicMock()
    row.all.return_value = [(1, False)]
    conn.execute.return_value = row
    transaction = []

    async def execute(stmt):
        if mode == "audit_failure" and stmt.is_insert:
            raise RuntimeError("audit write failed")
        return row

    conn.execute.side_effect = execute

    @asynccontextmanager
    async def begin():
        try:
            yield conn
        except Exception:
            transaction.append("rollback")
            raise
        else:
            transaction.append("commit")

    engine = MagicMock()
    engine.begin.side_effect = begin

    @asynccontextmanager
    async def open_engine(*args, **kwargs):
        yield engine

    with (
        patch("app.services.tenants.spotlight.validate_target", new_callable=AsyncMock),
        patch("app.services.tenants.spotlight.short_lived_engine", open_engine),
    ):
        async def run() -> bool:
            return await write_pilot(
                "school-a",
                expected=mode == "stale",
                enabled=mode != "unchanged",
                reason="Pilot approved",
                actor=ACTOR,
                actor_tenant=settings.LOCAL_TENANT_ID,
            )

        if mode == "stale":
            with pytest.raises(ConflictError):
                await run()
        elif mode == "audit_failure":
            with pytest.raises(RuntimeError, match="audit write failed"):
                await run()
        else:
            assert await run() is (mode == "change")

    assert transaction == ["rollback" if mode in {"stale", "audit_failure"} else "commit"]
    statements = [call.args[0] for call in conn.execute.await_args_list]
    assert "FOR UPDATE" in str(statements[0])
    if mode in {"change", "audit_failure"}:
        assert len(statements) == 3
        assert statements[1].is_update
        assert statements[2].is_insert
    else:
        assert len(statements) == 1
