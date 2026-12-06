"""Real two-worker Uvicorn HTTP test of the public upload partition."""

import asyncio
import os
import socket
import sys
from collections import Counter
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from app.core.config import settings


async def wait_for_files(root: Path, pattern: str, count: int) -> None:
    async with asyncio.timeout(10):
        while len(list(root.glob(pattern))) < count:
            await asyncio.sleep(0.02)


@pytest.mark.skipif(os.getenv("GITHUB_ACTIONS") != "true", reason="requires disposable CI Redis")
async def test_four_upload_slots_across_real_uvicorn_workers(tmp_path):
    assert settings.APP_ENV == "test"
    assert settings.REDIS_URL == "redis://localhost:6379"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    env = {
        **os.environ,
        "API_WORKERS": "2",
        "UPLOAD_BUDGET_PROBE_DIR": str(tmp_path),
    }
    base = f"http://127.0.0.1:{port}"
    clients = []
    pinned = {}
    requests = []
    log = tmp_path / "uvicorn.log"
    with log.open("wb") as output:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "uvicorn",
            "tests.worker_budget_probe:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--workers",
            "2",
            "--timeout-keep-alive",
            "30",
            env=env,
            stdout=output,
            stderr=output,
        )
        try:
            # Keep each HTTP/1.1 connection open so subsequent requests go to
            # the observed worker. Need three distinct connections per worker.
            async with asyncio.timeout(25):
                while len(pinned) != 2 or any(len(group) < 3 for group in pinned.values()):
                    assert proc.returncode is None
                    client = httpx.AsyncClient(
                        base_url=base,
                        trust_env=False,
                        timeout=15,
                        limits=httpx.Limits(
                            max_connections=1,
                            max_keepalive_connections=1,
                            keepalive_expiry=30,
                        ),
                    )
                    clients.append(client)
                    try:
                        response = await client.get("/health", timeout=1)
                        response.raise_for_status()
                    except httpx.TransportError:
                        await client.aclose()
                        await asyncio.sleep(0.1)
                        continue
                    pid = response.json()["worker"]
                    group = pinned.setdefault(pid, [])
                    if len(group) < 3:
                        group.append(client)
                    else:
                        await client.aclose()
                    await asyncio.sleep(0.02)

            assert len(pinned) == 2
            for pid, group in pinned.items():
                for client in group:
                    token = uuid4().hex
                    task = asyncio.create_task(
                        client.post(
                            f"/public/upload-handoff/local/{token}",
                            content=b"synthetic upload",
                        )
                    )
                    requests.append((pid, token, task))

            await wait_for_files(tmp_path, "arrived-*", 6)
            await wait_for_files(tmp_path, "entered-*", 4)
            # Let already-arrived contenders attempt acquisition while the
            # four handlers still hold their slots. No release yet.
            await asyncio.sleep(0.2)
            arrivals = Counter(int(p.read_text()) for p in tmp_path.glob("arrived-*"))
            entered = Counter(int(p.read_text()) for p in tmp_path.glob("entered-*"))
            assert arrivals == {pid: 3 for pid in pinned}
            assert entered == {pid: 2 for pid in pinned}
            assert not any(task.done() for _, _, task in requests)

            (tmp_path / "release").touch()
            for pid, token, task in requests:
                response = await task
                assert response.status_code == 200
                assert response.json() == {"worker": pid}
                assert (tmp_path / f"entered-{token}").read_text() == str(pid)
            assert len(list(tmp_path.glob("entered-*"))) == 6
        finally:
            (tmp_path / "release").touch()
            for _, _, task in requests:
                if not task.done():
                    task.cancel()
            if requests:
                await asyncio.gather(*(task for _, _, task in requests), return_exceptions=True)
            for client in clients:
                await client.aclose()
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=10)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()
