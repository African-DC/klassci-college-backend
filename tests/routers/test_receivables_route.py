"""La balance âgée montre la dette de toute l'école : toutes caisses ou rien."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.dependencies import TokenData, get_current_user, get_tenant_db
from app.core.redis import get_redis
from app.main import app


@pytest.fixture
def cashier() -> Iterator[TestClient]:
    app.dependency_overrides[get_current_user] = lambda: TokenData(
        user_id=10, tenant_id="local", email="caisse@example.test"
    )
    app.dependency_overrides[get_tenant_db] = lambda: AsyncMock()
    app.dependency_overrides[get_redis] = lambda: AsyncMock()

    async def _check(_db: object, _user_id: int, slug: str) -> bool:
        return slug in {"payments:read", "payments:create"}

    try:
        with patch("app.repositories.permission_repository.check_user_permission", new=_check):
            yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("path", ["aging", "aging/export"])
def test_a_single_till_cannot_read_the_school_debt(cashier: TestClient, path: str) -> None:
    response = cashier.get(f"/admin/receivables/{path}", params={"academic_year_id": 1})

    assert response.status_code == 403
