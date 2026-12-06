"""Keep the upload budget unchanged for the supported single-container topology."""

import asyncio
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from app.core import middleware, serve
from app.core.config import Settings


@pytest.mark.parametrize(("workers", "slots"), [(1, 4), (2, 2)])
def test_launcher_and_upload_budget_agree(workers, slots, monkeypatch):
    monkeypatch.setenv("API_WORKERS", str(workers))
    config = Settings()
    assert config.API_WORKERS == workers
    assert config.public_upload_slots_per_worker == slots
    assert workers * slots == 4
    with patch.object(serve, "settings", config), patch.object(serve.uvicorn, "run") as run:
        serve.main()
    run.assert_called_once_with("app.main:app", host="0.0.0.0", port=8000, workers=workers)


@pytest.mark.parametrize("workers", ["0", "3", "8", "-1", "invalid"])
def test_unsupported_worker_count_refused(workers, monkeypatch):
    monkeypatch.setenv("API_WORKERS", workers)
    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.asyncio
async def test_close_releases_slot_even_if_file_close_fails(monkeypatch):
    slots = asyncio.BoundedSemaphore(2)
    monkeypatch.setattr(middleware, "_PUBLIC_UPLOAD_SLOTS", slots)
    await slots.acquire()
    body = MagicMock()
    body.close.side_effect = OSError("synthetic close failure")
    prepared = middleware._PreparedUpload(MagicMock(), body, True)
    with pytest.raises(OSError):
        prepared.close()
    assert not prepared.slot_acquired
    await asyncio.wait_for(slots.acquire(), timeout=0.1)
    await asyncio.wait_for(slots.acquire(), timeout=0.1)
    assert slots.locked()
    slots.release()
    slots.release()


@pytest.mark.asyncio
async def test_close_does_not_release_slot_twice(monkeypatch):
    slots = asyncio.BoundedSemaphore(2)
    monkeypatch.setattr(middleware, "_PUBLIC_UPLOAD_SLOTS", slots)
    await slots.acquire()
    prepared = middleware._PreparedUpload(MagicMock(), MagicMock(), True)
    prepared.close()
    prepared.close()
    assert not prepared.slot_acquired
    await asyncio.wait_for(slots.acquire(), timeout=0.1)
    await asyncio.wait_for(slots.acquire(), timeout=0.1)
    assert slots.locked()
    slots.release()
    slots.release()
