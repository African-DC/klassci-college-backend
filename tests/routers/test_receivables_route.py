"""La balance âgée montre la dette de toute l'école : toutes caisses ou rien."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.dependencies import TokenData, get_current_user, get_tenant_db
from app.core.redis import get_redis
from app.main import app
from app.schemas.collection import CollectionFileResponse


def _infra() -> AsyncMock:
    return AsyncMock()


def _client(*permissions: str) -> Iterator[TestClient]:
    app.dependency_overrides[get_current_user] = lambda: TokenData(
        user_id=10, tenant_id="local", email="caisse@example.test"
    )
    app.dependency_overrides[get_tenant_db] = _infra
    app.dependency_overrides[get_redis] = _infra

    async def _check(_db: object, _user_id: int, slug: str) -> bool:
        return slug in permissions

    try:
        with patch("app.repositories.permission_repository.check_user_permission", new=_check):
            yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def cashier() -> Iterator[TestClient]:
    yield from _client("payments:read", "payments:create")


@pytest.fixture(params=["payments:read:all", "collections:manage"])
def half_allowed(request: pytest.FixtureRequest) -> Iterator[TestClient]:
    yield from _client(request.param)


@pytest.fixture
def accountant() -> Iterator[TestClient]:
    yield from _client("payments:read:all", "collections:manage")


@pytest.mark.parametrize("path", ["aging", "aging/export"])
def test_a_single_till_cannot_read_the_school_debt(cashier: TestClient, path: str) -> None:
    response = cashier.get(f"/admin/receivables/{path}", params={"academic_year_id": 1})

    assert response.status_code == 403


def test_the_collection_file_needs_both_rights(half_allowed: TestClient) -> None:
    body = {"kind": "contact", "channel": "call"}

    assert half_allowed.get("/admin/receivables/students/1").status_code == 403
    assert half_allowed.post("/admin/receivables/students/1/events", json=body).status_code == 403
    assert half_allowed.post("/admin/receivables/events/1/close").status_code == 403


def test_the_accountant_reads_the_collection_file(accountant: TestClient) -> None:
    file = CollectionFileResponse(
        student_id=1,
        student_name="TEST Awa",
        total_remaining=0,
        years=[],
        siblings=[],
        guardians=[],
        events=[],
    )
    with patch("app.routers.receivables.collection_file.get_file", AsyncMock(return_value=file)):
        response = accountant.get("/admin/receivables/students/1")

    assert response.status_code == 200
    assert response.json()["student_name"] == "TEST Awa"
