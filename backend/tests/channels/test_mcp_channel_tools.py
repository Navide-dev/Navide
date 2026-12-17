"""MCP channels_status / channels_bindings (plan mcp-bot_507912 P0).

Both only read the channel manager; neither may hand a bot credential to the
agent, whether as a key, as a config value or quoted inside an error.
"""

from __future__ import annotations

import hashlib
import json
import re

import pytest

from agent_team_backend import channels
from agent_team_backend.channels import agent_requests
from agent_team_backend.channels.manager import _bot_key
from agent_team_backend.mcp_server import channel_tools
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.plugins import agent_tools_contract as contract
from tests.gate_hooks_support import button, gate_hooks, receipt, where  # noqa: F401 — gate_hooks is a fixture

from .test_manager import Env, env, fast_timers  # noqa: F401 — fixtures shared with the manager suite

TOOLS = ("channels_status", "channels_bindings")
#: Token-shaped test values, built at run time so the file holds no literal a
#: secret scanner reads as a credential. None of them is or was ever real.
REAL_TOKEN = "1" * 9 + ":" + "Fake" * 8 + "Tok"  # the shape BotFather hands out
FAKE_SLACK_BOT = "-".join(["xoxb", "1" * 10, "fake" * 3])
FAKE_SLACK_APP = "-".join(["xapp", "1", "A" + "0" * 10, "fake" * 3])
FAKE_DISCORD = ".".join(["M" + "T" * 24, "F" * 6, "fake" * 7])
TOKEN_SHAPE = re.compile(r"\d+:[A-Za-z0-9_-]{30,}")
#: sha256 of the channels_* tools' names and parameter schemas. A tool added
#: or changed on purpose updates it: print _surface()'s digest and paste it here.
#: 0.2.58: group_chat_id on channels_bind, channels_unbind and
#: channels_set_verbosity (a group chat as the binding's target; previous pin 0ef99666…).
#: 0.2.58: user_instruction on channels_bind and channels_bot_remove_request;
#: channels_allowed and channels_allow_remove added (previous pin f555f10d…).
#: 0.2.57: channels_unbind_many added (gated_system_tools.py); without it the
#: surface hashes to the previous pin f48bd710…, so no other tool changed.
CHANNEL_SURFACE_SHA256 = "a8895c67ebf3fd07dc63d19a9ac0dcd355bbf3cf4887d9dade743f416e4f61be"


def _tools() -> dict:
    return {t.name: t for t in mcp.server._tool_manager.list_tools()}  # noqa: SLF001


def _surface() -> str:
    tools = _tools()
    names = sorted(n for n in tools if n.startswith("channels_"))
    return json.dumps([[n, tools[n].parameters] for n in names], sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True)


