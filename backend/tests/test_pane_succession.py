"""Pane succession: closing a pane that a "<name>-續" pane took over hands its identity on.

Reproduces steps 4-6 of the 2026-12-09 manual rescue (plan 0-2-55_72703f, note n1 A): once
the old pane is closed with its successor on screen, Navide moves the children, the scheduled
jobs, the chat binding and the commander identity itself, and the window gets the successor
named in the answer (to move the queue and give it the old name).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, pane_succession
from agent_team_backend.projects import Project, ProjectStore

OLD = "ddccc465-68f2-4c93-bbfd-fd53afd50f09"
HEIR = "a1b2c3d4-0000-4000-8000-000000000001"
CHILD = "c0c0c0c0-0000-4000-8000-000000000002"
ROOT = "r0r0r0r0-0000-4000-8000-000000000003"


@pytest.fixture(autouse=True)
def _clean_registry():
    agent_messaging._reset_for_test()
    yield
    agent_messaging._reset_for_test()


def _ws(tmp_path: Path) -> str:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    return str(ws)


def _seed(store: ProjectStore, ws: str) -> None:
    store.record_manual_pane_spawn(ws, pane_id=ROOT, agent="claude")
    store.record_manual_pane_spawn(ws, pane_id=OLD, agent="claude", session_id="sess-old", spawned_by=ROOT)
    store.record_manual_pane_spawn(ws, pane_id=HEIR, agent="claude", session_id="sess-new")
    store.record_manual_pane_spawn(ws, pane_id=CHILD, agent="claude", spawned_by=OLD, opened_by=OLD)


def _panes(store: ProjectStore, ws: str) -> dict[str, Any]:
    return {p.pane_id: p for p in store.peek(ws).panes}


# --- the store ------------------------------------------------------------------


def test_a_close_with_a_successor_hands_it_the_children_and_names_it(tmp_path) -> None:
    store, ws = ProjectStore(), _ws(tmp_path)
    _seed(store, ws)
    store.record_manual_pane_unspawn(ws, pane_id=OLD, successor=HEIR)
    panes = _panes(store, ws)
    assert panes[OLD].spawn_status == "removed" and panes[OLD].succeeded_by == HEIR
    assert panes[CHILD].spawned_by == HEIR  # not the grandparent
    again = Project.from_dict(store.peek(ws).to_dict())
    assert {p.pane_id: p.succeeded_by for p in again.panes}[OLD] == HEIR


def test_a_close_without_a_successor_is_as_before(tmp_path) -> None:
    store, ws = ProjectStore(), _ws(tmp_path)
    _seed(store, ws)
    store.record_manual_pane_unspawn(ws, pane_id=OLD)
    panes = _panes(store, ws)
    assert panes[OLD].succeeded_by == "" and panes[CHILD].spawned_by == ROOT
    assert "succeeded_by" not in store.peek(ws).to_dict()["panes"][0]


def test_a_late_successor_takes_back_the_children_the_closed_pane_opened(tmp_path) -> None:
    store, ws = ProjectStore(), _ws(tmp_path)
    _seed(store, ws)
    store.record_manual_pane_unspawn(ws, pane_id=OLD)
    assert store.record_late_succession(ws, closed_pane_id=OLD, successor=HEIR)
    panes = _panes(store, ws)
    assert panes[OLD].succeeded_by == HEIR and panes[CHILD].spawned_by == HEIR
    # Only once: a second claim finds it taken over already.
    assert not store.record_late_succession(ws, closed_pane_id=OLD, successor=ROOT)


# --- who the successor is -------------------------------------------------------


def test_the_successor_is_the_live_realized_dash_xu_pane_of_the_same_workspace(tmp_path) -> None:
    ws = _ws(tmp_path)
    agent_messaging.register(OLD, "漫遊指揮", ws, agent_key="claude")
    agent_messaging.register(HEIR, "漫遊指揮-續", ws, agent_key="claude")
    assert pane_succession.find_successor(OLD, ws).pane_id == HEIR


@pytest.mark.parametrize("case", ["placeholder", "other-workspace", "offline", "other-name", "two"])
def test_no_successor_is_guessed(tmp_path, case: str) -> None:
    ws = _ws(tmp_path)
    agent_messaging.register(OLD, "漫遊指揮", ws, agent_key="claude")
    other = str(tmp_path / "other")
    agent_messaging.register(
        HEIR, "漫遊指揮-續" if case != "other-name" else "漫遊指揮-2",
        other if case == "other-workspace" else ws, agent_key="claude",
        realized=case != "placeholder",
    )
    if case == "offline":
        agent_messaging._PANES[HEIR].offline_since = 1.0
    if case == "two":
        agent_messaging.register(CHILD, "漫遊指揮-續2", ws, agent_key="claude")
        agent_messaging._PANES[HEIR].name = "漫遊指揮-續3"
    assert pane_succession.find_successor(OLD, ws) is None


def test_a_closed_pane_is_found_by_name_only_while_recent_and_not_taken_over(tmp_path) -> None:
    store, ws = ProjectStore(), _ws(tmp_path)
    _seed(store, ws)
    store.rename_pane(ws, pane_id=OLD, custom_name="漫遊指揮")
    store.record_manual_pane_unspawn(ws, pane_id=OLD)
    project = store.peek(ws)
    assert pane_succession.find_closed_by_name(project, "漫遊指揮", HEIR).pane_id == OLD
    late = datetime.now(timezone.utc) + timedelta(seconds=pane_succession.LATE_SUCCESSION_WINDOW_S + 60)
    assert pane_succession.find_closed_by_name(project, "漫遊指揮", HEIR, now=late) is None


# --- the window's close ---------------------------------------------------------


class _WS:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


class _Terminals:
    def live_session_ids_for_pane(self, pane_id: str) -> list[str]:
        return []

    async def kill(self, session_id: str, force: bool = False) -> None:
        pass


@pytest.fixture
def handed(monkeypatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def hand_over(ws, old, new, **kw):
        calls.append({"ws": ws, "from": old, "to": new, **kw})
        return {"binding": False}

    monkeypatch.setattr(pane_succession, "hand_over", hand_over)
    return calls


async def _close(ws: str, pane_id: str) -> dict[str, Any]:
    sock = _WS()
    session = app.Session(sock)  # type: ignore[arg-type]
    session.terminals = _Terminals()  # type: ignore[assignment]
    await app.handle_message(session, {"id": "m1", "type": "manual_pane.unspawn",
                                       "payload": {"workspace_path": ws, "pane_id": pane_id}})
    return sock.sent[-1]["payload"]


async def test_closing_a_pane_with_its_dash_xu_on_screen_hands_everything_over(tmp_path, handed) -> None:
    ws = _ws(tmp_path)
    _seed(app.project_store, ws)
    agent_messaging.register(OLD, "漫遊指揮", ws, agent_key="claude")
    agent_messaging.register(HEIR, "漫遊指揮-續", ws, agent_key="claude")
    answer = await _close(ws, OLD)
    # binding_moved false: the window parks the closed pane's binding as for any close.
    assert answer["successor"] == {"pane_id": HEIR, "name": "漫遊指揮-續", "binding_moved": False}
    assert handed == [{"ws": ws, "from": OLD, "to": HEIR, "from_name": "漫遊指揮", "to_name": "漫遊指揮-續",
                       "from_session_id": "sess-old", "to_session_id": "sess-new"}]
    panes = _panes(app.project_store, ws)
    assert panes[OLD].succeeded_by == HEIR and panes[CHILD].spawned_by == HEIR


async def test_closing_a_pane_with_no_successor_hands_nothing_over(tmp_path, handed) -> None:
    ws = _ws(tmp_path)
    _seed(app.project_store, ws)
    agent_messaging.register(OLD, "漫遊指揮", ws, agent_key="claude")
    answer = await _close(ws, OLD)
    assert "successor" not in answer and handed == []


async def test_reopening_a_taken_over_session_does_not_take_its_jobs(tmp_path, monkeypatch) -> None:
    # The 11:08 rebuild inherited all ten jobs because it resumed the old session.
    from agent_team_backend import scheduler

    ws = _ws(tmp_path)
    _seed(app.project_store, ws)
    app.project_store.record_manual_pane_unspawn(ws, pane_id=OLD, successor=HEIR)
    inherited: list[Any] = []

    async def inherit_owner(lineage, pane_id, session_id):
        inherited.append(lineage)
        return []

    async def rebind(*a, **kw):
        return []

    monkeypatch.setattr(scheduler, "get_service", lambda: SimpleNamespace(
        inherit_owner=inherit_owner, rebind_after_rebuild=rebind))
    sock = _WS()
    session = app.Session(sock)  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "m2", "type": "manual_pane.spawn", "payload": {
        "workspace_path": ws, "pane_id": "rebuilt-1", "agent": "claude", "session_id": "sess-old"}})
    assert inherited == []


# --- a rename back --------------------------------------------------------------


async def test_renaming_a_pane_back_to_a_closed_panes_name_takes_it_over(tmp_path, handed) -> None:
    ws = _ws(tmp_path)
    _seed(app.project_store, ws)
    app.project_store.rename_pane(ws, pane_id=OLD, custom_name="漫遊指揮")
    app.project_store.record_manual_pane_unspawn(ws, pane_id=OLD)
    agent_messaging.register(HEIR, "漫遊指揮-續", ws, agent_key="claude")
    sock = _WS()
    session = app.Session(sock)  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "m3", "type": "project.rename_pane", "payload": {
        "workspace_path": ws, "pane_id": HEIR, "custom_name": "漫遊指揮"}})
    assert [(c["from"], c["to"]) for c in handed] == [(OLD, HEIR)]
    assert _panes(app.project_store, ws)[OLD].succeeded_by == HEIR


async def test_a_name_carried_in_at_open_takes_nothing_over(tmp_path, handed) -> None:
    ws = _ws(tmp_path)
    _seed(app.project_store, ws)
    app.project_store.rename_pane(ws, pane_id=OLD, custom_name="漫遊指揮")
    app.project_store.record_manual_pane_unspawn(ws, pane_id=OLD)
    agent_messaging.register(HEIR, "漫遊指揮", ws, agent_key="claude")
    sock = _WS()
    session = app.Session(sock)  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "m4", "type": "project.rename_pane", "payload": {
        "workspace_path": ws, "pane_id": HEIR, "custom_name": "漫遊指揮", "initial": True}})
    assert handed == []


# --- what is handed over --------------------------------------------------------


async def test_hand_over_moves_jobs_binding_and_commander(monkeypatch) -> None:
    from agent_team_backend import channels, scheduler, ws_handlers

    calls: list[Any] = []

    async def rebind(old, new, old_sid, new_sid, **kw):
        calls.append(("jobs", old, new, kw))
        return ["job-1"]

    class _Manager:
        async def hand_over(self, old, new, **kw):
            calls.append(("binding", old, new, kw))
            return {"ok": True, "moved": True}

    async def follow(pane_id, former):
        calls.append(("commander", pane_id, former))

    monkeypatch.setattr(scheduler, "get_service", lambda: SimpleNamespace(rebind_after_rebuild=rebind))
    monkeypatch.setattr(channels, "get_manager", lambda: _Manager())
    monkeypatch.setattr(ws_handlers, "_commander_follow_rebuild", follow)
    summary = await pane_succession.hand_over("/ws", OLD, HEIR, from_name="漫遊指揮", to_name="漫遊指揮-續")
    assert summary == {"from": OLD, "to": HEIR, "jobs": ["job-1"], "binding": True}
    assert calls == [
        ("jobs", OLD, HEIR, {"succession": True}),
        ("binding", OLD, HEIR, {"from_name": "漫遊指揮", "to_name": "漫遊指揮-續"}),
        ("commander", HEIR, [OLD]),
    ]


def test_a_child_that_would_loop_through_the_heir_moves_up_a_level(tmp_path) -> None:
    # old → A → heir: A cannot go under heir (heir is under A).
    store, ws = ProjectStore(), _ws(tmp_path)
    store.record_manual_pane_spawn(ws, pane_id=ROOT, agent="claude")
    store.record_manual_pane_spawn(ws, pane_id=OLD, agent="claude", spawned_by=ROOT)
    store.record_manual_pane_spawn(ws, pane_id=CHILD, agent="claude", spawned_by=OLD)
    store.record_manual_pane_spawn(ws, pane_id=HEIR, agent="claude", spawned_by=CHILD)
    store.record_manual_pane_unspawn(ws, pane_id=OLD, successor=HEIR)
    panes = _panes(store, ws)
    assert panes[CHILD].spawned_by == ROOT and panes[HEIR].spawned_by == CHILD


def test_the_heir_among_the_children_takes_the_closed_panes_parent(tmp_path) -> None:
    store, ws = ProjectStore(), _ws(tmp_path)
    store.record_manual_pane_spawn(ws, pane_id=ROOT, agent="claude")
    store.record_manual_pane_spawn(ws, pane_id=OLD, agent="claude", spawned_by=ROOT)
    store.record_manual_pane_spawn(ws, pane_id=HEIR, agent="claude", spawned_by=OLD)
    store.record_manual_pane_unspawn(ws, pane_id=OLD, successor=HEIR)
    assert _panes(store, ws)[HEIR].spawned_by == ROOT
