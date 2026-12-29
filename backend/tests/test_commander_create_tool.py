"""commander_create (mcp_server/gated_admin_tools.py): a commander made as the
window's Create commander dialog makes one, through the change gate. A new
body pane is opened the way the dialog spawns one (no task) and upgraded; an
existing pane is upgraded and the card says what moves; a new pane that
cannot become the commander is closed again."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import (
    account_homes, agent_messaging, api_key_accounts, app, change_gate, change_gate_text, channels, commander_service, user_commands,
)
from agent_team_backend.commander_store import CommanderStore
from agent_team_backend.mcp_server import gated_admin_tools as tools
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.scheduler import CommanderJobs

from .test_gated_admin_tools import _chat_approve_button, _pending, _receipt, gate  # noqa: F401 - gate is a fixture

TG = {"channel": "telegram", "chat_id": "42"}


@pytest.fixture
def env(gate, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    svc = commander_service.CommanderService(CommanderStore(gate["db"], memory_root=gate["tmp"] / "memory"))
    commander_service.configure(svc)
    out: dict[str, Any] = {**gate, "svc": svc, "spawns": [], "closed": [], "moved": []}

    async def spawn(request_id: str, payload: dict[str, Any]) -> tuple[dict[str, Any], Any]:
        out["spawns"].append(payload)
        agent_messaging.register("p-new", payload["name"], payload["target_workspace"],
                                 agent_key=payload["agent_key"])
        mcp._pending_kickoffs[request_id] = None  # dropped by the caller
        return {"ok": True, "pane_id": "p-new", "name": payload["name"]}, None

    async def ready(_workspace: str) -> bool:
        return True

    async def ui(_workspace: str, _op: str, **kw: Any) -> dict[str, Any]:
        out["closed"].append(kw["args"]["paneId"])
        return {"ok": True}

    monkeypatch.setattr(mcp, "request_spawn", spawn)
    monkeypatch.setattr(mcp, "_wait_window_ready", ready)
    monkeypatch.setattr(channels, "open_window", ready)
    out["accounts"] = {"profiles": [], "defaults": {}, "paneDefaults": {}}
    monkeypatch.setattr(app, "cli_profiles_store", SimpleNamespace(list=lambda: out["accounts"]), raising=False)
    monkeypatch.setattr(mcp, "_ui_request", ui)
    for kind, n in (("channel_binding", 2), ("scheduler_job", 3)):
        commander_service.register_migrator(commander_service.Migrator(
            kind=kind, count=lambda _p, n=n: n, restore=lambda *_a: None,
            upgrade=lambda c, p, kind=kind, n=n: out["moved"].append((kind, p)) or [(f"{kind}-{i}", {})
                                                                                   for i in range(n)]))
    yield out
    for kind in ("channel_binding", "scheduler_job"):
        commander_service.unregister_migrator(kind)
    commander_service.configure(None)


def _names(svc: commander_service.CommanderService) -> list[str]:
    return [c.name for c in svc.store.list()]


async def test_with_a_receipt_a_new_pane_is_opened_without_a_task_and_becomes_the_commander(env) -> None:
    out = await tools.commander_create(name="Ops", agent="claude", duty="Watch the release", ctx=None,
                                       user_instruction=_receipt())
    assert out["ok"] is True and out["status"] == "executed", out
    [spawn] = env["spawns"]
    # The dialog's spawn: no task, no parent pane, no model or effort unless given.
    assert spawn["task"] == "" and spawn["requester_pane_id"] == "" and "model" not in spawn and "effort" not in spawn
    assert _names(env["svc"]) == ["Ops"]
    assert env["svc"].body(out["commander"]["id"]).pane_id == "p-new"
    [row] = change_gate.audit().recent()
    assert row["kind"] == "commander.create" and row["status"] == "executed"


async def test_without_a_receipt_a_chat_button_approves_it(env) -> None:
    out = await tools.commander_create(name="Ops", agent="claude", duty="Watch the release", model="opus",
                                       ctx=None)
    request = _pending(out, env, "commander.create")
    assert env["spawns"] == [] and _names(env["svc"]) == []
    card = change_gate_text.card_text(request, "zh-TW")
    for line in ("Ops", "職責：Watch the release", "CLI：claude", "模型：opus"):
        assert line in card, card
    assert "p-new" not in card and "{" not in card
    token = await _chat_approve_button(out["request_id"])
    pressed = await change_gate.decide_by_button(token, presser_is_allowed=True, pressed_in=TG)
    assert pressed.get("status") == "completed", pressed
    assert _names(env["svc"]) == ["Ops"] and env["spawns"][0]["model"] == "opus"


async def test_a_rejected_request_opens_nothing(env) -> None:
    out = await tools.commander_create(name="Ops", agent="claude", ctx=None)
    _pending(out, env, "commander.create")
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected"
    assert env["spawns"] == [] and _names(env["svc"]) == [] and env["moved"] == []


async def test_an_existing_pane_says_what_moves_and_moves_it(env, monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[str] = []

    async def summary(_ref: dict, text: str, _items: list) -> None:
        told.append(text)

    monkeypatch.setattr(change_gate, "post_summary_to_chat", summary)
    out = await tools.commander_create(name="Lead", pane_id="p-2", ctx=None)
    request = _pending(out, env, "commander.create")
    assert "會把這個分格的 2 個頻道綁定和 3 個排程移到指揮官名下。" in change_gate_text.card_text(request, "zh-TW")
    assert "Moves this pane's 2 chat bindings and 3 schedules to the commander." in change_gate_text.card_text(
        request, "en")
    await change_gate.decide(out["request_id"], True)
    assert env["spawns"] == [] and sorted(env["moved"]) == [("channel_binding", "p-2"), ("scheduler_job", "p-2")]
    assert env["svc"].body(env["svc"].store.list()[0].id).pane_id == "p-2"

    # With a receipt, the summary says what moved.
    receipt = user_commands.issue("p-1", "telegram", "make it a commander", TG)
    await tools.commander_create(name="Lead two", pane_id="p-1", ctx=None, user_instruction=receipt)
    await change_gate.flush_all_summaries()
    assert any("Moved this pane's 2 chat bindings and 3 schedules to the commander." in t for t in told), told


async def test_a_new_pane_that_cannot_become_the_commander_is_closed(env, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: Any, **_k: Any) -> Any:
        raise commander_service.CommanderInvalid("that pane is already another commander's body")

    monkeypatch.setattr(env["svc"], "upgrade_pane", refuse)
    out = await tools.commander_create(name="Ops", agent="claude", ctx=None, user_instruction=_receipt())
    assert out["ok"] is False and "closed" in out["error"], out
    assert env["closed"] == ["p-new"] and _names(env["svc"]) == []


async def test_any_other_failure_closes_the_new_pane_and_still_says_what_went_wrong(env, monkeypatch) -> None:
    def broken(*_a: Any, **_k: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(env["svc"], "upgrade_pane", broken)
    out = await tools.commander_create(name="Ops", agent="claude", ctx=None, user_instruction=_receipt())
    assert out["ok"] is False and "database is locked" in str(out), out
    assert env["closed"] == ["p-new"] and _names(env["svc"]) == []


async def test_a_window_that_never_answers_the_spawn_says_to_check_before_retrying(env, monkeypatch) -> None:
    async def silent(request_id: str, payload: dict[str, Any]) -> tuple[None, None]:
        env["spawns"].append(payload)
        return None, None

    monkeypatch.setattr(mcp, "request_spawn", silent)
    out = await tools.commander_create(name="Ops", agent="claude", ctx=None, user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "SPAWN_NO_ANSWER", out
    assert "cli_list_targets" in out["error"] and env["closed"] == [] and _names(env["svc"]) == []


async def test_with_no_window_one_is_opened_and_the_pane_becomes_the_commander(env, monkeypatch) -> None:
    opened: list[str] = []

    async def open_window(workspace: str) -> bool:
        opened.append(workspace)
        return True

    async def ready(_workspace: str) -> bool:
        return bool(opened)

    monkeypatch.setattr(channels, "open_window", open_window)
    monkeypatch.setattr(mcp, "_wait_window_ready", ready)
    out = await tools.commander_create(name="Ops", agent="claude", ctx=None, user_instruction=_receipt())
    assert out["ok"] is True and out["status"] == "executed", out
    assert opened == [str(env["ws"])] and len(env["spawns"]) == 1 and _names(env["svc"]) == ["Ops"]


async def test_a_window_that_cannot_be_opened_says_so_plainly(env, monkeypatch: pytest.MonkeyPatch) -> None:
    async def none(_workspace: str) -> bool:
        return False

    monkeypatch.setattr(channels, "open_window", none)
    monkeypatch.setattr(mcp, "_wait_window_ready", none)
    out = await tools.commander_create(name="Ops", agent="claude", ctx=None, user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "NO_WINDOW" and env["spawns"] == [], out
    assert _names(env["svc"]) == []


def test_the_counts_change_nothing() -> None:
    from agent_team_backend.channels.manager import ChannelManager

    bindings = [SimpleNamespace(pane_id="p-2", commander_id="", paused=False),
                SimpleNamespace(pane_id="old-p-2", commander_id="", paused=False),
                SimpleNamespace(pane_id="p-2", commander_id="c-1", paused=False),
                SimpleNamespace(pane_id="p-3", commander_id="", paused=False)]
    fake = SimpleNamespace(store=SimpleNamespace(bindings=lambda: bindings),
                           _seams=SimpleNamespace(resolve_pane=lambda p: "p-2" if p == "old-p-2" else p))
    assert ChannelManager.commander_upgrade_count(fake, "p-2") == 2

    jobs = [{"owner": None, "action": {"kind": "message", "pane_id": "p-2"}},
            {"owner": None, "action": {"kind": "message", "pane_id": "p-2", "commander_id": "c-1"}},
            {"owner": None, "action": {"kind": "message", "pane_id": "p-3"}}]
    store = SimpleNamespace(_list_jobs=lambda: jobs)
    assert CommanderJobs(store, lambda: None, lambda: 0.0).count("p-2") == 1



async def test_a_pane_in_another_workspace_is_always_asked_on_the_card(env) -> None:
    far = env["tmp"] / "far"
    far.mkdir()
    agent_messaging.register("p-far", "remote", str(far), agent_key="claude")
    out = await tools.commander_create(name="Far", pane_id="p-far", ctx=None, user_instruction=_receipt())
    request = _pending(out, env, "commander.create")
    assert request["workspace"] == str(far) and env["moved"] == [] and _names(env["svc"]) == []


async def test_a_workspace_other_than_the_panes_own_is_refused(env) -> None:
    far = env["tmp"] / "far"
    far.mkdir()
    agent_messaging.register("p-far", "remote", str(far), agent_key="claude")
    out = await tools.commander_create(name="Far", pane_id="p-far", workspace=str(env["ws"]), ctx=None,
                                       user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "BAD_REQUEST", out
    assert env["moved"] == [] and _names(env["svc"]) == [] and change_gate.audit().recent() == []


@pytest.mark.parametrize("active_allowed", [False, True])
async def test_a_key_that_would_not_reach_the_pane_needs_the_active_key_allowed(
    env, monkeypatch: pytest.MonkeyPatch, active_allowed: bool,
) -> None:
    """With one home per codex account the pane runs on the active key, not on the one named."""
    active, named = ({"id": key_id, "agentKey": "codex", "name": key_id, "authKind": api_key_accounts.AUTH_KIND,
                      "allowAgents": allowed} for key_id, allowed in (("key-a", active_allowed), ("key-b", True)))
    env["accounts"].update(profiles=[active, named], defaults={"codex": "key-a"})
    app.cli_profiles_store.get_default_profile = lambda _agent: active
    monkeypatch.setattr(app, "credential_vault", SimpleNamespace(), raising=False)
    monkeypatch.setattr(account_homes, "config_dir_switch", lambda _vault, _agent: True)

    out = await tools.commander_create(name="Ops", agent="codex", account_id="key-b", ctx=None,
                                       user_instruction=_receipt())

    if active_allowed:
        assert out["ok"] is True and out["status"] == "executed", out
        assert _names(env["svc"]) == ["Ops"] and len(env["spawns"]) == 1
    else:
        assert out["ok"] is False and out["error_code"] == "agents-not-allowed", out
        assert env["seen"]["announced"] == [] and env["spawns"] == [] and _names(env["svc"]) == []


async def test_an_account_agents_may_not_use_is_refused_before_any_card(env) -> None:
    key_id = "key-" + "1"
    env["accounts"]["profiles"].append({"id": key_id, "agentKey": "claude", "name": "Paid key",
                                        "authKind": api_key_accounts.AUTH_KIND, "allowAgents": False})
    out = await tools.commander_create(name="Ops", agent="claude", account_id=key_id, ctx=None)
    assert out["ok"] is False and out["error_code"] == "unsupported", out
    assert env["seen"]["announced"] == [] and env["spawns"] == [] and _names(env["svc"]) == []
