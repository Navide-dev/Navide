"""Per-pane favorite (is_favorite): the heart that puts a pane in its
workspace's favorites view. It lives on PaneRecord, so it is kept per workspace
and survives a restart, which re-keys the record to a new pane id.

Same shape as is_muted: one bool on the record, one store setter, one WS
handler. A favorite is only a way of looking at panes: the record's run group
is untouched.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app
from agent_team_backend.projects import PaneRecord, ProjectStore


@pytest.fixture
def store_ws(tmp_path: Path) -> tuple[ProjectStore, str]:
    return ProjectStore(), str(tmp_path)


def test_is_favorite_defaults_false() -> None:
    assert PaneRecord(pane_id="x").is_favorite is False


def test_set_pane_favorite_round_trips(store_ws: tuple[ProjectStore, str]) -> None:
    store, ws = store_ws
    store.record_manual_pane_spawn(ws, pane_id="p1", agent="claude")
    store.set_pane_favorite(ws, pane_id="p1", is_favorite=True)
    assert ProjectStore().peek(ws).panes[0].is_favorite is True
    store.set_pane_favorite(ws, pane_id="p1", is_favorite=False)
    assert ProjectStore().peek(ws).panes[0].is_favorite is False


def test_set_pane_favorite_unknown_pane_is_a_noop(store_ws: tuple[ProjectStore, str]) -> None:
    store, ws = store_ws
    store.record_manual_pane_spawn(ws, pane_id="p1", agent="claude")
    store.set_pane_favorite(ws, pane_id="ghost", is_favorite=True)
    assert [p.is_favorite for p in ProjectStore().peek(ws).panes] == [False]


def test_favorite_leaves_the_run_group_alone(store_ws: tuple[ProjectStore, str]) -> None:
    store, ws = store_ws
    store.record_manual_pane_spawn(ws, pane_id="p1", agent="claude", run_group_id="g1")
    store.set_pane_favorite(ws, pane_id="p1", is_favorite=True)
    pane = ProjectStore().peek(ws).panes[0]
    assert pane.run_group_id == "g1"
    assert pane.is_muted is False


def test_favorite_survives_the_restart_rekey(store_ws: tuple[ProjectStore, str]) -> None:
    store, ws = store_ws
    store.record_manual_pane_spawn(ws, pane_id="p1", agent="claude", session_id="s1")
    store.set_pane_favorite(ws, pane_id="p1", is_favorite=True)
    store.record_manual_pane_spawn(ws, pane_id="p2", previous_pane_id="p1", agent="claude", session_id="s1")
    panes = ProjectStore().peek(ws).panes
    assert [(p.pane_id, p.is_favorite) for p in panes] == [("p2", True)]


def test_favorites_are_kept_per_workspace(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    store = ProjectStore()
    store.record_manual_pane_spawn(str(a), pane_id="p1", agent="claude")
    store.record_manual_pane_spawn(str(b), pane_id="p2", agent="claude")
    store.set_pane_favorite(str(a), pane_id="p1", is_favorite=True)
    store.set_pane_favorite(str(b), pane_id="p1", is_favorite=True)
    assert ProjectStore().peek(str(a)).panes[0].is_favorite is True
    assert ProjectStore().peek(str(b)).panes[0].is_favorite is False


def test_records_written_before_the_field_load_unfavorited(store_ws: tuple[ProjectStore, str]) -> None:
    store, ws = store_ws
    store.record_manual_pane_spawn(ws, pane_id="p1", agent="claude")
    project = store.load_or_create(ws)
    raw = project.to_dict()
    del raw["panes"][0]["is_favorite"]
    loaded = type(project).from_dict(raw)
    assert loaded.panes[0].is_favorite is False


# ── WS handler ───────────────────────────────────────────────────────────────


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


def _session() -> "app.Session":
    return app.Session(FakeWebSocket())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_handler_persists_and_acks(tmp_path: Path) -> None:
    ws = str(tmp_path)
    await app.handle_message(_session(), {
        "id": "m0",
        "type": "manual_pane.spawn",
        "payload": {"workspace_path": ws, "pane_id": "P1", "agent": "claude", "command": "claude"},
    })
    session = _session()
    await app.handle_message(session, {
        "id": "m1",
        "type": "project.set_pane_favorite",
        "payload": {"workspace_path": ws, "pane_id": "P1", "is_favorite": True},
    })
    reply = session.websocket.sent[0]  # type: ignore[attr-defined]
    assert reply["ok"] is True
    assert ProjectStore().peek(ws).panes[0].is_favorite is True


@pytest.mark.asyncio
async def test_handler_ignores_an_empty_address(tmp_path: Path) -> None:
    session = _session()
    await app.handle_message(session, {
        "id": "m1",
        "type": "project.set_pane_favorite",
        "payload": {"workspace_path": "", "pane_id": "", "is_favorite": True},
    })
    reply = session.websocket.sent[0]  # type: ignore[attr-defined]
    assert reply["ok"] is True
