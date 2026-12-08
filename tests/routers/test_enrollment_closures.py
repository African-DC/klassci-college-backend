"""Le rapport des dossiers clos : droit `payments:read:all` exigé, pagination bornée.

La chaîne de dépendances est réelle ; seuls le service de rapport et la matrice de
permissions sont remplacés.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.dependencies import TokenData, get_current_user, get_tenant_db
from app.core.redis import get_redis
from app.main import app
from app.schemas.enrollment_closure import ClosedEnrollmentPaymentsReport

DIRECTION = TokenData(user_id=2, tenant_id="local", email="direction@college.ci")
VIDE = ClosedEnrollmentPaymentsReport(items=[], total=0, total_amount=Decimal("0"), page=1, size=20)


def _client(permissions: set[str]) -> Iterator[TestClient]:
    app.dependency_overrides[get_current_user] = lambda: DIRECTION
    app.dependency_overrides[get_tenant_db] = lambda: AsyncMock()
    app.dependency_overrides[get_redis] = lambda: AsyncMock()

    async def _check(_db: object, _user_id: int, slug: str) -> bool:
        return slug in permissions

    try:
        with patch("app.repositories.permission_repository.check_user_permission", new=_check):
            yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def service() -> Iterator[AsyncMock]:
    mock = AsyncMock(return_value=VIDE)
    with patch(
        "app.routers.enrollment_closures.enrollment_closure_report.closed_enrollments_with_payments",
        new=mock,
    ):
        yield mock


@pytest.fixture
def sans_droit() -> Iterator[TestClient]:
    yield from _client({"payments:read"})


@pytest.fixture
def avec_droit() -> Iterator[TestClient]:
    yield from _client({"payments:read", "payments:read:all"})


def test_sans_payments_read_all_le_rapport_est_refuse(
    sans_droit: TestClient, service: AsyncMock
) -> None:
    reponse = sans_droit.get("/admin/enrollment-closures/with-payments")

    assert reponse.status_code == 403
    service.assert_not_awaited()


def test_avec_le_droit_le_rapport_est_servi_avec_sa_pagination(
    avec_droit: TestClient, service: AsyncMock
) -> None:
    reponse = avec_droit.get(
        "/admin/enrollment-closures/with-payments", params={"page": 3, "size": 10}
    )

    assert reponse.status_code == 200
    assert reponse.json() == VIDE.model_dump(mode="json")
    service.assert_awaited_once()
    assert service.await_args.kwargs == {"page": 3, "size": 10}


def test_la_taille_de_page_est_bornee_a_cent(avec_droit: TestClient, service: AsyncMock) -> None:
    reponse = avec_droit.get("/admin/enrollment-closures/with-payments", params={"size": 101})

    assert reponse.status_code == 422
    service.assert_not_awaited()
