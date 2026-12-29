"""PaneRecord.routing: cli_open_agent(category=...)'s pick, kept for the badge.

The pane header shows how a category picked the pane's CLI. Before this field
the badge was session-only and vanished on a window reload; now it rides the
pane record. A record without routing must serialize exactly as before.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app
from agent_team_backend.projects import PaneRecord, Project, ProjectStore

ROUTING = {
    "category": "deep",
    "layer": "project",
    "rank": 2,
    "skipped": [{"rank": 1, "agent": "codex", "model": "", "effort": "", "account": "", "reason": "no-quota"}],
    "overridden": [],
    "agent": "claude",
}


def _pane(store: ProjectStore, ws: str, pane_id: str) -> PaneRecord:
    project = store.peek(ws)
    assert project is not None
    return next(p for p in project.panes if p.pane_id == pane_id)


def test_routing_survives_a_fresh_store_reload(tmp_path: Path) -> None:
    ws = str(tmp_path)
    ProjectStore().record_manual_pane_spawn(ws, pane_id="p1", agent="claude", routing=ROUTING)

    assert _pane(ProjectStore(), ws, "p1").routing == ROUTING


def test_respawn_without_routing_keeps_the_recorded_pick(tmp_path: Path) -> None:
    ws = str(tmp_path)
    store = ProjectStore()
    store.record_manual_pane_spawn(ws, pane_id="p1", agent="claude", routing=ROUTING)
    # A restore re-keys the record onto a new pane id and passes no routing.
    store.record_manual_pane_spawn(ws, pane_id="p2", previous_pane_id="p1", agent="claude")

    assert _pane(ProjectStore(), ws, "p2").routing == ROUTING


def test_record_without_routing_serializes_as_before(tmp_path: Path) -> None:
    ws = str(tmp_path)
    store = ProjectStore()
    store.record_manual_pane_spawn(ws, pane_id="p1", agent="claude")
    project = store.peek(ws)
    assert project is not None

    pane = project.to_dict()["panes"][0]
    assert "routing" not in pane
    # Same keys a record had before the field existed.
    # The others left out are left out while empty too.
    expected = {f for f in PaneRecord.__dataclass_fields__} - {
        "surface", "window_kind", "routing", "succeeded_by", "copied_from", "copied_at", "kept_over", "moved_from",
        "chosen_session", "session_before", "started_over"}
    assert set(pane) == expected
    assert Project.from_dict(project.to_dict()).panes[0].routing is None


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def _spawn(ws: str, routing: Any) -> dict[str, Any]:
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    await app.handle_message(session, {
        "id": "m1",
        "type": "manual_pane.spawn",
        "payload": {"workspace_path": ws, "pane_id": "P1", "agent": "claude",
                    "origin": "mcp", "routing": routing},
    })
    return session.websocket.sent[0]["payload"]["project"]["panes"][0]  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_spawn_handler_records_routing(tmp_path: Path) -> None:
    assert (await _spawn(str(tmp_path), ROUTING))["routing"] == ROUTING


@pytest.mark.asyncio
async def test_spawn_handler_ignores_a_non_object_routing(tmp_path: Path) -> None:
    assert (await _spawn(str(tmp_path), "deep"))["routing"] is None
