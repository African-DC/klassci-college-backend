"""Tests de get_current_user — tenant mismatch, token expiré, mauvais type."""

from datetime import UTC
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.database import current_tenant_id
from app.core.dependencies import TokenData, get_current_user
from app.core.exceptions import UnauthorizedError
from app.core.security import create_access_token, create_refresh_token

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_token(tenant_id: str = "lycee-x") -> str:
    return create_access_token(user_id=1, tenant_id=tenant_id, email="user@test.com")


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_current_user_valid_token() -> None:
    from app.models.user import User

    token = _make_token("lycee-x")
    token_ctx = current_tenant_id.set("lycee-x")

    mock_user = MagicMock(spec=User)
    mock_user.id = 1
    mock_user.is_active = True
    mock_db = AsyncMock()

    try:
        with patch(
            "app.repositories.user_repository.get_auth_identity",
            new_callable=AsyncMock,
            return_value=mock_user,
        ):
            result = await get_current_user(token=token, db=mock_db)
    finally:
        current_tenant_id.reset(token_ctx)

    assert isinstance(result, TokenData)
    assert result.user_id == 1
    assert result.tenant_id == "lycee-x"
    assert result.email == "user@test.com"


# ---------------------------------------------------------------------------
# Tenant mismatch
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_current_user_tenant_mismatch_raises() -> None:
    token = _make_token("lycee-x")
    token_ctx = current_tenant_id.set("autre-ecole")  # tenant différent
    try:
        with pytest.raises(UnauthorizedError, match="tenant mismatch"):
            await get_current_user(token=token)
    finally:
        current_tenant_id.reset(token_ctx)


# ---------------------------------------------------------------------------
# Token invalide / expiré
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_current_user_invalid_token_raises() -> None:
    token_ctx = current_tenant_id.set("lycee-x")
    try:
        with pytest.raises(UnauthorizedError, match="Invalid token"):
            await get_current_user(token="not.a.valid.token")
    finally:
        current_tenant_id.reset(token_ctx)


@pytest.mark.asyncio
async def test_get_current_user_refresh_token_rejected() -> None:
    """Un refresh token ne doit pas être accepté comme access token."""
    refresh, _ = create_refresh_token(user_id=1, tenant_id="lycee-x")
    token_ctx = current_tenant_id.set("lycee-x")
    try:
        with pytest.raises(UnauthorizedError, match="Invalid token type"):
            await get_current_user(token=refresh, db=AsyncMock())
    finally:
        current_tenant_id.reset(token_ctx)


# ---------------------------------------------------------------------------
# Claims manquants ou invalides → 401, pas 500
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_current_user_missing_sub_raises_401() -> None:
    """Un token sans claim 'sub' doit lever UnauthorizedError, pas KeyError."""
    from datetime import datetime, timedelta

    import jwt as pyjwt

    from app.core.config import settings

    payload = {
        "tenant_id": "lycee-x",
        "email": "user@test.com",
        "type": "access",
        "iat": datetime.now(UTC),
        "exp": datetime.now(UTC) + timedelta(minutes=15),
    }
    token = pyjwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    token_ctx = current_tenant_id.set("lycee-x")
    try:
        with pytest.raises(UnauthorizedError, match="Invalid token claims"):
            await get_current_user(token=token)
    finally:
        current_tenant_id.reset(token_ctx)


@pytest.mark.asyncio
async def test_get_current_user_non_int_sub_raises_401() -> None:
    """Un token avec sub non-entier doit lever UnauthorizedError, pas ValueError."""
    from datetime import datetime, timedelta

    import jwt as pyjwt

    from app.core.config import settings

    payload = {
        "sub": "not-an-integer",
        "tenant_id": "lycee-x",
        "email": "user@test.com",
        "type": "access",
        "iat": datetime.now(UTC),
        "exp": datetime.now(UTC) + timedelta(minutes=15),
    }
    token = pyjwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    token_ctx = current_tenant_id.set("lycee-x")
    try:
        with pytest.raises(UnauthorizedError, match="Invalid token claims"):
            await get_current_user(token=token)
    finally:
        current_tenant_id.reset(token_ctx)


