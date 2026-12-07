"""Refresh rotation: real Redis arbitration and fail-closed service behavior."""

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import redis.asyncio as aioredis

from app.core.config import settings
from app.core.exceptions import UnauthorizedError
from app.core.security import create_refresh_token, decode_token
from app.services import auth_service

pytestmark = pytest.mark.asyncio


def identity():
    return SimpleNamespace(id=42, email="user@example.com", is_active=True)


async def test_refresh_denied_when_rotation_loses(tenant_local):
    token, jti = create_refresh_token(42, tenant_local)
    redis = AsyncMock()
    redis.exists.return_value = 1
    redis.eval.return_value = 0
    with (
        patch.object(auth_service, "get_user_by_id", AsyncMock(return_value=identity())),
        pytest.raises(UnauthorizedError),
    ):
        await auth_service.refresh(AsyncMock(), redis, token)
    redis.eval.assert_awaited_once()
    assert redis.eval.await_args.args[2] == auth_service._redis_key(jti)
    redis.delete.assert_not_awaited()
    redis.setex.assert_not_awaited()


async def test_inactive_user_does_not_consume_refresh(tenant_local):
    token, _ = create_refresh_token(42, tenant_local)
    redis = AsyncMock()
    redis.exists.return_value = 1
    user = identity()
    user.is_active = False
    with (
        patch.object(auth_service, "get_user_by_id", AsyncMock(return_value=user)),
        pytest.raises(UnauthorizedError),
    ):
        await auth_service.refresh(AsyncMock(), redis, token)
    redis.eval.assert_not_awaited()


async def test_other_tenant_does_not_touch_redis(tenant_local):
    token, _ = create_refresh_token(42, "other-school")
    redis = AsyncMock()
    with pytest.raises(UnauthorizedError, match="tenant mismatch"):
        await auth_service.refresh(AsyncMock(), redis, token)
    redis.exists.assert_not_awaited()
    redis.eval.assert_not_awaited()


@pytest.mark.skipif(os.getenv("GITHUB_ACTIONS") != "true", reason="requires disposable CI Redis")
async def test_two_clients_rotate_once_on_real_redis(tenant_local):
    assert settings.APP_ENV == "test"
    assert settings.REDIS_URL == "redis://localhost:6379"
    clients = [aioredis.from_url(settings.REDIS_URL, decode_responses=True) for _ in range(2)]
    token, old_jti = create_refresh_token(42, tenant_local)
    successors = [create_refresh_token(42, tenant_local) for _ in clients]
    keys = [auth_service._redis_key(old_jti)]
    keys.extend(auth_service._redis_key(jti) for _, jti in successors)
    ready = asyncio.Event()
    arrived = 0

    async def synchronized_lookup(*args):
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            ready.set()
        await asyncio.wait_for(ready.wait(), timeout=5)
        return identity()

    try:
        await clients[0].setex(keys[0], 60, "42")
        with (
            patch.object(auth_service, "get_user_by_id", synchronized_lookup),
            patch.object(auth_service, "create_refresh_token", side_effect=successors),
        ):
            results = await asyncio.gather(
                *(auth_service.refresh(AsyncMock(), client, token) for client in clients),
                return_exceptions=True,
            )
        winners = [result for result in results if isinstance(result, tuple)]
        assert len(winners) == 1
        assert sum(isinstance(result, UnauthorizedError) for result in results) == 1
        assert arrived == 2
        assert not await clients[0].exists(keys[0])
        winner_key = auth_service._redis_key(decode_token(winners[0][1])["jti"])
        assert await clients[0].get(winner_key) == "42"
        assert 0 < await clients[0].ttl(winner_key) <= auth_service._REDIS_REFRESH_TTL
        assert await clients[0].exists(*keys[1:]) == 1
        # A logout or expiry between the early check and rotation cannot
        # resurrect the old token; owner mismatch also leaves state intact.
        await clients[0].delete(winner_key)
        revoked = await clients[0].eval(
            auth_service._ROTATE_REFRESH, 2, winner_key, keys[0], "42", 60
        )
        assert revoked == 0
        await clients[0].setex(keys[0], 60, "99")
        wrong_owner = await clients[0].eval(
            auth_service._ROTATE_REFRESH, 2, keys[0], winner_key, "42", 60
        )
        assert wrong_owner == 0
        assert await clients[0].get(keys[0]) == "99"
        assert not await clients[0].exists(winner_key)
    finally:
        await clients[0].delete(*keys)
        for client in clients:
            await client.aclose()
