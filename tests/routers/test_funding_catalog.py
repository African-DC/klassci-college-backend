"""Les droits et les invariants du contrat de catalogue."""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.schemas.funding import (
    CategoryCreate,
    CategoryUpdate,
    OrganizationCreate,
    OrganizationUpdate,
)
from app.services.tenants.permissions import ROLE_DEFINITIONS


@pytest.mark.parametrize(
    ("method", "path", "body", "permission"),
    [
        ("GET", "categories", None, "funding:read"),
        ("GET", "organizations", None, "funding:read"),
        ("POST", "categories", {"code": "ong", "name": "ONG"}, "funding:create"),
        (
            "POST",
            "organizations",
            {"code": "ong1", "name": "ONG", "category_id": 1},
            "funding:create",
        ),
        ("PUT", "categories/1", {"name": "Association"}, "funding:update"),
        ("PUT", "organizations/1", {"name": "ONG", "category_id": 1}, "funding:update"),
        ("PATCH", "categories/1/status", {"active": False}, "funding:archive"),
        ("PATCH", "organizations/1/status", {"active": False}, "funding:archive"),
    ],
)
def test_permission_required(
    client: TestClient, method: str, path: str, body: dict | None, permission: str
) -> None:
    with patch(
        "app.core.dependencies.resolve_permission", new_callable=AsyncMock, return_value=False
    ):
        response = client.request(method, f"/admin/funding/{path}", json=body)
    assert response.status_code == 403
    assert permission in response.text


def test_stable_codes_and_required_category() -> None:
    assert CategoryCreate(code=" ong ", name=" ONG ").code == "ong"
    with pytest.raises(ValidationError):
        CategoryUpdate.model_validate({"name": "ONG", "code": "new"})
    with pytest.raises(ValidationError):
        OrganizationCreate.model_validate({"code": "org", "name": "   ", "category_id": 1})
    with pytest.raises(ValidationError):
        OrganizationUpdate.model_validate({"name": "ONG", "category_id": 0})


def test_ordinary_roles_do_not_inherit_catalogue_permissions() -> None:
    for role, definition in ROLE_DEFINITIONS.items():
        if role not in {"admin", "director", "super_admin"}:
            assert not any(slug.startswith("funding:") for slug in definition["permissions"])