@pytest.mark.asyncio
@pytest.mark.parametrize("active", [False, None])
async def test_get_current_user_rejects_inactive_or_missing_identity(active: bool | None) -> None:
    from app.repositories.user_repository import AuthIdentity

    token_ctx = current_tenant_id.set("lycee-x")
    identity = AuthIdentity("user@test.com", "admin", False) if active is False else None
    try:
        with (
            patch(
                "app.repositories.user_repository.get_auth_identity",
                new_callable=AsyncMock,
                return_value=identity,
            ) as lookup,
            pytest.raises(UnauthorizedError, match="User not found or inactive"),
        ):
            db = AsyncMock()
            await get_current_user(token=_make_token(), db=db)
        lookup.assert_awaited_once_with(db, 1)
    finally:
        current_tenant_id.reset(token_ctx)


@pytest.mark.asyncio
async def test_auth_identity_projects_only_required_columns() -> None:
    from app.models.user import UserRoleEnum
    from app.repositories.user_repository import get_auth_identity

    result = MagicMock()
    result.one_or_none.return_value = MagicMock(
        email="user@test.com", role=UserRoleEnum.ADMIN, is_active=True
    )
    db = AsyncMock()
    db.execute.return_value = result
    identity = await get_auth_identity(db, 42)
    assert identity is not None
    assert identity.email == "user@test.com"
    assert identity.role == UserRoleEnum.ADMIN
    assert identity.is_active is True
    db.execute.assert_awaited_once()
    stmt = db.execute.await_args.args[0]
    assert list(stmt.selected_columns.keys()) == ["email", "role", "is_active"]
    assert 42 in stmt.compile().params.values()
    result.one_or_none.return_value = None
    assert await get_auth_identity(db, 42) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("environment", "enabled"), [("test", True), ("test", False), ("production", True)]
)
async def test_jwt_checkout_measurement_is_opt_in(environment, enabled) -> None:
    from app.repositories.user_repository import AuthIdentity

    db = AsyncMock()
    context = current_tenant_id.set("lycee-x")
    try:
        with (
            patch("app.services.spotlight_timing.settings.APP_ENV", environment),
            patch("app.services.spotlight_timing.settings.SPOTLIGHT_TIMING_ENABLED", enabled),
            patch(
                "app.repositories.user_repository.get_auth_identity",
                new_callable=AsyncMock,
                return_value=AuthIdentity("user@test.com", "admin", True),
            ) as lookup,
        ):
            result = await get_current_user(token=_make_token(), db=db)
            lookup.assert_awaited_once_with(db, 1)
            if environment == "test" and enabled:
                db.connection.assert_awaited_once_with()
                assert result.auth_checkout_ms is not None
                assert result.auth_identity_ms is not None
                assert result.auth_checkout_ms >= 0
                assert result.auth_identity_ms >= 0
            else:
                db.connection.assert_not_awaited()
                assert result.auth_checkout_ms is None
                assert result.auth_identity_ms is None
    finally:
        current_tenant_id.reset(context)


@pytest.mark.asyncio
async def test_invalid_jwt_does_not_checkout_even_in_timing_mode() -> None:
    db = AsyncMock()
    context = current_tenant_id.set("other-school")
    try:
        with (
            patch("app.services.spotlight_timing.settings.APP_ENV", "test"),
            patch("app.services.spotlight_timing.settings.SPOTLIGHT_TIMING_ENABLED", True),
            pytest.raises(UnauthorizedError, match="tenant mismatch"),
        ):
            await get_current_user(token=_make_token(), db=db)
        db.connection.assert_not_awaited()
    finally:
        current_tenant_id.reset(context)
