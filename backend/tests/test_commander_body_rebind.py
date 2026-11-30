"""A commander's own pane changing id: a rebuild ("重新整理"), a window reload
that resumes the pane, and an account-switch restart (rebuildPaneViaResume)
all re-register the pane under a new id with the old one in former_pane_ids.

The body has to follow at that register, and every main window has to hear
about it: a window holding the old body id drops the commander's pane into
"unassigned", loses its identity row, and its detail page names a dead id.
Bindings and schedules route through the body, so they must land on the new
id too, including after the alias registry is gone (a backend restart)."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, commander_service, scheduler
from agent_team_backend.channels import manager as channels_manager
from agent_team_backend.commander_service import CommanderService
from agent_team_backend.commander_store import CommanderStore
from agent_team_backend.db import Database
from agent_team_backend.mcp_server import commander_tools

WS = "/ws/alpha"
#: The window connection that mirrored the body before the hop.
OLD_WINDOW = object()


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


@pytest.fixture
def env(tmp_path, monkeypatch):
    agent_messaging._reset_for_test()
    svc = CommanderService(CommanderStore(Database(tmp_path / "navide.db"), memory_root=tmp_path / "commanders"))
    commander_service.configure(svc)
    events: list[dict[str, Any]] = []

    async def capture(event: dict[str, Any]) -> None:
        events.append(event)

    monkeypatch.setattr(app, "broadcast_main_windows", capture)
    yield svc, events
    commander_service.configure(None)
    agent_messaging._reset_for_test()


async def register(pane_id: str, former: list[str]) -> dict[str, Any]:
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    await app.handle_message(session, {
        "id": "r1",
        "type": "agent_msg.register",
        "payload": {"pane_id": pane_id, "name": "Navide指揮", "workspace_path": WS,
                    "agent_key": "claude", "former_pane_ids": former},
    })
    return session.websocket.sent[-1]  # type: ignore[attr-defined]


def make_commander(svc: CommanderService) -> str:
    body = agent_messaging.register("old", "Navide指揮", WS, agent_key="claude", owner=OLD_WINDOW)
    c = svc.create({"name": "Navide指揮", "workspaces": [WS]}, pane=body)
    agent_messaging.register("kid", "CI監看", WS, agent_key="claude")
    assert svc.note_open("old", "kid") is not None
    return c.id


async def rebuild(_svc: CommanderService) -> None:
    # 重新整理: the old pane is killed and unregistered, the replacement registers.
    agent_messaging.unregister("old")
    await register("new", ["old"])


async def reload_resume(_svc: CommanderService) -> None:
    # Window reload + 點擊以續接: the old entry is still there, offline, waiting
    # out its grace period when the restored pane registers.
    assert agent_messaging.drop_owner(OLD_WINDOW) == ["old"]
    await register("new", ["old"])


async def account_switch_twice(_svc: CommanderService) -> None:
    # Two account switches in a row, each an in-place restart: old → mid → new.
    agent_messaging.unregister("old")
    await register("mid", ["old"])
    agent_messaging.unregister("mid")
    await register("new", ["mid"])


@pytest.mark.asyncio
@pytest.mark.parametrize("hop", [rebuild, reload_resume, account_switch_twice],
                         ids=["rebuild", "reload-resume", "account-switch"])
async def test_the_body_follows_its_pane_at_register(env, hop) -> None:
    svc, events = env
    cid = make_commander(svc)
    await hop(svc)

    # The store moved now, not at some later read.
    assert svc.store.current_body(cid).pane_id == "new"
    assert svc.store.commander_of_body("new") == cid
    # The child it dispatched is still under the commander, opened by the new id.
    [kid] = svc.store.dispatches(cid, open_only=True)
    assert (kid.pane_id, kid.opened_by) == ("kid", "new")

    # Every main window was told: the detail page names the live pane, the
    # pane is not "unassigned" and keeps its identity row (bodyPanes).
    changed = [e for e in events if e["type"] == "commander.changed"]
    assert changed, "no commander.changed broadcast after the re-register"
    summary = changed[-1]["payload"]["commander"]
    assert summary["body"]["pane_id"] == "new"
    assert summary["body_live"] is True

    # What a commander's own pane does by its new id: write its memory.
    assert commander_tools._append_sync("new", "note")["ok"] is True

    # Telegram bindings and schedules route through the body.
    assert scheduler._commander_body(cid).pane_id == "new"
    assert channels_manager._commander_body(cid).pane_id == "new"

    # And keep doing so once the aliases are gone (a backend restart).
    agent_messaging._reset_for_test()
    agent_messaging.register("new", "Navide指揮", WS, agent_key="claude")
    assert svc.body(cid).pane_id == "new"
    assert scheduler._commander_body(cid).pane_id == "new"
    assert channels_manager._commander_body(cid).pane_id == "new"


@pytest.mark.asyncio
async def test_a_register_that_moves_nothing_broadcasts_nothing(env) -> None:
    svc, events = env
    make_commander(svc)
    await register("stranger", ["never-a-body"])
    await register("old", [])
    assert [e for e in events if e["type"] == "commander.changed"] == []


@pytest.mark.asyncio
async def test_a_failing_rekey_never_fails_the_register(env, monkeypatch) -> None:
    svc, _ = env
    make_commander(svc)

    def boom(*_a: Any, **_k: Any) -> list[str]:
        raise RuntimeError("db gone")

    monkeypatch.setattr(svc, "follow_former_ids", boom)
    agent_messaging.unregister("old")
    answer = await register("new", ["old"])
    assert answer["ok"] is True
    assert agent_messaging.resolve_alias("old") == "new"