def _keys(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


@pytest.fixture
async def live(env: Env, monkeypatch):  # noqa: F811 — the env fixture imported above
    """The manager suite's env, with a second bot whose token is real-shaped and whose
    last error quotes the request URL that carries it."""
    assert (await env.m.configure("telegram", {"name": "Ops"}, {"token": REAL_TOKEN}, account="bot-x"))["ok"]
    env.adapters["telegram:bot-x"].status.last_error = (
        f"HTTP 409 from https://api.telegram.org/bot{REAL_TOKEN}/getUpdates"
    )
    monkeypatch.setattr(channels, "_manager", env.m)
    return env


def test_every_channels_tool_is_a_core_tool_with_a_pinned_surface() -> None:
    tools = _tools()
    for name in (n for n in tools if n.startswith("channels_")):
        assert name in tools and name in contract.CORE_TOOL_NAMES, name
    surface = _surface()
    for name, schema in json.loads(surface):
        for key in schema.get("properties", {}):
            assert not any(word in key.lower() for word in ("token", "secret", "approve", "confirm")), (name, key)
    assert hashlib.sha256(surface.encode()).hexdigest() == CHANNEL_SURFACE_SHA256


@pytest.mark.parametrize("name", TOOLS)
def test_each_description_says_it_is_read_only_and_where_to_change_things(name: str) -> None:
    description = _tools()[name].description
    assert "Read-only" in description
    assert "ui.settings.open" in description and '"channels"' in description


async def test_status_lists_each_bot_with_its_binding(live: Env) -> None:
    out = await channel_tools.channels_status()
    assert out["ok"] is True
    telegram = next(p for p in out["platforms"] if p["platform"] == "telegram")
    bots = {b["account"]: b for b in telegram["bots"]}
    assert set(bots) == {"default", "bot-x"}
    assert bots["bot-x"]["name"] == "Ops" and bots["bot-x"]["enabled"] is True
    assert [b["pane_id"] for b in bots["default"]["bindings"]] == ["pane-1"]
    assert "status" in bots["default"] and "last_activity_at" in bots["default"]


async def test_status_never_carries_a_token(live: Env) -> None:
    out = await channel_tools.channels_status()
    text = json.dumps(out, ensure_ascii=False)
    assert not TOKEN_SHAPE.search(text), text
    assert REAL_TOKEN not in text and "tok-A" not in text
    assert not any("token" in k.lower() or "secret" in k.lower() for k in _keys(out))
    bot_x = next(b for p in out["platforms"] for b in p["bots"] if b["account"] == "bot-x")
    assert bot_x["status"]["last_error"] == "HTTP 409 from https://api.telegram.org/bot<redacted>/getUpdates"
    assert "config" not in bot_x


async def test_bindings_lists_every_binding_without_a_token(live: Env) -> None:
    out = await channel_tools.channels_bindings()
    assert out["ok"] is True
    assert [(b["pane_id"], b["platform"], b["account"], b["chat_id"]) for b in out["bindings"]] == [
        ("pane-1", "telegram", "default", "-100"),
    ]
    text = json.dumps(out, ensure_ascii=False)
    assert not TOKEN_SHAPE.search(text)
    assert not any("token" in k.lower() or "secret" in k.lower() for k in _keys(out))


@pytest.mark.parametrize("name", TOOLS)
async def test_without_the_gateway_each_tool_says_so(name: str, monkeypatch) -> None:
    monkeypatch.setattr(channels, "_manager", None)
    out = await getattr(channel_tools, name)()
    assert out == {"ok": False, "error": "chat channels are not running", "error_code": "channels-not-running"}


@pytest.mark.parametrize("text", [
    REAL_TOKEN, FAKE_SLACK_BOT, FAKE_SLACK_APP, FAKE_DISCORD,
], ids=["telegram", "slack-bot", "slack-app", "discord"])
def test_scrub_redacts_each_platforms_credential_shape(text: str, monkeypatch) -> None:
    from agent_team_backend.channels import redact

    # Unregistered: only the shape can catch it.
    monkeypatch.setattr(redact, "_filter", redact.SecretRedactFilter())
    assert channel_tools._scrub({"e": f"failed: {text}"}) == {"e": "failed: [redacted]"}


def test_scrub_masks_a_secret_a_bot_registered_whatever_its_shape(monkeypatch) -> None:
    from agent_team_backend.channels import redact

    monkeypatch.setattr(redact, "_filter", redact.SecretRedactFilter())
    redact.add_secret("matrix-access-Qz9")
    assert channel_tools._scrub({"e": "login failed for matrix-access-Qz9"}) == {"e": "login failed for <redacted>"}


# ── P1: the other read-only tools and the direct changes ────────────────────


@pytest.fixture
def acting(live: Env, tmp_path, monkeypatch):
    """A CLI pane "lead" calling, with "dev" beside it and "far" in another workspace;
    the main windows' events and the action record are captured."""
    from agent_team_backend import agent_messaging, agent_window_actions, app

    events: list[dict] = []

    async def broadcast_main_windows(event: dict) -> None:
        events.append(event)

    agent_messaging._reset_for_test()
    own, other = tmp_path / "own", tmp_path / "other"
    own.mkdir()
    other.mkdir()
    agent_messaging.register("p-41", "lead", str(own), agent_key="claude")
    agent_messaging.register("p-42", "dev", str(own), agent_key="claude")
    agent_messaging.register("p-50", "far", str(other), agent_key="claude")
    caller = {"value": mcp._Caller(kind="pane", pane_id="p-41")}
    monkeypatch.setattr(mcp, "_resolve_caller", lambda ctx: caller["value"])
    monkeypatch.setattr(app, "broadcast_main_windows", broadcast_main_windows)
    monkeypatch.setattr(app, "has_main_window", lambda: True)
    agent_window_actions._reset_for_test(tmp_path / "actions.jsonl")
    agent_requests.registry._reset_for_test()
    # The default bot has seen the group -100 and alice's DM (7); alice is let in.
    seen = _bot_key(live.m._adapters[("telegram", "default")])
    live.store.remember_chat("telegram", seen, "-100", "api", "supergroup", True, 1)
    live.store.remember_chat("telegram", seen, "7", "alice", "direct", False, 1, sender_id="7")  # the manager's own word
    yield live, events, caller
    agent_messaging._reset_for_test()
    agent_window_actions._reset_for_test(None)
    agent_requests.registry._reset_for_test()


def _recorded() -> list[dict]:
    from agent_team_backend import agent_window_actions

    return agent_window_actions.entries()


async def test_bind_binds_a_pane_of_the_callers_own_workspace_and_says_so(acting) -> None:
    env, events, _ = acting
    await env.m.unbind("pane-1")
    out = await channel_tools.channels_bind("telegram", "7", None, pane="dev")
    assert out["ok"] is True and out["binding"]["pane_id"] == "p-42"
    assert [b.pane_id for b in env.store.bindings()] == ["p-42"]
    record = _recorded()[-1]
    assert record["tool"] == "channels_bind" and record["ok"] is True
    assert record["caller"]["pane_id"] == "p-41" and record["target"]["pane"] == "dev"
    assert events[-1]["type"] == "channels.agent_action"
    assert events[-1]["payload"]["tool"] == "channels_bind"
    assert events[-1]["payload"]["target"]["chat_id"] == "7"


async def test_bind_without_a_pane_binds_the_caller(acting) -> None:
    env, _, _ = acting
    await env.m.unbind("pane-1")
    out = await channel_tools.channels_bind("telegram", "7", None)
    assert out["ok"] is True and out["binding"]["pane_id"] == "p-41"


async def test_another_workspaces_pane_is_left_to_the_user(acting) -> None:
    env, events, _ = acting
    await env.m.unbind("pane-1")
    for call in (channel_tools.channels_unbind(None, pane_id="p-50"),
                 channel_tools.channels_set_verbosity("full", None, pane_id="p-50")):
        assert (await call)["error_code"] == "cross-workspace"


async def test_a_caller_with_no_pane_cannot_bind(acting) -> None:
    _, _, caller = acting
    caller["value"] = mcp._Caller(kind="external")
    out = await channel_tools.channels_bind("telegram", "-100", None, pane_id="p-42")
    assert out["error_code"] == "pane-caller-required"


async def test_unbind_and_verbosity_change_the_pane_and_are_recorded(acting) -> None:
    env, events, _ = acting
    await env.m.unbind("pane-1")
    assert (await channel_tools.channels_bind("telegram", "7", None, pane="dev"))["ok"]
    out = await channel_tools.channels_set_verbosity("full", None, pane="dev")
    assert out["ok"] is True and out["binding"]["verbosity"] == "full"
    assert (await channel_tools.channels_unbind(None, pane="dev")) == {"ok": True, "removed": True}
    assert env.store.bindings() == []
    assert [e["payload"]["tool"] for e in events] == ["channels_bind", "channels_set_verbosity", "channels_unbind"]


async def test_a_refused_change_is_recorded_but_not_announced(acting) -> None:
    env, events, _ = acting
    out = await channel_tools.channels_set_verbosity("everything", None, pane="dev")
    assert out["ok"] is False and out["error_code"] == "channels-refused"
    assert _recorded()[-1]["ok"] is False and events == []


async def test_bot_rename_and_connection(acting) -> None:
    env, events, _ = acting
    assert await channel_tools.channels_bot_rename("telegram", "bot-x", "Night shift", None) == {"ok": True}
    assert env.store.accounts()[("telegram", "bot-x")]["config"]["name"] == "Night shift"
    assert (await channel_tools.channels_bot_set_enabled("telegram", "bot-x", False, None))["ok"] is True
    assert env.store.accounts()[("telegram", "bot-x")]["enabled"] is False
    assert events[-1]["payload"]["target"] == {"platform": "telegram", "account": "bot-x", "enabled": False}


async def test_link_code_chats_pairing_and_reject(acting) -> None:
    env, _, _ = acting
    code = await channel_tools.channels_link_code("telegram", None)
    assert code["ok"] is True and len(code["code"]) == 8 and code["target"] == "direct"
    chats = await channel_tools.channels_chats("telegram")
    assert chats["ok"] is True and chats["bots"][0]["account"] == "default"
    every = await channel_tools.channels_chats()
    assert {(b["platform"], b["account"]) for b in every["bots"]} == {("telegram", "default"), ("telegram", "bot-x")}
    assert (await channel_tools.channels_pairing_requests())["requests"] == []
    refused = await channel_tools.channels_pairing_reject("telegram", "NOPE0000", None)
    assert refused["ok"] is False and refused["error_code"] == "channels-refused"


async def test_an_unknown_platform_is_a_bad_request(acting) -> None:
    out = await channel_tools.channels_bot_rename("carrier-pigeon", "default", "x", None)
    assert out["ok"] is False and out["error_code"] == "bad-request"
    assert (await channel_tools.channels_link_code("carrier-pigeon", None))["error_code"] == "bad-request"


# ── P2: requests the user decides in the main window ────────────────────────


def _changed(events: list[dict]) -> list[dict]:
    return [e["payload"] for e in events if e["type"] == agent_requests.CHANGED_EVENT]


async def test_binding_another_workspaces_pane_goes_to_the_user(acting, gate_hooks) -> None:
    from agent_team_backend import change_gate

    env, _, _ = acting
    await env.m.unbind("pane-1")
    out = await channel_tools.channels_bind("telegram", "-100", None, pane_id="p-50", reason="ops room")
    assert out["ok"] is True and out["status"] == "pending_confirmation", out
    assert out["why"] == "The pane is in another workspace."
    assert env.store.bindings() == []
    [card] = change_gate.requests.pending()
    assert card.kind == "channel.bind_group" and "ops room" in card.summary
    assert card.actor["pane_id"] == "p-41" and "far" in card.items[0]["label"]
    decided = await change_gate.decide(out["request_id"], True)
    assert decided["ok"] is True, decided
    assert [b.pane_id for b in env.store.bindings()] == ["p-50"]


@pytest.mark.parametrize("chat_id, why", [
    ("-999", "The bot has not seen this chat."),
])
async def test_binding_a_chat_the_bot_does_not_know_goes_to_the_user(acting, gate_hooks, chat_id: str,
                                                                    why: str) -> None:
    from agent_team_backend import change_gate

    env, _, _ = acting
    await env.m.unbind("pane-1")
    out = await channel_tools.channels_bind("telegram", chat_id, None, pane="dev")
    assert out["status"] == "pending_confirmation" and out["why"] == why
    assert env.store.bindings() == []
    await change_gate.decide(out["request_id"], False)
    assert env.store.bindings() == []


async def test_binding_a_dm_whose_sender_was_not_let_in_goes_to_the_user(acting, gate_hooks) -> None:
    env, _, _ = acting
    await env.m.unbind("pane-1")
    env.store.remove_allow("telegram", "7", "default")
    out = await channel_tools.channels_bind("telegram", "7", None, pane="dev")
    assert out["status"] == "pending_confirmation" and out["why"] == "Nobody in this chat has been let in yet."


async def test_binding_a_group_goes_to_the_user_at_the_default_verbosity(acting, gate_hooks) -> None:
    from agent_team_backend import change_gate

    env, _, _ = acting
    await env.m.unbind("pane-1")
    out = await channel_tools.channels_bind("telegram", "-100", None, pane="dev", thread_id="50", verbosity="full")
    assert out["status"] == "pending_confirmation" and out["why"] == "Anyone in a group chat would read the pane."
    assert env.store.bindings() == []
    await change_gate.decide(out["request_id"], True)
    assert [(b.pane_id, b.verbosity) for b in env.store.bindings()] == [("p-42", "replies")]


async def test_approving_a_pairing_can_bind_the_senders_chat(acting, gate_hooks) -> None:  # noqa: F811
    from agent_team_backend import change_gate

    env, _, _ = acting
    await env.m.unbind("pane-1")
    code = env.m.gate.request_pairing("telegram", "42", "neil", "42").request.code
    assert (await channel_tools.channels_pairing_requests())["requests"][0]["code"] == code
    out = await channel_tools.channels_pairing_approve_request("telegram", code, None, bind_pane="dev")
    assert out["ok"] is True and out["status"] == "pending_confirmation", out
    assert not env.m.gate.is_allowed("telegram", "42", "default")
    decided = await change_gate.decide(out["request_id"], True)
    assert decided["ok"] is True, decided
    assert env.m.gate.is_allowed("telegram", "42", "default")
    assert [(b.pane_id, b.chat_id) for b in env.store.bindings()] == [("p-42", "42")]


async def test_an_unknown_pairing_code_is_refused(acting) -> None:
    out = await channel_tools.channels_pairing_approve_request("telegram", "ZZZZZZZZ", None)
    assert out["error_code"] == "unknown-code"


async def test_removing_a_bot_goes_to_the_user(acting) -> None:
    env, _, _ = acting
    out = await channel_tools.channels_bot_remove_request("telegram", "bot-x", None, reason="unused")
    assert out["status"] == "pending" and ("telegram", "bot-x") in env.store.accounts()
    await agent_requests.decide(env.m, out["id"], True)
    assert ("telegram", "bot-x") not in env.store.accounts()
    unknown = await channel_tools.channels_bot_remove_request("telegram", "bot-zz", None)
    assert unknown["error_code"] == "unknown-bot"


async def test_a_bot_to_add_is_filled_by_the_agent_and_added_by_the_user(acting) -> None:
    env, events, caller = acting
    out = await channel_tools.channels_bot_add_fill("telegram", None, name="Support", reason="for customers")
    shown = _changed(events)[-1]
    assert shown["kind"] == "bot-add" and shown["draft"] == {"name": "Support"}
    assert (await agent_requests.decide(env.m, out["id"], True))["ok"] is False  # only the form adds it
    await agent_requests.finish(out["id"], True, "bot-new1")
    status = await channel_tools.channels_request_status(out["id"], None)
    assert status["status"] == "completed" and status["result"] == {"platform": "telegram", "account": "bot-new1"}
    caller["value"] = mcp._Caller(kind="pane", pane_id="p-42")
    assert (await channel_tools.channels_request_status(out["id"], None))["error_code"] == "unknown-request"


async def test_add_open_shows_the_form_and_files_nothing(acting) -> None:
    _, events, _ = acting
    out = await channel_tools.channels_bot_add_open("telegram", None)
    assert out["ok"] is True and events[-1]["type"] == "channels.agent_form.open"
    assert agent_requests.registry.pending() == []
    assert (await channel_tools.channels_bot_add_open("carrier-pigeon", None))["error_code"] == "bad-request"


async def test_requests_need_a_main_window_and_a_pane_caller(acting, monkeypatch) -> None:
    from agent_team_backend import app

    _, _, caller = acting
    monkeypatch.setattr(app, "has_main_window", lambda: False)
    assert (await channel_tools.channels_bot_add_fill("telegram", None))["error_code"] == "no-main-window"
    caller["value"] = mcp._Caller(kind="external")
    assert (await channel_tools.channels_bot_add_fill("telegram", None))["error_code"] == "pane-caller-required"
    assert (await channel_tools.channels_bot_rename("telegram", "bot-x", "x", None))["error_code"] == (
        "pane-caller-required")


async def test_a_managed_creation_settles_from_telegrams_answer(acting) -> None:
    env, _, _ = acting
    refused = await channel_tools.channels_managed_bot_create(None)
    assert refused["ok"] is False  # the fake bot is not in Bot Management Mode
    record = agent_requests.registry.file("managed-create", {"pane_id": "p-41"}, "", {"request_id": "r1"})
    agent_requests.on_event("channels.managed_created", {"request_id": "r1", "ok": True, "account": "bot-m1",
                                                         "name": "Made", "link": None})
    status = await channel_tools.channels_request_status(record["id"], None)
    assert status["status"] == "completed" and status["result"]["account"] == "bot-m1"


async def test_a_link_code_settles_when_the_chat_is_linked(acting) -> None:
    out = await channel_tools.channels_link_code("telegram", None)
    status = await channel_tools.channels_request_status(out["id"], None)
    assert status["kind"] == "link" and status["status"] == "pending"
    agent_requests.on_event("channels.linked", {"platform": "telegram", "code": out["code"], "chat_id": "42",
                                                "title": "neil", "kind": "direct", "confirmed": True})
    status = await channel_tools.channels_request_status(out["id"], None, wait_s=1)
    assert status["status"] == "completed" and status["result"]["chat_id"] == "42"


async def test_only_a_main_window_lists_or_decides_requests(acting) -> None:
    from types import SimpleNamespace

    from agent_team_backend.channels import ws_api

    env, _, _ = acting
    out = await channel_tools.channels_bot_remove_request("telegram", "bot-x", None)
    other = SimpleNamespace(navide_window=False, ui_bus_ready=False)
    refused = await ws_api._agent_request(other, env.m, "channels.agent_request.decide", {"id": out["id"], "approve": True})
    assert refused["ok"] is False and ("telegram", "bot-x") in env.store.accounts()
    window = SimpleNamespace(navide_window=True, ui_bus_ready=True)
    listed = await ws_api._agent_request(window, env.m, "channels.agent_request.list", {})
    assert [r["id"] for r in listed["requests"]] == [out["id"]]
    decided = await ws_api._agent_request(window, env.m, "channels.agent_request.decide", {"id": out["id"], "approve": True})
    assert decided["request"]["status"] == "completed"


# ── the user's own instruction (change gate, gate_bridge) ───────────────────

PENDING_KEYS = {"ok", "id", "status", "expires_at", "note", "why"}


async def _confirm_in_chat(gate_hooks) -> None:
    """A removal is asked even on the user's instruction (it cannot be undone):
    the user presses Go ahead on the card in the chat."""
    from agent_team_backend import change_gate

    await change_gate.cards_sent()
    pressed = await change_gate.decide_by_button(button(gate_hooks), presser_is_allowed=True,
                                                 pressed_in=where(gate_hooks))
    assert pressed["ok"] is True and pressed["status"] == "completed", pressed
    await change_gate.flush_all_summaries()
STATUS_KEYS = {"ok", "id", "kind", "status", "result", "error", "reason", "target", "draft", "created_at",
               "expires_at"}


async def test_removing_a_bot_on_the_users_instruction_tells_the_chat_first_then_removes_it(
    acting, gate_hooks, monkeypatch,
) -> None:
    from agent_team_backend import change_gate

    env, events, _ = acting
    removed: list[tuple[str, str]] = []
    real_remove = env.m.remove

    async def remove(platform: str, account: str) -> dict:
        removed.append((platform, account))
        gate_hooks["order"].append("remove")
        return await real_remove(platform, account)

    monkeypatch.setattr(env.m, "remove", remove)
    out = await channel_tools.channels_bot_remove_request("telegram", "bot-x", None, reason="unused",
                                                          user_instruction=receipt("p-41"))
    assert out["ok"] is True and out["status"] == "pending" and removed == [], out
    await _confirm_in_chat(gate_hooks)
    assert removed == [("telegram", "bot-x")]
    assert ("telegram", "bot-x") not in env.store.accounts()
    assert gate_hooks["order"] == ["summary", "remove"]
    assert change_gate.requests.pending() == []


async def test_binding_another_workspaces_pane_to_a_let_in_dm_can_be_confirmed_in_the_chat(
    acting, gate_hooks, monkeypatch,
) -> None:
    from agent_team_backend import change_gate

    env, _, _ = acting
    await env.m.unbind("pane-1")
    bound: list[str] = []
    real_bind = env.m.bind

    async def bind(pane_id: str, *args, **kwargs) -> dict:
        bound.append(pane_id)
        return await real_bind(pane_id, *args, **kwargs)

    monkeypatch.setattr(env.m, "bind", bind)
    out = await channel_tools.channels_bind("telegram", "7", None, pane_id="p-50", reason="ops",
                                            user_instruction=receipt("p-41"))
    assert set(out) == PENDING_KEYS and out["status"] == "pending", out
    assert out["why"] == "The pane is in another workspace."
    assert env.store.bindings() == [] and bound == []
    await change_gate.cards_sent()  # the card goes out in the background
    [(ref, card)] = gate_hooks["chat"]
    assert ref["chat_id"] == "42" and card["kind"] == "channel.bind"
    assert card["items"][0]["id"] == "telegram/default/7" and "far" in card["items"][0]["label"]
    assert gate_hooks["announced"] == []
    pressed = await change_gate.decide_by_button(button(gate_hooks), presser_is_allowed=True, pressed_in=where(gate_hooks))
    assert pressed["ok"] is True and pressed["status"] == "completed", pressed
    assert bound == ["p-50"] and [b.pane_id for b in env.store.bindings()] == ["p-50"]
    status = await channel_tools.channels_request_status(out["id"], None)
    assert status["status"] == "completed"


async def test_a_bot_is_removed_on_the_users_instruction_without_a_main_window(
    acting, gate_hooks, monkeypatch,
) -> None:
    from agent_team_backend import app, change_gate

    env, _, _ = acting
    monkeypatch.setattr(app, "has_main_window", lambda: False)
    out = await channel_tools.channels_bot_remove_request("telegram", "bot-x", None, reason="unused",
                                                          user_instruction=receipt("p-41"))
    assert out["ok"] is True and out["status"] == "pending", out
    await _confirm_in_chat(gate_hooks)
    assert ("telegram", "bot-x") not in env.store.accounts()
    [(ref, _text, _items)] = gate_hooks["summary"]
    assert ref["chat_id"] == "42"


async def test_a_chat_card_is_confirmed_without_a_main_window(acting, gate_hooks, monkeypatch) -> None:
    from agent_team_backend import app, change_gate

    env, _, _ = acting
    await env.m.unbind("pane-1")
    monkeypatch.setattr(app, "has_main_window", lambda: False)
    out = await channel_tools.channels_bind("telegram", "7", None, pane_id="p-50", reason="ops",
                                            user_instruction=receipt("p-41"))
    assert set(out) == PENDING_KEYS and out["status"] == "pending", out
    # The agent is told where the card went, never sent to a main window.
    # The card's chat is named (its platform, here Telegram), never a main window.
    assert "main window" not in out["note"] and ("Telegram" in out["note"] or "the chat" in out["note"]), out["note"]
    assert out["note"] == channel_tools._REQUEST_NOTE_CHAT.format(where="Telegram")
    assert env.store.bindings() == []
    await change_gate.cards_sent()  # the card goes out in the background
    [(ref, card)] = gate_hooks["chat"]
    assert ref["chat_id"] == "42" and card["kind"] == "channel.bind"
    pressed = await change_gate.decide_by_button(button(gate_hooks), presser_is_allowed=True, pressed_in=where(gate_hooks))
    await change_gate.flush_all_summaries()
    assert pressed["ok"] is True and pressed["status"] == "completed", pressed
    assert [b.pane_id for b in env.store.bindings()] == ["p-50"]
    assert (await channel_tools.channels_request_status(out["id"], None))["status"] == "completed"
    assert agent_requests.registry.pending() == [] and change_gate.requests.pending() == []
    [(ref, _text, _items)] = gate_hooks["summary"]
    assert ref["chat_id"] == "42"


@pytest.mark.parametrize("chat_id", ["7", "-100"], ids=["nobody-let-in", "group"])
async def test_a_bind_that_lets_someone_in_is_a_card_no_instruction_presses(
    acting, gate_hooks, chat_id: str,
) -> None:
    from agent_team_backend import change_gate

    env, _, _ = acting
    await env.m.unbind("pane-1")
    if chat_id == "7":
        env.store.remove_allow("telegram", "7", "default")
        assert channel_tools._bind_needs_user(env.m, "telegram", "default", "7", False) == (
            "Nobody in this chat has been let in yet.")
    else:
        assert channel_tools._bind_needs_user(env.m, "telegram", "default", "-100", False) == (
            "Anyone in a group chat would read the pane.")
    out = await channel_tools.channels_bind("telegram", chat_id, None, pane_id="p-50",
                                            user_instruction=receipt("p-41"))
    # Master list #3: a card only the user presses (BUTTON_ONLY_KINDS), whatever the instruction.
    assert out["status"] == "pending_confirmation", out
    [card] = change_gate.requests.pending()
    assert card.kind == ("channel.bind_new_chat" if chat_id == "7" else "channel.bind_group")
    assert [b for b in env.store.bindings() if b.pane_id == "p-50"] == []


async def test_the_status_of_a_request_filed_with_an_instruction_keeps_its_keys(acting, gate_hooks) -> None:
    env, _, _ = acting
    await env.m.unbind("pane-1")
    plain = await channel_tools.channels_bind("telegram", "7", None, pane_id="p-50")
    await agent_requests.decide(env.m, plain["id"], False)
    gated = await channel_tools.channels_bind("telegram", "7", None, pane_id="p-50",
                                              user_instruction=receipt("p-41"))
    from agent_team_backend import change_gate

    await change_gate.cards_sent()  # the card goes out in the background
    assert len(gate_hooks["chat"]) == 1
    plain_status = await channel_tools.channels_request_status(plain["id"], None)
    gated_status = await channel_tools.channels_request_status(gated["id"], None)
    assert set(gated_status) == set(plain_status) == STATUS_KEYS


def test_approving_a_pairing_takes_no_instruction() -> None:
    params = _tools()["channels_pairing_approve_request"].parameters.get("properties", {})
    assert "user_instruction" not in params


async def test_removing_one_of_two_same_named_bots_tells_the_chat_which(acting, gate_hooks, monkeypatch) -> None:
    from agent_team_backend import change_gate, change_gate_text

    env, _, _ = acting
    listed = env.m.list()
    for p in listed.get("platforms") or []:
        for bot in p.get("accounts") or []:
            bot["name"] = "Helper"
            bot["status"] = {**(bot.get("status") or {}), "identity": f"@{bot['account']}_bot"}
    twin = {"account": "bot-twin", "name": "Helper", "status": {"identity": "@twin_bot"}}
    telegram = next(p for p in listed["platforms"] if p["platform"] == "telegram")
    telegram["accounts"] = [*telegram["accounts"], twin]
    monkeypatch.setattr(env.m, "list", lambda: listed)
    out = await channel_tools.channels_bot_remove_request("telegram", "bot-x", None, user_instruction=receipt("p-41"))
    assert out["ok"] is True and out["status"] == "pending", out
    await _confirm_in_chat(gate_hooks)
    item = next(i for i in gate_hooks["summary"][0][2] if i["id"] == "telegram/bot-x")
    assert change_gate_text.item_text(item, "zh-TW") == "Helper（Telegram · @bot-x_bot）"
    assert change_gate_text.item_text(item, "en-US") == "Helper (Telegram · @bot-x_bot)"
    text = gate_hooks["summary"][0][1]
    assert "Telegram · @bot-x_bot" in text and "bot-twin" not in text


# ── taking a person off the allowed list (pairing.remove) ───────────────────


async def test_the_allowed_list_names_each_person_and_bot(acting) -> None:
    out = await channel_tools.channels_allowed("telegram")
    assert out["ok"] is True
    assert [(e["account"], e["sender_id"], e["sender_name"]) for e in out["entries"]] == [("default", "7", "alice")]


async def test_removing_a_person_on_the_users_instruction_tells_the_chat_first(acting, gate_hooks, monkeypatch) -> None:
    from agent_team_backend import change_gate

    env, _, _ = acting
    real_remove = env.m.allow_remove

    async def allow_remove(platform: str, sender_id: str, account: str = "default") -> dict:
        gate_hooks["order"].append("remove")
        return await real_remove(platform, sender_id, account)

    monkeypatch.setattr(env.m, "allow_remove", allow_remove)
    out = await channel_tools.channels_allow_remove("telegram", "7", None, user_instruction=receipt("p-41"))
    assert out["ok"] is True and out["status"] == "pending_confirmation", out
    assert env.m.gate.is_allowed("telegram", "7", "default")
    await _confirm_in_chat(gate_hooks)
    assert not env.m.gate.is_allowed("telegram", "7", "default")
    assert gate_hooks["order"] == ["summary", "remove"]
    [(_, text, items)] = gate_hooks["summary"]
    assert [i["label"] for i in items] == ["alice"] and "7" not in json.dumps(items[0].get("detail") or {}, ensure_ascii=False)
    assert change_gate.requests.pending() == []


async def test_removing_a_person_without_an_instruction_waits_for_the_users_yes(acting, gate_hooks) -> None:
    from agent_team_backend import change_gate, change_gate_text

    env, _, _ = acting
    out = await channel_tools.channels_allow_remove("telegram", "7", None)
    assert out["status"] == "pending_confirmation", out
    assert env.m.gate.is_allowed("telegram", "7", "default")
    [request] = gate_hooks["announced"]
    card = change_gate_text.card_text(request, "zh-TW")
    assert card.split("\n")[0] == "lead 想從允許名單移除成員，要執行嗎？"
    assert "\u2022 alice（default）" in card and "移除後，這個人無法再透過機器人下指令。" in card
    assert change_gate_text.card_text(request, "en-US").split("\n")[0] == (
        "lead wants to remove a member from the allowed list. Go ahead?")
    assert "Once removed, this person can no longer give commands through the bot." in change_gate_text.card_text(
        request, "en-US")
    decided = await change_gate.decide(request["request_id"], True)
    assert decided["ok"] is True, decided
    assert not env.m.gate.is_allowed("telegram", "7", "default")


async def test_a_turned_down_removal_keeps_the_person(acting, gate_hooks) -> None:
    from agent_team_backend import change_gate

    env, _, _ = acting
    out = await channel_tools.channels_allow_remove("telegram", "7", None)
    [request] = gate_hooks["announced"]
    await change_gate.decide(request["request_id"], False)
    assert out["status"] == "pending_confirmation" and env.m.gate.is_allowed("telegram", "7", "default")


async def test_someone_not_on_the_list_cannot_be_removed(acting, gate_hooks) -> None:
    out = await channel_tools.channels_allow_remove("telegram", "999", None, user_instruction=receipt("p-41"))
    assert out["error_code"] == "not-allowed" and gate_hooks["announced"] == []


def test_only_removing_a_person_leaves_the_trust_kinds() -> None:
    from agent_team_backend import change_gate

    assert not change_gate.is_trust_kind("pairing.remove") and change_gate.is_delete_kind("pairing.remove")
    # Letting someone in is asked by a card only a press confirms (BUTTON_ONLY_KINDS).
    assert not change_gate.is_trust_kind("pairing.approve")
    for kind in ("pairing.add", "pairing.allow", "pairing.remove_all", "pairing"):
        assert change_gate.is_trust_kind(kind), kind


async def test_approving_a_pairing_through_the_gate_waits_for_a_press(acting, gate_hooks) -> None:
    from agent_team_backend import change_gate

    async def apply(items: list[dict]) -> list[dict]:
        raise AssertionError("only a press on the card lets someone in")

    out = await change_gate.run({"pane_id": "p-41"}, "pairing.approve", "", [{"id": "telegram/default/42"}],
                                "", receipt("p-41"), apply)
    assert out["status"] == "pending_confirmation", out


def test_several_members_are_counted_and_each_names_its_bot() -> None:
    from agent_team_backend import change_gate_text

    items = [{"id": f"telegram/a/{i}", "label": name, "detail": {"qualifier": "Helper"}}
             for i, name in enumerate(["王小明", "Ann", "Bob"])]
    card = change_gate_text.card_text({"kind": "pairing.remove", "items": items,
                                       "requester": {"pane_name": "lead"}}, "zh-TW").split("\n")
    assert card[0] == "lead 想從允許名單移除 3 個成員，要執行嗎？"
    assert card[1:4] == ["\u2022 王小明（Helper）", "\u2022 Ann（Helper）", "\u2022 Bob（Helper）"]
    en = change_gate_text.card_text({"kind": "pairing.remove", "items": items, "requester": {"pane_name": "lead"}},
                                    "en-US").split("\n")[0]
    assert en == "lead wants to remove 3 members from the allowed list. Go ahead?"


def _speaker_receipt(pane_id: str, sender_id: str, account: str = "default") -> str:
    from agent_team_backend import user_commands

    return user_commands.issue(pane_id, "telegram", "remove them",
                               {"channel": "telegram", "account": account, "chat_id": sender_id,
                                "sender_id": sender_id, "lang": "en-US"})


async def test_the_account_giving_the_instruction_cannot_remove_itself(acting, gate_hooks) -> None:
    env, _, _ = acting
    out = await channel_tools.channels_allow_remove("telegram", "7", None,
                                                    user_instruction=_speaker_receipt("p-41", "7"))
    assert out["ok"] is False and out["code"] == "CHANGE_REFUSED", out
    assert out["error"] == "You can't remove the account you're giving commands from."
    assert env.m.gate.is_allowed("telegram", "7", "default")
    assert gate_hooks["announced"] == [] and gate_hooks["summary"] == []


async def test_someone_else_is_removed_on_the_speakers_instruction(acting, gate_hooks) -> None:
    env, _, _ = acting
    env.store.add_allow("telegram", "8", "bob", 0)
    out = await channel_tools.channels_allow_remove("telegram", "8", None,
                                                    user_instruction=_speaker_receipt("p-41", "7"))
    assert out["ok"] is True and out["status"] == "pending_confirmation", out
    await _confirm_in_chat(gate_hooks)
    assert not env.m.gate.is_allowed("telegram", "8", "default") and env.m.gate.is_allowed("telegram", "7", "default")


def test_a_batch_naming_the_speaker_is_refused_whole() -> None:
    from agent_team_backend import user_commands
    from agent_team_backend.mcp_server.channel_tools import speaker_refusal

    rid = _speaker_receipt("p-41", "7")
    rec = user_commands.verify(rid, "p-41")
    items = [{"id": "telegram/default/8"}, {"id": "telegram/default/7"}]
    refused = speaker_refusal(rec, items)
    assert refused is not None and refused["code"] == "CHANGE_REFUSED"
    assert speaker_refusal(rec, [{"id": "telegram/default/8"}, {"id": "telegram/other/7"}]) is None
    local = user_commands.verify(user_commands.issue("p-41", "local", "remove them"), "p-41")
    assert speaker_refusal(local, items) is None


def test_the_refusal_is_worded_for_the_user() -> None:
    from agent_team_backend import change_gate_text

    assert change_gate_text.speaker_refusal_text("zh-TW") == "不能移除你正在用來下指令的這個帳號。"
    assert change_gate_text.speaker_refusal_text("en-US") == "You can't remove the account you're giving commands from."


async def test_a_speaker_refusal_is_audited_without_the_sender_id(acting, gate_hooks) -> None:
    from agent_team_backend import change_gate

    sender = "70" + "4219"  # built at run time, so the check below cannot match this source line
    env, _, _ = acting
    env.store.add_allow("telegram", sender, "carol", 0)
    out = await channel_tools.channels_allow_remove("telegram", sender, None,
                                                    user_instruction=_speaker_receipt("p-41", sender))
    assert out["code"] == "CHANGE_REFUSED", out
    rows = [r for r in change_gate.audit().recent() if r["kind"] == "pairing.remove"]
    assert [r["status"] for r in rows] == ["refused"]
    assert "speaker_self" in json.dumps(rows[0], ensure_ascii=False, default=str)
    assert sender not in json.dumps(rows, ensure_ascii=False, default=str)


class _Gate:
    def __init__(self, allowed: set[str]) -> None:
        self.allowed = allowed

    def is_allowed(self, platform: str, sender_id: str, account: str = "default") -> bool:
        return sender_id in self.allowed


class _Chats:
    """A manager that has seen one chat."""

    def __init__(self, chat: dict, allowed: set[str]) -> None:
        self.chat, self.gate = chat, _Gate(allowed)

    def locations(self, platform: str, account: str) -> dict:
        return {"ok": True, "locations": [self.chat]}


@pytest.mark.parametrize("platform", ["slack", "discord"])
def test_a_direct_chat_on_any_platform_is_not_taken_for_a_group(platform: str) -> None:
    # A Slack or Discord DM's id is not its sender's (D123, not U9): the chat as the
    # manager remembered it says who that one sender is.
    dm = {"chat_id": "D123", "kind": "direct", "sender_id": "U9"}
    assert channel_tools._bind_needs_user(_Chats(dm, {"U9"}), platform, "default", "D123", False) == ""
    assert channel_tools._bind_needs_user(_Chats(dm, set()), platform, "default", "D123", False) == (
        "Nobody in this chat has been let in yet.")
    group = {"chat_id": "C77", "kind": "group", "sender_id": ""}
    assert channel_tools._bind_needs_user(_Chats(group, {"U9"}), platform, "default", "C77", False) == (
        channel_tools._GROUP_WHY)


@pytest.mark.parametrize("platform", ["matrix", "some-plugin-bridge"])
def test_a_direct_chat_that_can_gain_members_stays_the_users_to_bind(platform: str) -> None:
    # A Matrix "direct" room is a guess from its member count and can be joined
    # later; a plugin bridge's is whatever the plugin says. Only a platform whose DM
    # is one to one by its nature skips the user.
    dm = {"chat_id": "!room", "kind": "direct", "sender_id": "@ann:example.org"}
    assert channel_tools._bind_needs_user(_Chats(dm, {"@ann:example.org"}), platform, "default", "!room", False) == (
        channel_tools._GROUP_WHY)
