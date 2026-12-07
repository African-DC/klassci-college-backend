"""Le bilan des prises en charge : cloisonnement de caisse et ordre des routes.

Le bilan suit le même cloisonnement que la liste : sans `payments:read:all`, un
appelant ne lit que sa propre caisse, même s'il demande celle d'un collègue. Et la
route doit être atteinte comme telle, et non lue comme un identifiant de versement.

Les tests passent par la vraie chaîne de dépendances ; seuls le service de calcul
(déjà testé à part) et la matrice de permissions sont remplacés.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.dependencies import TokenData, get_current_user, get_tenant_db
from app.core.redis import get_redis
from app.main import app
from app.schemas.funding_summary import FundingSummaryAmounts, FundingSummaryResponse

CAISSIERE = TokenData(user_id=10, tenant_id="local", email="caisse@college.ci")
COMPTABLE = TokenData(user_id=3, tenant_id="local", email="comptable@college.ci")
VIDE = FundingSummaryResponse(
    organizations=[],
    totals=FundingSummaryAmounts(
        payment_count=0,
        total_recorded=0.0,
        total_pending=0.0,
        total_validated=0.0,
        total_rejected=0.0,
        total_cancelled=0.0,
    ),
)


def _infra() -> AsyncMock:
    return AsyncMock()


def _client(qui: TokenData, *, permissions: set[str]) -> Iterator[TestClient]:
    app.dependency_overrides[get_current_user] = lambda: qui
    app.dependency_overrides[get_tenant_db] = _infra
    app.dependency_overrides[get_redis] = _infra

    async def _check(_db: object, _user_id: int, slug: str) -> bool:
        return slug in permissions

    try:
        with patch(
            "app.repositories.permission_repository.check_user_permission",
            new=_check,
        ):
            yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def service() -> Iterator[AsyncMock]:
    mock = AsyncMock(return_value=VIDE)
    with patch("app.routers.payments.summarize_funding", new=mock):
        yield mock


@pytest.fixture
def caissiere() -> Iterator[TestClient]:
    yield from _client(CAISSIERE, permissions={"payments:read", "payments:create"})


@pytest.fixture
def comptable() -> Iterator[TestClient]:
    yield from _client(
        COMPTABLE, permissions={"payments:read", "payments:read:all", "payments:create"}
    )


def test_la_route_est_atteinte_et_non_lue_comme_un_versement(
    comptable: TestClient, service: AsyncMock
) -> None:
    """« funding-summary » ne doit pas être lu comme un identifiant de versement."""
    reponse = comptable.get("/payments/funding-summary")

    assert reponse.status_code == 200
    assert reponse.json() == VIDE.model_dump()
    service.assert_awaited_once()


def test_une_caissiere_ne_lit_que_sa_caisse_meme_si_elle_demande_un_collegue(
    caissiere: TestClient, service: AsyncMock
) -> None:
    reponse = caissiere.get("/payments/funding-summary", params={"received_by": 11})

    assert reponse.status_code == 200
    filtres = service.await_args.kwargs["filters"]
    assert filtres.received_by == CAISSIERE.user_id


def test_la_comptabilite_peut_isoler_la_caisse_d_un_encaisseur(
    comptable: TestClient, service: AsyncMock
) -> None:
    reponse = comptable.get("/payments/funding-summary", params={"received_by": 11})

    assert reponse.status_code == 200
    assert service.await_args.kwargs["filters"].received_by == 11


def test_les_filtres_de_la_liste_arrivent_tels_quels(
    comptable: TestClient, service: AsyncMock
) -> None:
    comptable.get(
        "/payments/funding-summary",
        params={
            "status": "pending",
            "funding_organization_id": 4,
            "fee_category_id": 7,
            "academic_year_id": 2,
            "linked_year_only": "true",
        },
    )

    filtres = service.await_args.kwargs["filters"]
    assert filtres.status == "pending"
    assert filtres.funding_organization_id == 4
    assert filtres.fee_category_id == 7
    assert filtres.academic_year_id == 2
    assert filtres.linked_year_only is True


def test_sans_droit_de_lecture_le_bilan_est_refuse(service: AsyncMock) -> None:
    for client in _client(CAISSIERE, permissions={"payments:create"}):
        reponse = client.get("/payments/funding-summary")

    assert reponse.status_code == 403
    service.assert_not_awaited()
