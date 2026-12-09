"""
The live-view VNC password is never stored in plaintext.

It used to ride inside runs.live_view_url (column + JSON payload). Now:
  - the URL is stored without it,
  - the password is Fernet-encrypted in runs.live_view_secret,
  - only the owner's GET /runs/{id} re-attaches it, and only while live,
  - the ciphertext is wiped when the run ends.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import secrets

from app.db.base import get_sessionmaker
from app.db.models import Run as RunOrm
from app.services.sandbox import SandboxHandle
from tests.test_phase_1b5 import MockRunner, _seed_approved_plan, client, db  # noqa: F401

# Generated per run: never a hardcoded literal (secret scanners flag those).
PASSWORD = secrets.token_hex(4)


async def _row(run_id: str) -> RunOrm:
    async with get_sessionmaker()() as s:
        return await s.get(RunOrm, run_id)


def test_password_encrypted_while_live_and_wiped_after(client, monkeypatch):
    seen: dict = {}

    async def spawn(self, config):
        MockRunner.spawn_called = True
        MockRunner.last_env = dict(config.env)
        return SandboxHandle(
            sandbox_id="sandbox_test", api_url="http://mock:8000",
            live_view_url="http://mock:6080/vnc.html?autoconnect=1",
            runner_kind="mock", live_view_password=PASSWORD,
        )

    async def execute_plan(self, handle, plan_dict, **kwargs):
        # The run is RUNNING here: inspect exactly what is persisted.
        from app.services.live_view import with_password
        from app.services.run_repo import get_repository

        run_id = MockRunner.last_env["RUN_ID"]
        row = await _row(run_id)
        seen["column_url"] = row.live_view_url
        seen["payload"] = json.dumps(row.payload)
        seen["secret"] = row.live_view_secret
        run = await get_repository().get_run(run_id)
        seen["owner_url"] = (await with_password(run)).live_view_url
        return MockRunner.response

    monkeypatch.setattr(MockRunner, "spawn", spawn)
    monkeypatch.setattr(MockRunner, "execute_plan", execute_plan)

    _seed_approved_plan(client)
    auto = client.post("/automations", json={"name": "A", "plan_id": "plan_e2e"}).json()
    run = client.post(f"/automations/{auto['id']}/run").json()

    # While live: nothing plaintext at rest, owner view has the password.
    assert PASSWORD not in seen["column_url"]
    assert PASSWORD not in seen["payload"]
    assert seen["secret"] and PASSWORD.encode() not in seen["secret"]
    assert seen["owner_url"].endswith(f"&password={PASSWORD}")

    # After the run: ciphertext wiped, API returns the bare URL.
    row = asyncio.run(_row(run["id"]))
    assert row.live_view_secret is None
    final = client.get(f"/runs/{run['id']}").json()
    assert final["status"] == "completed"
    assert final["live_view_url"] == "http://mock:6080/vnc.html?autoconnect=1"
    listed = client.get("/runs").json()
    assert all(PASSWORD not in (r.get("live_view_url") or "") for r in listed)


def test_local_docker_handle_keeps_password_out_of_url(monkeypatch):
    from app.services.sandbox import local_docker
    from app.services.sandbox.base import SpawnConfig

    class Done:
        returncode, stdout, stderr = 0, "container123\n", ""

    monkeypatch.setattr(local_docker.subprocess, "run", lambda *a, **k: Done())
    handle = asyncio.run(local_docker.LocalDockerRunner().spawn(SpawnConfig(env={})))

    assert handle.live_view_password
    assert "password" not in handle.live_view_url
    assert handle.live_view_password not in handle.live_view_url


def test_migration_strips_password_from_old_urls():
    mig = importlib.import_module("app.db.migrations.versions.0005_run_live_view_secret")
    assert mig._strip_password(
        "http://localhost:6080/vnc.html?autoconnect=1&password=abc12345"
    ) == "http://localhost:6080/vnc.html?autoconnect=1"
    assert mig._strip_password(None) is None
    assert mig._strip_password("http://x/vnc.html") == "http://x/vnc.html"

