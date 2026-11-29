"""An account switch restarts a pane "in place": rebuildPaneViaResume kills the CLI
and spawns a replacement with ``--resume <same session id>`` under a NEW pane id.
Everything keyed by the old id has to follow it (11-30: a scheduled Podcast job
was missed because a pane id changed and the schedule did not follow).

These tests replay, over the real ws handlers, the frames the renderer sends for
one rebuild old -> new (App.vue rebuildPaneViaResume / onKill / spawnPane):

1. ``agent_msg.unregister`` old            (onKill -> unregisterPaneMessaging)
2. ``agent_msg.unregister`` old            (spawnPane, keepPersisted)
3. ``agent_msg.register`` new, same name, ``former_pane_ids`` = pane.formerPaneIds
   (rebuildPaneViaResume passes none, so [])
4. ``channels.rebind`` old -> new          (useChannels.paneReplaced)
5. ``manual_pane.spawn`` new, ``previous_pane_id`` = old, same session id

and then check each consumer: the scheduler, inter-CLI messaging, the commander
dispatch tree, chat bindings, and Turn Stats / rich.history.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, message_routing
from agent_team_backend import scheduler as sched_mod
from agent_team_backend.commander_service import CommanderService
from agent_team_backend.commander_store import CommanderStore
from agent_team_backend.db import Database
from agent_team_backend.log_readers.base import ActivityEvent, LogReader, TurnCall, TurnUsage
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.scheduler import SchedulerService
from agent_team_backend.scheduler_store import SchedulerStore
from agent_team_backend.tokens_store import TokensStore

OLD = "old-pane-1"
NEW = "new-pane-2"
SESSION = "sess-podcast"
NAME = "Podcast"

#: The renderer's rebuild declares the old id as a former id of the replacement
#: (App.vue rebuildPaneViaResume: formerPaneIds: [paneId]), as a restore does.
REBUILD_FORMER_IDS: tuple[str, ...] = (OLD,)

class FakeWs:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def ws_call(window: app.Session, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    await app.handle_message(window, {"id": "m", "type": kind, "payload": payload})
    return window.websocket.sent[-1]  # type: ignore[attr-defined]


async def open_pane(window: app.Session, ws: str, pane_id: str = OLD) -> None:
    await ws_call(window, "manual_pane.spawn", {
        "workspace_path": ws, "pane_id": pane_id, "agent": "claude", "command": "claude",
        "session_id": SESSION,
    })
    await ws_call(window, "agent_msg.register", {
        "pane_id": pane_id, "name": NAME, "workspace_path": ws, "agent_key": "claude",
    })


async def rebuild(window: app.Session, ws: str, *, old: str = OLD, new: str = NEW,
                  former: tuple[str, ...] = REBUILD_FORMER_IDS) -> None:
    """The backend frames of one rebuildPaneViaResume, in the renderer's order
    (channels.rebind is driven by the chat test itself)."""
    await ws_call(window, "agent_msg.unregister", {"pane_id": old})
    await ws_call(window, "agent_msg.unregister", {"pane_id": old})
    await ws_call(window, "agent_msg.register", {
        "pane_id": new, "name": NAME, "workspace_path": ws, "agent_key": "claude",
        "former_pane_ids": list(former),
    })
    await ws_call(window, "manual_pane.spawn", {
        "workspace_path": ws, "pane_id": new, "previous_pane_id": old, "agent": "claude",
        "command": f"claude --resume {SESSION}", "session_id": SESSION,
    })


@pytest.fixture
def ws(tmp_path: Path) -> str:
    path = tmp_path / "proj"
    path.mkdir()
    return str(path)


@pytest.fixture
async def window():
    agent_messaging._reset_for_test()
    app._SESSIONS.clear()
    session = app.Session(FakeWs())  # type: ignore[arg-type]
    app._SESSIONS.add(session)
    yield session
    app._SESSIONS.clear()
    agent_messaging._reset_for_test()


# ── 1. scheduler ────────────────────────────────────────────────────────────


class Bridge(sched_mod.LiveBridge):
    """The live bridge, minus the usage cache (no vendor reading in a test)."""

    async def budget_limited(self, action: dict[str, Any]) -> bool:
        return False


@pytest.fixture
def scheduler(tmp_path: Path, monkeypatch, window):
    db = Database(tmp_path / "sched.db")

    async def notify(jobs: list) -> None:
        pass

    service = SchedulerService(SchedulerStore(db), clock=lambda: 1_800_000_000.0,
                               bridge=Bridge(), notify=notify)
    monkeypatch.setattr(sched_mod, "_service", service)
    sent: list[dict[str, Any]] = []

    async def fake_send(caller, to, text, **kwargs):
        """cli_send's own resolution (id through the alias table, name through
        message_routing), recording which pane it reached; nothing is typed."""
        pane_id = kwargs.get("pane_id") or ""
        if pane_id:
            result = agent_messaging.resolve_pane_id("", pane_id)
            pane = result.pane
        else:
            pane = message_routing.route("", to).pane
        sent.append({"to": to, "pane_id": pane_id, "reached": pane.pane_id if pane else ""})
        if pane is None:
            return {"ok": False, "error": "unknown target", "error_code": "unknown-pane-id"}
        return {"ok": True, "msg_key": "k1", "status": "delivered"}

    async def no_wake(pane_id, workspace_path, session_id):
        return {"ok": False, "code": "no-window"}

    from agent_team_backend import channels

    monkeypatch.setattr(mcp, "_send", fake_send)
    monkeypatch.setattr(channels, "wake_pane", no_wake)
    yield {"service": service, "sent": sent}
    db.close()


async def fire(service: SchedulerService, job_id: str) -> dict[str, Any]:
    assert (await service.run_now(job_id))["ok"] is True
    for task, _manual in list(service._runs.values()):  # noqa: SLF001
        await task
    return await service.store.get_job(job_id)


def job_def(name: str, **target: str) -> dict[str, Any]:
    return {"name": name, "schedule": {"kind": "every", "every_ms": 3_600_000},
            "action": {"kind": "message", "text": "record the podcast", **target}}


async def test_scheduler_pane_id_job_follows_the_rebuild(scheduler, window, ws) -> None:
    service = scheduler["service"]
    await open_pane(window, ws)
    job = (await service.upsert(job_def("podcast", workspace=ws, pane_id=OLD)))["job"]
    await rebuild(window, ws)
    stored = await service.store.get_job(job["id"])
    assert stored["action"]["pane_id"] == NEW
    assert stored["state"]["rebound_from"] == OLD
    fired = await fire(service, job["id"])
    assert scheduler["sent"][-1] == {"to": "", "pane_id": NEW, "reached": NEW}
    assert fired["state"]["last_status"] == "ok"


async def test_scheduler_pane_name_job_reaches_the_new_pane(scheduler, window, ws) -> None:
    """A name-targeted job is resolved by name at fire time, so it never stores
    an id: after the rebuild (name unchanged) the name names the new pane."""
    service = scheduler["service"]
    await open_pane(window, ws)
    job = (await service.upsert(job_def("podcast-by-name", workspace=ws, pane_name=NAME)))["job"]
    await rebuild(window, ws)
    stored = await service.store.get_job(job["id"])
    assert "pane_id" not in stored["action"]
    assert "rebound_from" not in stored["state"]
    fired = await fire(service, job["id"])
    assert scheduler["sent"][-1]["reached"] == NEW
    assert fired["state"]["last_status"] == "ok"


async def test_scheduler_both_jobs_after_one_rebuild(scheduler, window, ws) -> None:
    service = scheduler["service"]
    await open_pane(window, ws)
    by_id = (await service.upsert(job_def("by-id", workspace=ws, pane_id=OLD)))["job"]
    by_name = (await service.upsert(job_def("by-name", workspace=ws, pane_name=NAME)))["job"]
    await rebuild(window, ws)
    assert (await fire(service, by_id["id"]))["state"]["last_status"] == "ok"
    assert (await fire(service, by_name["id"]))["state"]["last_status"] == "ok"
    assert [s["reached"] for s in scheduler["sent"]] == [NEW, NEW]
    assert (await service.store.get_job(by_id["id"]))["state"]["rebound_from"] == OLD


# ── 2. inter-CLI messaging ──────────────────────────────────────────────────


async def test_messaging_by_name_reaches_the_new_pane(window, ws) -> None:
    await open_pane(window, ws)
    await rebuild(window, ws)
    routed = message_routing.route("", f"{Path(ws).name}/{NAME}")
    assert routed.pane is not None and routed.pane.pane_id == NEW


async def test_messaging_old_pane_id_resolves_to_the_new_pane(window, ws) -> None:
    await open_pane(window, ws)
    await rebuild(window, ws)
    result = agent_messaging.resolve_pane_id("", OLD)
    assert result.pane is not None and result.pane.pane_id == NEW


# ── 3. commander dispatch tree ──────────────────────────────────────────────


@pytest.fixture
def commander(tmp_path: Path):
    db = Database(tmp_path / "commander.db")
    # The production seams for pane lookup and aliases (agent_messaging); only
    # activity and the report check are stubbed.
    svc = CommanderService(CommanderStore(db, memory_root=tmp_path / "commanders"),
                           activity=lambda _p: None, reported=lambda *_a: False)
    yield svc
    db.close()


async def _commander_with_child(window: app.Session, ws: str, svc: CommanderService) -> str:
    await ws_call(window, "agent_msg.register", {
        "pane_id": "boss", "name": "Boss", "workspace_path": ws, "agent_key": "claude",
    })
    c = svc.create({"name": "C"}, pane=agent_messaging.current("boss"))
    await open_pane(window, ws)
    assert svc.note_open("boss", OLD, "make the podcast") is not None
    return c.id


async def test_commander_open_dispatch_is_rekeyed_to_the_new_pane(window, ws, commander) -> None:
    cid = await _commander_with_child(window, ws, commander)
    await rebuild(window, ws)
    root = commander.tree(cid)["root"]
    assert [n["pane_id"] for n in root["children"]] == [NEW]
    assert [d.pane_id for d in commander.store.dispatches(cid)] == [NEW]


# ── 4. chat (Telegram) bindings ─────────────────────────────────────────────


@pytest.fixture
async def chats(tmp_path: Path, monkeypatch, window):
    from agent_team_backend.channels import manager as mgr_mod

    from .channels.test_manager import _make_env

    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "navide-data"))
    monkeypatch.setattr(mgr_mod, "STARTUP_GRACE_S", 0.0)
    (tmp_path / "chat").mkdir()
    env = await _make_env(tmp_path / "chat")  # binds "pane-1" to telegram -100/50

    def resolve_pane(pane_id: str) -> str:  # the production seam (channels/__init__.py)
        pane = agent_messaging.current(pane_id)
        return pane.pane_id if pane is not None else ""

    env.m._seams.resolve_pane = resolve_pane  # noqa: SLF001
    yield env
    await env.m.stop()
    env.db.close()


async def test_chat_binding_follows_the_rebuild(chats, window, ws) -> None:
    await open_pane(window, ws, "pane-1")  # the env's binding is on "pane-1"
    await rebuild(window, ws, old="pane-1", new="pane-1n")
    # Without the renderer's channels.rebind nothing links the ids (no alias),
    # so the binding has not moved yet.
    assert [b.pane_id for b in chats.store.bindings()] == ["pane-1"]
    # useChannels.paneReplaced -> channels.rebind (channels/ws_api.py) -> rebind.
    reply = await chats.m.rebind("pane-1", "pane-1n")
    assert reply["ok"] and reply["binding"]["pane_id"] == "pane-1n"
    assert [b.pane_id for b in chats.store.bindings()] == ["pane-1n"]
    assert chats.m._seams.resolve_pane("pane-1n") == "pane-1n"  # noqa: SLF001
    await chats.inbound("are you there?")
    assert chats.fake.delivered[-1][0] == "pane-1n"


# ── 5. Turn Stats and rich.history ──────────────────────────────────────────


class Reader(LogReader):
    vendor = "fake"

    def __init__(self, log: Path) -> None:
        self.log = log

    def project_dirs(self) -> list[Path]:
        return []

    def session_files(self) -> list[Path]:
        return [self.log]

    def parse_session_file(self, path: Path, seen_keys: set[str]) -> list:
        return []

    def parse_activity(self, path: Path, seen_keys: set[str]) -> list[ActivityEvent]:
        def ev(kind: str, text: str, detail: str = "") -> ActivityEvent:
            return ActivityEvent(vendor="fake", event_type=kind, cwd="", session_id=SESSION,
                                 file_path=str(path), dedup_key="", timestamp="2026-11-30T00:00:00Z",
                                 detail=detail, text=text)
        return [ev("agent_active", "before the switch", "user"), ev("turn_complete", "episode 12 done")]

    def turns_for_session(self, path: Path, session_id: str = "") -> list[TurnUsage]:
        turn = TurnUsage(turn_index=1, session_id=session_id, started_at="2026-11-30T00:00:00Z",
                         ended_at="2026-11-30T00:00:05Z", prompt_excerpt="before the switch")
        turn.add_call(TurnCall(ts="2026-11-30T00:00:01Z", model="m", input=1, cache_read=0,
                               cache_creation=0, output=2))
        return [turn]


@pytest.fixture
def history(tmp_path: Path, monkeypatch):
    log = tmp_path / f"{SESSION}.jsonl"
    log.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(app, "_readers", [Reader(log)])
    monkeypatch.setattr(app, "_live_scans", {})
    monkeypatch.setattr(app, "_schedule_live_scan", lambda *a, **k: None)
    monkeypatch.setattr(app, "_TERMINALS", None)
    monkeypatch.setattr(app, "tokens_store", TokensStore(
        global_path=tmp_path / "global-tokens.json", workspace_base_dir=tmp_path / "workspaces"))
    app._history_cache.clear()
    return log


async def _read_back(window: app.Session, pane_id: str) -> tuple[dict, dict]:
    turns = (await ws_call(window, "tokens.turns", {"pane_id": pane_id}))["payload"]
    rich = (await ws_call(window, "rich.history", {"pane_id": pane_id}))["payload"]
    return turns, rich


@pytest.mark.parametrize("old_pty_ends_first", [False, True])
async def test_turn_stats_and_rich_history_follow_the_session(
    history, window, ws, old_pty_ends_first: bool,
) -> None:
    # terminal.create of the old pane tracked its session.
    app.track_live_session(workspace_path=ws, pane_id=OLD, vendor="fake",
                           session_id=SESSION, session_file=str(history))
    await open_pane(window, ws)
    if old_pty_ends_first:
        app.forget_pane_live_sessions(OLD)
    await rebuild(window, ws)
    # terminal.create of the replacement (ws_handlers ~10461): no session file yet.
    app.track_live_session(workspace_path=ws, pane_id=NEW, vendor="fake", session_id=SESSION)
    app.forget_pane_live_sessions(OLD)
    turns, rich = await _read_back(window, NEW)
    assert turns["ok"] is True and turns["session_id"] == SESSION
    assert [t["prompt_excerpt"] for t in turns["turns"]] == ["before the switch"]
    assert rich["ok"] is True and rich["session_id"] == SESSION
    assert [(t["prompt"], t["reply"]) for t in rich["turns"]] == [("before the switch", "episode 12 done")]
