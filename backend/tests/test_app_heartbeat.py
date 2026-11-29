"""The main process' heartbeat and the one notice when it stops (app_heartbeat).

2026-11-29: macOS suspended Navide's main process under swap exhaustion and the
window froze for ten hours while the backend kept running unaware.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from agent_team_backend import app as app_module
from agent_team_backend import app_heartbeat as hb
from agent_team_backend.app import app

SILENT = hb.SILENT_AFTER_S


@pytest.fixture(autouse=True)
def _fresh():
    hb._reset_for_tests()
    yield
    hb._reset_for_tests()


def test_a_main_process_that_never_beat_is_never_reported() -> None:
    # Dev web mode, an older app, the test suite: no beat, no watch.
    assert hb.due(10_000.0) is None


def test_silence_is_reported_once_and_the_next_beat_rearms() -> None:
    hb.beat(100.0)
    assert hb.due(100.0 + SILENT - 1) is None
    assert hb.due(100.0 + SILENT) == pytest.approx(SILENT)
    assert hb.due(100.0 + SILENT + 600) is None  # once per silence
    hb.beat(1_000.0)
    assert hb.due(1_000.0 + SILENT - 1) is None
    assert hb.due(1_000.0 + SILENT) == pytest.approx(SILENT)


def test_a_stalled_backend_restarts_the_count() -> None:
    # Beats queued behind a stuck backend are not the app's silence.
    hb.beat(100.0)
    hb.backend_stalled(200.0)
    assert hb.due(200.0 + SILENT - 1) is None
    assert hb.due(200.0 + SILENT) == pytest.approx(100.0 + SILENT)


async def test_the_watch_logs_and_tells_the_main_bot_once(monkeypatch, caplog) -> None:
    told: list[int] = []

    class Manager:
        async def notify_app_unresponsive(self, minutes: int) -> None:
            told.append(minutes)

    monkeypatch.setattr("agent_team_backend.channels.get_manager", lambda: Manager())
    clock = [1_000.0]
    monkeypatch.setattr(hb.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(hb, "TICK_S", 0.0)
    hb.beat()
    clock[0] += SILENT + 60
    caplog.set_level("WARNING", logger="agent_team_backend.app_heartbeat")
    task = asyncio.create_task(hb._loop())
    for _ in range(20):
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert told == [3]
    assert sum("main heartbeat missing" in r.message for r in caplog.records) == 1


def test_the_route_takes_a_beat_only_with_the_host_token(monkeypatch) -> None:
    monkeypatch.setattr(app_module, "_HOST_SESSION_TOKEN", "host-" + "secret")
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.post("/app/heartbeat").status_code == 403
    assert client.post("/app/heartbeat", headers={"authorization": "Bearer wrong"}).status_code == 403
    assert hb._last_beat is None
    ok = client.post("/app/heartbeat", headers={"authorization": "Bearer host-" + "secret"})
    assert ok.status_code == 200
    assert hb._last_beat is not None
