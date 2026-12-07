"""Preview HTTP authorization and minimal query projections."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.exceptions import NotFoundError
from app.repositories.search_preview_repository import load_preview
from app.schemas.search import PreviewField, SearchPreview

pytestmark = pytest.mark.usefixtures("spotlight_enabled")


@pytest.mark.parametrize("kind", ["student", "class", "teacher", "parent", "enrollment"])
def test_preview_permission_checked_before_db(client: TestClient, kind: str) -> None:
    with (
        patch("app.core.dependencies.resolve_permission", new_callable=AsyncMock) as permission,
        patch("app.routers.search.load_preview", new_callable=AsyncMock) as load,
    ):
        permission.return_value = False
        response = client.post("/admin/search/preview", json={"type": kind, "id": 1})
        assert response.status_code == 403
        load.assert_not_awaited()


def test_preview_success_and_invalid_type(client: TestClient) -> None:
    with (
        patch("app.core.dependencies.resolve_permission", new_callable=AsyncMock) as permission,
        patch("app.routers.search.load_preview", new_callable=AsyncMock) as load,
    ):
        permission.side_effect = lambda user, db, slug: slug == "admin:classes:read"
        load.return_value = SearchPreview(
            type="class", id=5, label="6ème A", fields=[PreviewField(label="Niveau", value="6ème")]
        )
        response = client.post("/admin/search/preview", json={"type": "class", "id": 5})
        assert response.status_code == 200
        assert response.json()["id"] == 5
        assert response.headers["Cache-Control"] == "private, no-store"
        response = client.post("/admin/search/preview", json={"type": "student", "id": 5})
        assert response.status_code == 403
        response = client.post("/admin/search/preview", json={"type": "payment", "id": 5})
        assert response.status_code == 422
        response = client.post("/admin/search/preview", json={"type": "class", "id": 0})
        assert response.status_code == 422
        load.assert_awaited_once()


async def test_student_preview_has_no_sensitive_contact_fields() -> None:
    db = AsyncMock()
    db.execute.return_value.one_or_none = lambda: SimpleNamespace(
        first_name="Marie", last_name="Kouassi", enrollment_number="SP01"
    )
    result = await load_preview(db, "student", 1)
    sql = str(db.execute.await_args.args[0]).lower()
    assert "archived_at is null" in sql
    assert "birth_date" not in sql
    assert "phone" not in sql
    assert "photo_url" not in sql
    assert result.fields == [PreviewField(label="Matricule", value="SP01")]


async def test_missing_or_archived_preview_returns_not_found() -> None:
    db = AsyncMock()
    db.execute.return_value.one_or_none = lambda: None
    with pytest.raises(NotFoundError):
        await load_preview(db, "student", 1)
