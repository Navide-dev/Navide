from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app

# A reload rebuilds every pane, and the new renderer starts with no idea when
# each CLI last spoke: its activity clock starts at 0, which idle reclaim reads
# as "never touched" and keeps the pane forever. The backend has the answer
# (the output stall probe's clock), so reattach reports how long each survivor
# has been silent.


class RecordingSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


class FakeTerminals:
    def __init__(self, last_output: dict[str, float]) -> None:
        self._sessions = {
            i: SimpleNamespace(id=i, closed=False, cwd="/", metadata={}, agent_key="claude")
            for i in ("sess-a", "sess-b")
        }
        self._last_output_at = last_output

    def get(self, session_id: str) -> SimpleNamespace | None:
        return self._sessions.get(session_id)

    def force_redraw(self, *_args: Any, **_kwargs: Any) -> None:
        return None


@pytest.fixture(autouse=True)
def clean_owners() -> None:
    app._PTY_OWNERS.clear()
    yield
    app._PTY_OWNERS.clear()


async def reattach(last_output: dict[str, float], ids: list[str]) -> dict[str, Any]:
    session = app.Session(RecordingSocket())  # type: ignore[arg-type]
    session.terminals = FakeTerminals(last_output)  # type: ignore[assignment]
    await app.handle_message(
        session,
        {"id": "r1", "type": "terminal.reattach", "payload": {"terminal_session_ids": ids}},
    )
    return session.websocket.sent[-1]["payload"]  # type: ignore[attr-defined,no-any-return]


@pytest.mark.asyncio
async def test_reports_how_long_each_survivor_has_been_silent() -> None:
    now = time.monotonic()
    payload = await reattach({"sess-a": now - 600.0, "sess-b": now - 5.0}, ["sess-a", "sess-b"])
    idle = payload["output_idle_ms"]
    assert 600_000 <= idle["sess-a"] < 610_000
    assert 5_000 <= idle["sess-b"] < 15_000


@pytest.mark.asyncio
async def test_leaves_out_dead_ids_and_ids_with_no_clock() -> None:
    now = time.monotonic()
    payload = await reattach({"sess-a": now - 60.0}, ["sess-a", "sess-b", "sess-gone"])
    assert set(payload["output_idle_ms"]) == {"sess-a"}
