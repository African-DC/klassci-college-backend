"""The pilot gate applies to remote endpoints, never ordinary portal pages."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.dependencies import TokenData
from app.core.exceptions import PermissionDeniedError
from app.services.spotlight_capability import require_spotlight_remote


@pytest.mark.parametrize("values", [[], [False], [True, False]])
async def test_gate_rejects_unknown_or_disabled_settings(values) -> None:
    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = values
    db.execute.return_value = result
    with pytest.raises(PermissionDeniedError):
        await require_spotlight_remote(TokenData(1, "school-a", "test@example.test"), db)
    db.execute.assert_awaited_once()


async def test_gate_reads_again_after_disable() -> None:
    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.side_effect = [[True], [False]]
    db.execute.return_value = result
    user = TokenData(1, "school-a", "test@example.test")
    await require_spotlight_remote(user, db)
    with pytest.raises(PermissionDeniedError):
        await require_spotlight_remote(user, db)
    assert db.execute.await_count == 2


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/admin/search", {"q": "Test"}),
        ("POST", "/admin/search/preview", {"type": "student", "id": 1}),
        ("GET", "/admin/search/suggestions", None),
        ("POST", "/teacher/search", {"q": "Test"}),
        ("GET", "/teacher/search/suggestions", None),
        ("POST", "/parent/search", {"q": "Test"}),
        ("POST", "/parent/search/receipt", {"id": 1}),
        ("POST", "/parent/search/receipt/pdf", {"id": 1}),
        ("GET", "/parent/search/suggestions", None),
        ("POST", "/student/search", {"q": "Test"}),
        ("POST", "/student/search/receipt", {"id": 1}),
        ("POST", "/student/search/receipt/pdf", {"id": 1}),
        ("GET", "/student/search/suggestions", None),
    ],
)
def test_remote_endpoints_reject_disabled_tenant(
    client: TestClient, mock_db: AsyncMock, method: str, path: str, body: dict | None
) -> None:
    # The parent router retains its own role guard before this capability check.
    mock_db.get.return_value = SimpleNamespace(role=SimpleNamespace(value="admin"))
    result = MagicMock()
    result.scalars.return_value.all.return_value = [False]
    mock_db.execute.return_value = result
    response = client.request(method, path, json=body)
    assert response.status_code == 403
    assert "Spotlight remote disabled" in response.json()["detail"]
    # The gate is the only SELECT; no provider, PDF or aggregate may execute.
    mock_db.execute.assert_awaited_once()


@pytest.mark.parametrize(
    ("environment", "flag"), [("test", True), ("test", False), ("production", True)]
)
async def test_gate_timing_is_request_local_and_test_only(environment, flag) -> None:
    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [True]
    db.execute.return_value = result
    user = TokenData(1, "school-a", "test@example.test")
    other = TokenData(1, "school-b", "test@example.test")
    with (
        patch("app.services.spotlight_timing.settings.APP_ENV", environment),
        patch("app.services.spotlight_timing.settings.SPOTLIGHT_TIMING_ENABLED", flag),
    ):
        await require_spotlight_remote(user, db)
    if environment == "test" and flag:
        assert user.tenant_gate_duration_ms is not None
        assert user.tenant_gate_duration_ms >= 0
    else:
        assert user.tenant_gate_duration_ms is None
    assert other.tenant_gate_duration_ms is None
    db.execute.assert_awaited_once()
