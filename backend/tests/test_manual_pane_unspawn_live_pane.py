"""manual_pane.unspawn must never take down another live pane.

2026-12-08: two panes resumed one Claude session. A rebuild retired the first
pane's record and the resume-id dedup killed its PTY, so the first pane was an
exited card with no record. Closing it (cli_close_agent) sent
manual_pane.unspawn with the shared session id; the store found no record under
the pane id, fell back to the session id, matched the OTHER pane's record —
the caller's own — and the handler swept that pane's live PTY.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app

CLOSED = "3d878dfe-06c7-4714-8ed1-680d9f1ae1b2"
CALLER = "a9125b35-3bf3-4415-86d1-e8ede18c86a3"
SHARED_SESSION = "5bfac646-28f8-403e-94d9-84edffc6e21c"


class FakeWebSocket:
    async def send_json(self, payload: dict[str, Any]) -> None:
        pass


class _Term:
    def __init__(self, term_id: str, pane_id: str) -> None:
        self.id = term_id
        self.pane_id = pane_id
        self.closed = False


class FakeTerminals:
    def __init__(self, terms: list[_Term]) -> None:
        self._terms = terms
        self.killed: list[str] = []

    def live_session_ids_for_pane(self, pane_id: str) -> list[str]:
        return [t.id for t in self._terms if t.pane_id == pane_id and not t.closed]

    async def kill(self, session_id: str, force: bool = False) -> None:
        self.killed.append(session_id)
        for term in self._terms:
            if term.id == session_id:
                term.closed = True


@pytest.fixture(autouse=True)
def _clean_registry():
    agent_messaging._reset_for_test()
    yield
    agent_messaging._reset_for_test()


def _session(terminals: FakeTerminals) -> app.Session:
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    session.terminals = terminals  # type: ignore[assignment]
    return session


async def _unspawn(session: app.Session, ws: str, pane_id: str, session_id: str) -> None:
    await app.handle_message(session, {
        "id": "m1",
        "type": "manual_pane.unspawn",
        "payload": {"workspace_path": ws, "pane_id": pane_id, "session_id": session_id},
    })


@pytest.mark.asyncio
async def test_closing_a_recordless_pane_spares_the_live_pane_sharing_its_session(
    tmp_path: Path,
) -> None:
    ws = str(tmp_path / "ws")
    Path(ws).mkdir()
    # Both panes are on screen; only the caller still has a record and a PTY.
    agent_messaging.register(CLOSED, "Navide指揮-2", ws, agent_key="claude")
    agent_messaging.register(CALLER, "Navide指揮", ws, agent_key="claude")
    app.project_store.record_manual_pane_spawn(
        ws, pane_id=CALLER, agent="claude", session_id=SHARED_SESSION,
    )
    terminals = FakeTerminals([_Term("t-caller", CALLER)])

    await _unspawn(_session(terminals), ws, CLOSED, SHARED_SESSION)

    assert terminals.killed == []
    status = {p.pane_id: p.spawn_status for p in app.project_store.peek(ws).panes}
    assert status[CALLER] == "spawned"


@pytest.mark.asyncio
async def test_the_session_fallback_still_retires_and_sweeps_a_drifted_record(
    tmp_path: Path,
) -> None:
    # The case the fallback exists for: the record carries an old pane id the
    # closing pane used to have. It is still retired and its PTY still swept,
    # while an unrelated pane on screen is left alone.
    ws = str(tmp_path / "ws")
    Path(ws).mkdir()
    agent_messaging.register("pane-current", "worker", ws, agent_key="claude")
    agent_messaging.register("pane-other", "other", ws, agent_key="claude")
    app.project_store.record_manual_pane_spawn(
        ws, pane_id="pane-drifted", agent="claude", session_id="sess-d",
    )
    terminals = FakeTerminals([
        _Term("t-current", "pane-current"),
        _Term("t-drifted", "pane-drifted"),
        _Term("t-other", "pane-other"),
    ])

    await _unspawn(_session(terminals), ws, "pane-current", "sess-d")

    assert sorted(terminals.killed) == ["t-current", "t-drifted"]
    status = {p.pane_id: p.spawn_status for p in app.project_store.peek(ws).panes}
    assert status["pane-drifted"] == "removed"
