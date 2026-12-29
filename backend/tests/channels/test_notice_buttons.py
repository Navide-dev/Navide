"""Buttons on chat notices (channels/notice_buttons.py): the short-token registry, who may
press, and what an expired button answers. Fake adapters and seams; no real bot."""

from __future__ import annotations

import sys
from typing import Any

import pytest

import agent_team_backend.channels as channels_pkg
from agent_team_backend.channels import notice_buttons, notice_text
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.manager import _bot_key

from .test_manager import Env, env, fast_timers  # noqa: F401 — pytest fixtures

ME = "7"


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch):
    monkeypatch.setattr(notice_buttons, "REGISTRY", notice_buttons.Registry())
    monkeypatch.setattr(notice_buttons, "ACTIONS", dict(notice_buttons.ACTIONS))
    monkeypatch.setattr(notice_buttons, "REFRESH", dict(notice_buttons.REFRESH))


@pytest.fixture
def dm(env: Env, monkeypatch) -> Env:
    """The owner's direct chat with the main bot, bound to a pane."""
    env.store.remember_chat("telegram", _bot_key(env.tg), ME, "me", "direct", False, 1)
    env.store.bind("pane-dm", Location("telegram", "default", ME, "", "me"), verbosity="full")
    env.fake.agents["pane-dm"] = "claude"
    monkeypatch.setattr(channels_pkg, "get_manager", lambda: env.m)
    return env


async def press(env: Env, data: str, *, sender: str = ME, direct: bool = True) -> None:
    await env.inbound("", chat=ME if direct else "-100", thread="" if direct else "50",
                      direct=direct, sender=sender, callback=data)


def last(env: Env) -> str:
    return env.tg.texts()[-1]


def card(env: Env, text: str) -> list[tuple[str, str]]:
    """The labels and callbacks a sent text carried."""
    return env.tg.buttons.get(text, [])


def labels(env: Env, text: str) -> list[str]:
    return [label for label, _data in card(env, text)]


# ── the registry ──────────────────────────────────────────────────────────


def test_a_token_fits_telegrams_callback_limit_and_stands_for_its_arguments() -> None:
    reg = notice_buttons.Registry()
    data = reg.issue("rc", pane_id="p" * 36, workspace_path="/a/very/long/workspace/path" * 4)
    assert data.startswith(notice_buttons.CALLBACK_PREFIX)
    assert len(data.encode("utf-8")) <= 64
    code, entry = reg.lookup(data)
    assert code == "rc" and entry is not None
    assert entry.args == {"pane_id": "p" * 36, "workspace_path": "/a/very/long/workspace/path" * 4}


def test_a_token_lives_at_least_a_day_then_expires() -> None:
    now = [1000.0]
    reg = notice_buttons.Registry(clock=lambda: now[0])
    data = reg.issue("rc", pane_id="x")
    assert notice_buttons.TTL_S >= 24 * 3600
    now[0] += 24 * 3600
    assert reg.lookup(data)[1] is not None
    now[0] += notice_buttons.TTL_S
    assert reg.lookup(data) == ("rc", None)


def test_a_token_names_one_action_only() -> None:
    reg = notice_buttons.Registry()
    data = reg.issue("rc", pane_id="x")
    forged = data.replace(":rc:", ":rk:")
    assert reg.lookup(forged) == ("rk", None)


# ── pressing ──────────────────────────────────────────────────────────────


async def test_the_user_in_a_direct_chat_runs_the_buttons_action(dm: Env) -> None:
    calls: list[dict[str, Any]] = []

    @notice_buttons.action("zz")
    async def _handler(manager, msg, args, lang) -> bool:
        calls.append(args)
        await manager._reply(msg, "done")
        return True

    data = notice_buttons.REGISTRY.issue("zz", pane_id="p1")
    await press(dm, data)
    assert calls == [{"pane_id": "p1"}]
    assert last(dm) == "done"
    assert dm.fake.delivered == []


async def test_the_same_button_pressed_twice_does_its_action_once(dm: Env) -> None:
    calls: list[dict[str, Any]] = []

    @notice_buttons.action("zz")
    async def _handler(manager, msg, args, lang) -> bool:
        calls.append(args)
        await manager._reply(msg, "done")
        return True

    data = notice_buttons.REGISTRY.issue("zz", pane_id="p1")
    await press(dm, data)
    await press(dm, data)
    assert calls == [{"pane_id": "p1"}]
    assert last(dm) == notice_text.text("zh-TW", "expired")


async def test_a_press_that_did_not_get_done_can_be_pressed_again(dm: Env) -> None:
    calls: list[dict[str, Any]] = []

    @notice_buttons.action("zz")
    async def _handler(manager, msg, args, lang) -> bool:
        calls.append(args)
        await manager._reply(msg, "not yet")
        return len(calls) == 2

    data = notice_buttons.REGISTRY.issue("zz", pane_id="p1")
    for _ in range(3):
        await press(dm, data)
    assert len(calls) == 2
    assert last(dm) == notice_text.text("zh-TW", "expired")


async def test_a_press_in_a_group_from_someone_not_allowlisted_does_nothing(dm: Env) -> None:
    calls: list[dict[str, Any]] = []

    @notice_buttons.action("zz")
    async def _handler(manager, msg, args, lang) -> None:
        calls.append(args)

    data = notice_buttons.REGISTRY.issue("zz", pane_id="p1")
    sent = len(dm.tg.sent)
    await press(dm, data, sender="999", direct=False)
    assert calls == []
    assert dm.fake.delivered == []
    assert len(dm.tg.sent) == sent


async def test_a_schedule_card_pressed_in_a_group_points_to_the_private_chat(dm: Env, jobs) -> None:
    await dm.m.notify_schedule_not_sent(name="每週快報", target_pane_id="gone-1", workspace="/ws", job_id="j1")
    data = card(dm, last(dm))[0][1]
    await press(dm, data, direct=False)  # the fixture's group topic, the user pressing
    assert last(dm) == notice_text.text("zh-TW", "press_in_private")
    assert jobs == [] and dm.fake.delivered == []
    await press(dm, data)  # still works in the private chat
    assert last(dm) == notice_text.text("zh-TW", "pick_title", name="每週快報")


async def test_an_expired_button_says_so_and_sends_the_current_card_again(dm: Env) -> None:
    resent: list[str] = []

    async def refresh(manager, msg, lang) -> None:
        resent.append(lang)
        await manager._reply(msg, "current card", [notice_buttons.button(lang, "expired", "zz")])

    @notice_buttons.action("zz", refresh=refresh)
    async def _handler(manager, msg, args, lang) -> None:
        raise AssertionError("an expired token must not run")

    await press(dm, notice_buttons.CALLBACK_PREFIX + "zz:gone-token")
    assert notice_text.text("zh-TW", "expired") in dm.tg.texts()
    assert resent == ["zh-TW"]
    assert last(dm) == "current card" and len(card(dm, "current card")) == 1


async def test_an_expired_button_of_any_other_kind_still_answers(dm: Env) -> None:
    await press(dm, notice_buttons.CALLBACK_PREFIX + "qq:gone-token")
    assert last(dm) == notice_text.text("zh-TW", "expired")


async def test_a_failing_action_answers_instead_of_going_quiet(dm: Env) -> None:
    @notice_buttons.action("zz")
    async def _handler(manager, msg, args, lang) -> None:
        raise RuntimeError("boom")

    await press(dm, notice_buttons.REGISTRY.issue("zz"))
    assert last(dm) == notice_text.text("zh-TW", "failed")


# ── 27: a pane's health ───────────────────────────────────────────────────


@pytest.fixture
def window(monkeypatch) -> dict[str, Any]:
    """A fake Navide window answering ui.invoke requests: ``answers[action]`` is its
    reply; every request is kept in ``asked``."""
    from agent_team_backend.mcp_server import server as mcp

    fake: dict[str, Any] = {"asked": [], "answers": {}}

    async def ui_request(workspace_path, op, *, caller=None, action=None, args=None, is_global=False,
                         route_pane_id=""):
        fake["asked"].append({"workspace_path": workspace_path, "action": action, "args": args,
                              "route_pane_id": route_pane_id, "caller": getattr(caller, "kind", None)})
        return fake["answers"].get(action, {"ok": False, "error_code": "ui_no_window"})

    monkeypatch.setattr(mcp, "_ui_request", ui_request)
    return fake


async def test_a_pane_that_lost_its_tools_gets_a_reconnect_button(dm: Env, window) -> None:
    await dm.m.notify_mcp_disconnected("api", "pane-dm", "/ws", "")
    text = last(dm)
    assert "下方「重連」" in text and "在 Navide 對該分格" not in text
    assert labels(dm, text) == [notice_text.text("zh-TW", "reconnect_button")]
    window["answers"]["ui.pane.reconnectMcp"] = {"ok": True, "result": {"sent": True}}
    await press(dm, card(dm, text)[0][1])
    assert window["asked"] == [{"workspace_path": "/ws", "action": "ui.pane.reconnectMcp",
                                "args": {"paneId": "pane-dm"}, "route_pane_id": "pane-dm", "caller": "host"}]
    assert last(dm) == notice_text.text("zh-TW", "reconnect_sent", pane="api")


async def test_reconnecting_a_busy_or_stopped_pane_says_what_to_do_next(dm: Env, window) -> None:
    await dm.m.notify_mcp_never_connected("api", "pane-dm", "/ws", "")
    data = card(dm, last(dm))[0][1]
    window["answers"]["ui.pane.reconnectMcp"] = {"ok": True, "result": {"sent": False, "reason": "busy"}}
    await press(dm, data)
    assert last(dm) == notice_text.text("zh-TW", "reconnect_busy", pane="api")
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "reconnect_button")]
    window["answers"]["ui.pane.reconnectMcp"] = {"ok": True, "result": {"sent": False, "reason": "not-running"}}
    await press(dm, data)
    assert last(dm) == notice_text.text("zh-TW", "reconnect_not_running", pane="api")
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "reclaim_button")]


async def test_reconnect_without_a_window_says_so(dm: Env, window) -> None:
    await dm.m.notify_mcp_never_connected("api", "pane-dm", "/ws", "")
    await press(dm, card(dm, last(dm))[0][1])
    assert last(dm) == notice_text.text("zh-TW", "reconnect_no_window")


async def test_the_tool_service_notice_restarts_it_from_the_chat(dm: Env, monkeypatch) -> None:
    from agent_team_backend.mcp_server import health

    restarts: list[str] = []

    async def soft_restart(trigger: str) -> dict[str, Any]:
        restarts.append(trigger)
        return {"ok": True}

    monkeypatch.setattr(health, "soft_restart", soft_restart)
    await dm.m.notify_mcp_endpoint_down()
    text = last(dm)
    assert "後端" not in text and "回到" not in text and "MCP" not in text
    assert labels(dm, text) == [notice_text.text("zh-TW", "restart_tools_button")]
    await press(dm, card(dm, text)[0][1])
    assert restarts == ["chat"]
    assert last(dm) == notice_text.text("zh-TW", "restart_tools_ok")


async def test_an_expired_restart_button_sends_the_card_again_while_still_down(dm: Env, monkeypatch) -> None:
    from agent_team_backend.channels import quick_menu
    from agent_team_backend.mcp_server import health

    monkeypatch.setattr(health, "snapshot", lambda: {"probe_state": "down"})
    await press(dm, notice_buttons.CALLBACK_PREFIX + "mt:gone-token")
    assert last(dm) == quick_menu.text("zh-TW", "mcp_endpoint_down")
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "restart_tools_button")]
    monkeypatch.setattr(health, "snapshot", lambda: {"probe_state": "ok"})
    await press(dm, notice_buttons.CALLBACK_PREFIX + "mt:gone-token")
    assert last(dm) == notice_text.text("zh-TW", "expired")


async def test_a_pane_not_brought_back_can_be_rescued_or_reclaimed_from_the_chat(dm: Env, window) -> None:
    from agent_team_backend import pane_rescue

    row = pane_rescue._clean({"trigger": "auto", "pane_id": "pane-dm", "name": "api", "workspace_path": "/ws",
                              "problems": ["exited"], "ok": False})
    buttons = pane_rescue.notice_buttons("zh-TW", row, "pane-dm")
    await dm.m._notify_pane_chats(pane_rescue.notice_text("zh-TW", row), "pane-dm", "/ws", "", buttons)
    text = last(dm)
    assert "請到 Navide" not in text
    assert labels(dm, text) == [notice_text.text("zh-TW", "rescue_again_button"),
                                notice_text.text("zh-TW", "reclaim_button")]
    rescue, reclaim = (data for _label, data in card(dm, text))

    window["answers"]["ui.pane.rescue"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": False, "needsUser": ["login-expired"]}]}}
    await press(dm, rescue)
    # Only the user can settle a login: bringing it back again is not offered.
    assert "api" in last(dm) and labels(dm, last(dm)) == [notice_text.text("zh-TW", "reclaim_button")]

    window["answers"]["ui.pane.rescue"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": True, "rescued": True, "newPaneId": "pane-new"}]}}
    await press(dm, notice_buttons.REGISTRY.issue("rs", pane_id="pane-dm", workspace_path="/ws", pane="api"))
    assert window["asked"][-1]["args"] == {"paneIds": ["pane-dm"], "trigger": "manual", "by": "chat:telegram"}
    assert last(dm) == notice_text.text("zh-TW", "rescue_ok", pane="api")

    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": [], "refused": [
        {"paneId": "pane-dm", "reason": "not-idle"}]}}
    await press(dm, reclaim)
    assert window["asked"][-1]["action"] == "ui.pane.reclaim"
    assert window["asked"][-1]["args"] == {"paneId": "pane-dm"}
    assert last(dm) == notice_text.text("zh-TW", "reclaim_refused_running", pane="api")
    again = card(dm, last(dm))[0][1]  # the reply's own button: the card's is spent, one live at a time
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": ["pane-dm"], "refused": []}}
    await press(dm, again)
    assert last(dm) == notice_text.text("zh-TW", "reclaim_ok", pane="api")


MENU_OPTIONS = ["Resume from summary (instant, recommended)", "Resume full session as-is"]


def _on_menu(dm: Env, pane_id: str = "pane-dm") -> None:
    """The pane parked on Claude Code's resume-from-summary menu."""
    dm.fake.states[pane_id] = {"exists": True, "busy": True, "display_status": "awaiting"}
    dm.fake.kind = "question"
    dm.fake.prompt = "This session is 12h 3m old and 354.4k tokens."
    dm.fake.options = list(MENU_OPTIONS)


def test_the_resume_menu_has_a_label_in_every_language() -> None:
    from agent_team_backend.channels import quick_menu

    for lang in quick_menu.STRINGS:
        assert quick_menu.rescue_problems_text(lang, ["resume-menu"]), lang


async def test_a_pane_on_a_menu_says_why_it_is_not_back_and_its_menu_is_sent_to_answer(dm: Env, window) -> None:
    # 12-17: "還沒接回（-）" with the menu nowhere in the chat: nothing to press but a
    # rescue that cannot answer a menu and a reclaim that a menu refuses.
    _on_menu(dm)
    window["answers"]["ui.pane.rescue"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": False, "problems": ["resume-menu"], "needsUser": ["resume-menu"]}]}}
    data = notice_buttons.REGISTRY.issue("rs", pane_id="pane-dm", workspace_path="/ws", pane="api")
    await press(dm, data)
    texts = dm.tg.texts()
    assert notice_text.text("zh-TW", "rescue_not_yet", pane="api", why="停在選單等回答") in texts
    assert not any("（-）" in t for t in texts)
    menu = texts[-1]
    assert menu.startswith("⏸ 分格需要確認")
    assert [label for label, _ in card(dm, menu)] == [f"1. {MENU_OPTIONS[0]}"[:40], f"2. {MENU_OPTIONS[1]}"]


async def test_a_pane_not_on_a_menu_gets_no_menu_card(dm: Env, window) -> None:
    window["answers"]["ui.pane.rescue"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": False, "needsUser": ["login-expired"]}]}}
    data = notice_buttons.REGISTRY.issue("rs", pane_id="pane-dm", workspace_path="/ws", pane="api")
    await press(dm, data)
    assert not any(t.startswith("⏸ 分格需要確認") for t in dm.tg.texts())


async def test_the_watchs_notice_of_a_pane_on_a_menu_sends_its_menu_too(dm: Env, window, tmp_path,
                                                                         monkeypatch) -> None:
    from agent_team_backend import pane_rescue

    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(pane_rescue, "_last_notice", {})
    monkeypatch.setattr(pane_rescue, "_last_told", {})
    _on_menu(dm)
    await pane_rescue.record({"trigger": "auto", "pane_id": "pane-dm", "name": "api", "workspace_path": "/ws",
                              "problems": ["resume-menu"], "needs_user": ["resume-menu"], "ok": False})
    texts = dm.tg.texts()
    assert quick_menu_text("pane_rescue_needs_user", pane="api", why="停在選單等回答") in texts
    assert texts[-1].startswith("⏸ 分格需要確認")


def quick_menu_text(key: str, **kw: Any) -> str:
    from agent_team_backend.channels import quick_menu

    return quick_menu.text("zh-TW", key, **kw)


async def _reclaim_refused(dm: Env, window, reason: str) -> str:
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": [], "refused": [
        {"paneId": "pane-dm", "reason": reason}]}}
    await press(dm, notice_buttons.REGISTRY.issue("rk", pane_id="pane-dm", workspace_path="/ws", pane="api"))
    return next(t for t in reversed(dm.tg.texts()) if "不能回收：" in t)


@pytest.mark.parametrize(("reason", "status", "key", "force"), [
    ("not-idle", "awaiting", "reclaim_refused_menu", True),
    ("focused", "idle", "reclaim_refused_focused", True),
    ("not-idle", "running", "reclaim_refused_running", False),
    ("mid-turn", "idle", "reclaim_refused_running", False),
    ("has-draft", "idle", "reclaim_refused_draft", False),
    ("has-queued-messages", "idle", "reclaim_refused_queued", False),
    ("rebuilding", "idle", "reclaim_refused", False),
    ("stage-watched", "idle", "reclaim_refused", False),
])
async def test_a_refused_reclaim_says_the_real_reason(dm: Env, window, reason, status, key, force) -> None:
    dm.fake.states["pane-dm"] = {"exists": True, "busy": False, "display_status": status}
    text = await _reclaim_refused(dm, window, reason)
    assert text == notice_text.text("zh-TW", key, pane="api")
    want = "reclaim_force_button" if force else "reclaim_button"
    assert labels(dm, text) == [notice_text.text("zh-TW", want)]


async def test_reclaim_anyway_forces_past_the_menu_or_the_screen_only(dm: Env, window) -> None:
    _on_menu(dm)
    text = await _reclaim_refused(dm, window, "not-idle")
    assert dm.tg.texts()[-1].startswith("⏸ 分格需要確認")  # the menu, to answer instead
    anyway = card(dm, text)[0][1]
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": [], "refused": [
        {"paneId": "pane-dm", "reason": "has-draft"}]}}
    await press(dm, anyway)
    assert window["asked"][-1]["args"] == {"paneId": "pane-dm", "force": "chat"}
    assert last(dm) == notice_text.text("zh-TW", "reclaim_refused_draft", pane="api")
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "reclaim_button")]
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": ["pane-dm"], "refused": []}}
    text = await _reclaim_refused(dm, window, "focused")
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": ["pane-dm"], "refused": []}}
    await press(dm, card(dm, text)[0][1])
    assert window["asked"][-1]["args"] == {"paneId": "pane-dm", "force": "chat"}
    assert last(dm) == notice_text.text("zh-TW", "reclaim_ok", pane="api")


def test_every_new_reclaim_text_is_in_every_language() -> None:
    keys = ("reclaim_refused_menu", "reclaim_refused_focused", "reclaim_refused_running", "reclaim_refused_draft",
            "reclaim_refused_queued", "reclaim_force_button")
    for lang, strings in notice_text.STRINGS.items():
        for key in keys:
            assert key in strings, (lang, key)


# ── 30: a pipeline run ────────────────────────────────────────────────────


@pytest.fixture
def pipelines(monkeypatch, env: Env):
    from types import SimpleNamespace

    from agent_team_backend import app, pipeline_notices

    # The run's workspace is the owner's pane's: a chat related to the run.
    monkeypatch.setattr(env.m._seams, "pane_workspace", lambda pane_id: "/ws" if pane_id == "pane-dm" else "")  # noqa: SLF001
    pipeline_notices._reset_for_tests()
    monkeypatch.setattr(app, "stages_store", SimpleNamespace(list_pipelines=lambda: [{"id": "pl-1", "name": "發版"}]),
                        raising=False)
    current = {"run": "runs/first/pipeline.log"}
    monkeypatch.setattr(app, "project_store", SimpleNamespace(
        peek=lambda ws: SimpleNamespace(log_file_name=current["run"])), raising=False)
    yield current
    pipeline_notices._reset_for_tests()


async def test_a_stalled_run_can_continue_from_the_chat(dm: Env, window, pipelines) -> None:
    from agent_team_backend import pipeline_limits
    from agent_team_backend.channels import notices

    sent: list[dict[str, Any]] = []

    class Session:
        async def send_json(self, frame: dict[str, Any]) -> None:
            sent.append(frame)

    await pipeline_limits.stalled_notice(Session(), "m1", "pipeline.stalled_notice",
                                         {"name": "發版", "step": "測試", "workspace_path": "/ws"})
    text = last(dm)
    assert text == notices.text("zh-TW", "pipeline_stalled", name="發版", step="測試")
    assert "到 Navide" not in text
    assert labels(dm, text) == [notice_text.text("zh-TW", "continue_button")]
    window["answers"]["ui.pipeline.resume"] = {"ok": False, "error_code": "ui_action_failed"}
    await press(dm, card(dm, text)[0][1])
    assert last(dm) == notice_text.text("zh-TW", "pipeline_not_resumed", name="發版")
    window["answers"]["ui.pipeline.resume"] = {"ok": True, "result": {"state": "running"}}
    await press(dm, card(dm, text)[0][1])
    assert window["asked"][-1] == {"workspace_path": "/ws", "action": "ui.pipeline.resume", "args": {"byUser": True},
                                   "route_pane_id": "", "caller": "host"}
    assert last(dm) == notice_text.text("zh-TW", "pipeline_resumed", name="發版")
    asked = len(window["asked"])
    await press(dm, card(dm, text)[0][1])  # pressed again: already done
    assert len(window["asked"]) == asked and last(dm) == notice_text.text("zh-TW", "expired")


async def test_a_gate_can_be_approved_or_sent_back_from_the_chat(dm: Env, window, pipelines) -> None:
    from agent_team_backend import pipeline_limits, pipeline_notices

    sent: list[dict[str, Any]] = []

    class Session:
        async def send_json(self, frame: dict[str, Any]) -> None:
            sent.append(frame)

    await pipeline_limits.gate_notice(Session(), "m0", "pipeline.gate_notice", {"workspace_path": "/ws"})
    assert sent[-1]["ok"] is False
    pipeline_notices.note_starter("/ws", "pane-dm")
    await pipeline_limits.gate_notice(Session(), "m1", "pipeline.gate_notice", {
        "workspace_path": "/ws", "node_id": "g1", "label": "人工審核", "prompt": "看一下報告", "name": "發版"})
    text = last(dm)
    assert "人工審核" in text and "看一下報告" in text and notice_text.text("zh-TW", "pipeline_gate_cost") in text
    assert labels(dm, text) == [notice_text.text("zh-TW", "gate_pass_button"),
                                notice_text.text("zh-TW", "gate_reject_button")]
    approve, back = (data for _label, data in card(dm, text))
    window["answers"]["ui.pipeline.gate_pass"] = {"ok": True, "result": {"gateId": "g1"}}
    await press(dm, approve)
    assert window["asked"][-1]["action"] == "ui.pipeline.gate_pass"
    assert window["asked"][-1]["args"] == {"nodeId": "g1", "byUser": True}
    assert last(dm) == notice_text.text("zh-TW", "gate_passed", gate="人工審核", name="發版")
    asked = len(window["asked"])
    await press(dm, approve)  # pressed again: already done
    assert len(window["asked"]) == asked and last(dm) == notice_text.text("zh-TW", "expired")
    window["answers"]["ui.pipeline.gate_reject"] = {"ok": False, "error_code": "ui_action_failed"}
    await press(dm, back)
    assert last(dm) == notice_text.text("zh-TW", "gate_gone", gate="人工審核")


async def test_an_old_card_pressed_after_another_run_started_does_nothing(dm: Env, window, pipelines) -> None:
    from agent_team_backend import pipeline_notices

    await pipeline_notices.gate("/ws", "發版", "人工審核", "", "g1")
    approve, back = (data for _label, data in card(dm, last(dm)))
    await pipeline_notices.ended("/ws", "pl-1", "failed")
    resume = card(dm, last(dm))[0][1]
    pipelines["run"] = "runs/second/pipeline.log"  # a new run of the same workspace
    window["answers"]["ui.pipeline.gate_pass"] = {"ok": True, "result": {"gateId": "g1"}}
    window["answers"]["ui.pipeline.resume"] = {"ok": True, "result": {"state": "running"}}
    for data in (approve, back, resume):
        await press(dm, data)
        assert last(dm) == notice_text.text("zh-TW", "card_run_ended")
    assert window["asked"] == []


async def test_a_run_that_ends_says_so_and_a_failed_one_can_continue(dm: Env, window, pipelines) -> None:
    from agent_team_backend import pipeline_notices

    await pipeline_notices.ended("/ws", "pl-1", "completed")
    assert last(dm) == notice_text.text("zh-TW", "pipeline_completed", name="發版")
    assert labels(dm, last(dm)) == []
    await pipeline_notices.ended("/ws", "pl-1", "aborted")
    assert last(dm) == notice_text.text("zh-TW", "pipeline_aborted", name="發版")
    await pipeline_notices.ended("/ws", "pl-1", "failed")
    assert last(dm) == notice_text.text("zh-TW", "pipeline_failed", name="發版")
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "continue_button")]


async def test_a_run_started_by_a_pane_is_told_to_that_panes_chats(dm: Env, pipelines, monkeypatch) -> None:
    from agent_team_backend import pipeline_notices

    reached: list[str] = []

    async def pane_chats(text, pane_id, workspace_path, parent_pane_id, buttons=None) -> int:
        reached.append(pane_id)
        return 1

    monkeypatch.setattr(dm.m, "_notify_pane_chats", pane_chats)
    pipeline_notices.note_starter("/ws", "pane-dm")
    await pipeline_notices.ended("/ws", "pl-1", "aborted")
    assert reached == ["pane-dm"]
    sent = len(dm.tg.sent)
    # Started at the computer in a workspace no chat is bound to: only the computer shows it.
    await pipeline_notices.ended("/other", "pl-1", "aborted")
    assert reached == ["pane-dm"] and len(dm.tg.sent) == sent


# ── 31: a scheduled job ───────────────────────────────────────────────────


@pytest.fixture
def jobs(monkeypatch):
    """A fake scheduler service and the panes a job could go to."""
    from types import SimpleNamespace

    from agent_team_backend import agent_messaging, scheduler

    calls: list[tuple[str, Any]] = []
    store = {"j1": {"id": "j1", "name": "每週快報", "enabled": False,
                    "action": {"kind": "message", "workspace": "/ws", "pane_id": "gone-1", "text": "寫快報"}}}

    async def get_job(job_id):
        return store.get(job_id)

    async def upsert(spec, actor):
        calls.append(("upsert", spec))
        return {"ok": True}

    async def set_enabled(job_id, enabled, actor):
        calls.append(("set_enabled", (job_id, enabled)))
        return {"ok": True}

    async def release_hold(job_id, actor):
        calls.append(("release_hold", job_id))
        return {"ok": True, "released": True}

    service = SimpleNamespace(store=SimpleNamespace(get_job=get_job), upsert=upsert, set_enabled=set_enabled,
                              release_hold=release_hold)
    monkeypatch.setattr(scheduler, "get_service", lambda: service)
    panes = [SimpleNamespace(pane_id="p-docs", name="docs", workspace_path="/other"),
             SimpleNamespace(pane_id="p-api", name="api", workspace_path="/ws")]
    monkeypatch.setattr(agent_messaging, "list_panes", lambda workspace_path=None: panes)
    monkeypatch.setattr(agent_messaging, "current", lambda pane_id: next((p for p in panes if p.pane_id == pane_id), None))
    return calls


async def test_a_job_not_sent_can_be_pointed_at_another_pane(dm: Env, jobs) -> None:
    from agent_team_backend.channels import notices

    await dm.m.notify_schedule_not_sent(name="每週快報", target_pane_id="gone-1", workspace="/ws", job_id="j1")
    text = last(dm)
    assert "通知中心" not in text and "排程面板" not in text
    assert labels(dm, text) == [notice_text.text("zh-TW", "pick_pane_button")]
    await press(dm, card(dm, text)[0][1])
    assert last(dm) == notice_text.text("zh-TW", "pick_title", name="每週快報")
    assert labels(dm, last(dm)) == ["api", "docs"]  # its own workspace's panes first
    await press(dm, card(dm, last(dm))[0][1])
    assert jobs == [("upsert", {"id": "j1", "action": {"kind": "message", "workspace": "/ws", "pane_id": "p-api",
                                                       "pane_name": "api", "text": "寫快報"}})]
    assert last(dm) == notice_text.text("zh-TW", "picked", name="每週快報", pane="api")
    assert notices.text("zh-TW", "schedule_reason_gone") in text


async def test_a_job_turned_off_for_a_missing_pane_is_repointed_and_enabled(dm: Env, jobs) -> None:
    await dm.m.notify_schedule_disabled(job_id="j1", name="每週快報", target_pane_id="gone-1", owner_pane_id="",
                                        count=3)
    text = last(dm)
    assert text == notice_text.text("zh-TW", "schedule_disabled", name="每週快報", count=3)
    await press(dm, card(dm, text)[0][1])
    await press(dm, card(dm, last(dm))[1][1])  # docs
    assert [c[0] for c in jobs] == ["upsert", "set_enabled"]
    assert jobs[1] == ("set_enabled", ("j1", True))
    assert last(dm) == notice_text.text("zh-TW", "picked_enabled", name="每週快報", pane="docs")


async def test_a_held_runaway_job_can_be_re_enabled(dm: Env, jobs) -> None:
    await dm.m.notify_schedule_runaway(job_id="j1", name="每週快報", target_pane_id="gone-1", owner_pane_id="",
                                       count=10)
    text = last(dm)
    assert text == notice_text.text("zh-TW", "schedule_runaway", name="每週快報", count=10, minutes=10, hold=30)
    assert labels(dm, text) == [notice_text.text("zh-TW", "reenable_button")]
    await press(dm, card(dm, text)[0][1])
    assert jobs == [("release_hold", "j1")]
    assert last(dm) == notice_text.text("zh-TW", "reenabled", name="每週快報")


async def test_the_scheduler_tells_the_chats_when_it_turns_a_job_off_or_holds_it(dm: Env, monkeypatch) -> None:
    from agent_team_backend import scheduler

    told: list[tuple[str, dict[str, Any]]] = []

    async def disabled(**kw):
        told.append(("disabled", kw))

    async def runaway(**kw):
        told.append(("runaway", kw))

    monkeypatch.setattr(dm.m, "notify_schedule_disabled", disabled)
    monkeypatch.setattr(dm.m, "notify_schedule_runaway", runaway)
    job = {"id": "j1", "name": "每週快報", "owner": {"kind": "user"}, "action": {"pane_id": "gone-1"},
           "state": {"consecutive_target_gone": 3}}
    await scheduler._chat_notice("notify_schedule_disabled", job, count=3)
    await scheduler._chat_notice("notify_schedule_runaway", job, count=10)
    assert told == [
        ("disabled", {"job_id": "j1", "name": "每週快報", "target_pane_id": "gone-1", "owner_pane_id": "", "count": 3}),
        ("runaway", {"job_id": "j1", "name": "每週快報", "target_pane_id": "gone-1", "owner_pane_id": "", "count": 10}),
    ]


# ── 32: a webhook paused for a flood ──────────────────────────────────────


@pytest.fixture
def hooks(monkeypatch, env: Env):
    """webhook_ws.set_trigger_enabled's answers, and what it was asked. The trigger's
    workspace (/ws) is the owner's pane's."""
    from agent_team_backend import webhook_ws

    monkeypatch.setattr(env.m._seams, "pane_workspace", lambda pane_id: "/ws" if pane_id == "pane-dm" else "")  # noqa: SLF001

    fake: dict[str, Any] = {"asked": [], "answer": None}

    async def set_trigger_enabled(trigger_id, enabled, *, weak_key_acknowledged=False):
        fake["asked"].append((trigger_id, enabled, weak_key_acknowledged))
        return fake["answer"]

    monkeypatch.setattr(webhook_ws, "set_trigger_enabled", set_trigger_enabled)
    return fake


async def test_a_webhook_paused_for_a_flood_can_be_reopened_from_the_chat(dm: Env, hooks) -> None:
    await dm.m.notify_webhook_paused(trigger_id="t1", name="CI", kind="github", count=100, weak_key=True,
                                     workspace="/ws")
    text = last(dm)
    assert "CI" in text and "GitHub" in text and "100" in text and "設定 → Webhook" not in text
    assert notice_text.text("zh-TW", "webhook_weak_key") in text
    assert labels(dm, text) == [notice_text.text("zh-TW", "reopen_button")]
    reopen = card(dm, text)[0][1]
    hooks["answer"] = ("BINDING_REFUSED", "no-gate", {"reason": "no-gate"})
    await press(dm, reopen)
    assert last(dm) == notice_text.text("zh-TW", "webhook_no_gate")
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "reopen_button")]
    reopen = card(dm, last(dm))[0][1]  # the refusal's own Reopen; the pressed one is spent
    hooks["answer"] = None
    await press(dm, reopen)
    assert hooks["asked"][-1] == ("t1", True, True)  # pressing Reopen is the weak-key acknowledgement
    assert last(dm) == notice_text.text("zh-TW", "webhook_reopened", name="CI")


async def test_a_form_webhook_card_names_its_kind_and_no_key_reminder(dm: Env, hooks) -> None:
    await dm.m.notify_webhook_paused(trigger_id="t2", name="報名", kind="form", count=60, weak_key=False,
                                     workspace="/ws")
    text = last(dm)
    assert notice_text.text("zh-TW", "webhook_kind_form") in text
    assert notice_text.text("zh-TW", "webhook_weak_key") not in text


# ── 33: a plugin acting unusually ─────────────────────────────────────────


@pytest.fixture
def plugin_host(monkeypatch):
    """plugin_stop.ask_host's answers, and what it was asked."""
    from agent_team_backend.plugins import plugin_stop

    fake: dict[str, Any] = {"asked": [], "answers": {}}

    async def ask_host(action, plugin_id=None, *, requester=None):
        fake["asked"].append((action, plugin_id))
        return fake["answers"].get(action, {"ok": True, "pluginId": plugin_id, "changed": True})

    monkeypatch.setattr(plugin_stop, "ask_host", ask_host)
    return fake


async def test_an_unusual_plugin_is_told_with_its_numbers_and_can_be_disabled_then_resumed(dm: Env, plugin_host) -> None:
    from agent_team_backend.channels import quick_menu

    await dm.m.notify_plugin_paused("acme.tool", "R1", 61, 60, "toolCalls")
    text = last(dm)
    assert text.startswith(quick_menu.text("zh-TW", "plugins_auto_paused", id="acme.tool",
                                           reason=quick_menu.text("zh-TW", "plugins_rule_R1")))
    assert notice_text.text("zh-TW", "plugin_measure_toolCalls", value="61", threshold="60") in text
    assert "暫停" not in text and "設定" not in text
    assert labels(dm, text) == [notice_text.text("zh-TW", "disable_plugin_button")]
    await press(dm, card(dm, text)[0][1])
    assert plugin_host["asked"] == [("stop", "acme.tool")]
    assert last(dm) == quick_menu.text("zh-TW", "plugins_stopped", id="acme.tool")
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "resume_button")]
    await press(dm, card(dm, last(dm))[0][1])
    assert plugin_host["asked"][-1] == ("resume", "acme.tool")
    assert last(dm) == notice_text.text("zh-TW", "plugin_resumed", id="acme.tool")


async def test_a_resource_card_shows_sizes_and_a_resume_the_host_refuses_is_said(dm: Env, plugin_host) -> None:
    await dm.m.notify_plugin_paused("acme.tool", "R4", 600 * 1024 * 1024, 512 * 1024 * 1024, "memory")
    assert notice_text.text("zh-TW", "plugin_measure_memory", value="600.0 MB", threshold="512.0 MB") in last(dm)
    await dm.m.notify_plugin_paused("acme.tool", "R2", 1, 0, "evil.io")
    assert notice_text.text("zh-TW", "plugin_measure_host", host="evil.io") in last(dm)
    from agent_team_backend.channels import notice_actions

    resume = notice_actions.resume_plugin_button("zh-TW", "acme.tool")[1]
    plugin_host["answers"]["resume"] = {"ok": False, "error_code": "NOT_INSTALLED"}
    await press(dm, resume)
    assert last(dm) == notice_text.text("zh-TW", "plugin_not_installed", id="acme.tool")
    resume = notice_actions.resume_plugin_button("zh-TW", "acme.tool")[1]  # that one is spent
    plugin_host["answers"]["resume"] = {"ok": False, "error_code": "ACTION_FAILED", "error": "boom"}
    await press(dm, resume)
    assert last(dm) == notice_text.text("zh-TW", "plugin_resume_failed", id="acme.tool")
    assert "boom" not in last(dm)


# ── names on the cards ────────────────────────────────────────────────────


def _bad(name: str) -> str:
    """``name`` with a right-to-left override, a bell, a zero-width space and a line
    break in it, built here so no such character sits in the source."""
    return name[:1] + chr(0x202E) + name[1:] + chr(7) + chr(0x200B) + chr(10) + "x"


def _unsafe(text: str) -> list[str]:
    import unicodedata

    return [hex(ord(ch)) for ch in text
            if (unicodedata.category(ch) in ("Cc", "Cf") and ch != "\n") or 0x202A <= ord(ch) <= 0x202E
            or 0x2066 <= ord(ch) <= 0x2069]


async def test_every_name_on_a_notice_or_its_buttons_is_made_safe(dm: Env, window, pipelines, jobs, hooks,
                                                                   plugin_host, monkeypatch) -> None:
    from types import SimpleNamespace

    from agent_team_backend import agent_messaging, app, pane_rescue, pipeline_notices
    from agent_team_backend.change_gate_text import clean

    pane, pipe, gate, prompt = _bad("api"), _bad("發版"), _bad("人工審核"), _bad("看一下報告")
    job, hook, plugin, host, win = _bad("每週快報"), _bad("CI"), _bad("acme.tool"), _bad("evil.io"), _bad("編輯器")
    monkeypatch.setattr(app, "stages_store", SimpleNamespace(list_pipelines=lambda: [{"id": "pl-1", "name": pipe}]),
                        raising=False)
    panes = [SimpleNamespace(pane_id="p-bad", name=pane, workspace_path="/ws")]
    monkeypatch.setattr(agent_messaging, "list_panes", lambda workspace_path=None: panes)
    start = len(dm.tg.sent)

    await dm.m.notify_mcp_disconnected(pane, "pane-dm", "/ws", "")
    row = pane_rescue._clean({"trigger": "auto", "pane_id": "pane-dm", "name": pane, "workspace_path": "/ws",
                              "problems": ["exited"], "ok": False})
    await dm.m._notify_pane_chats(pane_rescue.notice_text("zh-TW", row), "pane-dm", "/ws", "",
                                  pane_rescue.notice_buttons("zh-TW", row, "pane-dm"))
    await pipeline_notices.stalled("/ws", pipe, _bad("測試"))
    await pipeline_notices.gate("/ws", pipe, gate, prompt, "g1")
    await pipeline_notices.ended("/ws", "pl-1", "failed")
    await dm.m.notify_schedule_not_sent(name=job, target_pane_id="gone-1", workspace="/ws", job_id="j1")
    await press(dm, card(dm, last(dm))[0][1])  # the pane picker: a pane's name on each button
    await dm.m.notify_schedule_disabled(job_id="j1", name=job, target_pane_id="gone-1", owner_pane_id="", count=3)
    await dm.m.notify_schedule_runaway(job_id="j1", name=job, target_pane_id="gone-1", owner_pane_id="", count=10)
    await dm.m.notify_webhook_paused(trigger_id="t1", name=hook, kind="github", count=100, weak_key=False,
                                     workspace="/ws")
    await press(dm, card(dm, last(dm))[0][1])  # Reopen: its reply names the webhook
    await dm.m.notify_plugin_paused(plugin, "R1", 61, 60, "toolCalls")
    await press(dm, card(dm, last(dm))[0][1])  # Disable: its reply names the plugin
    await dm.m.notify_plugin_paused(plugin, "R2", 1, 0, host)
    await dm.m.notify_update_blocked([win])

    sent = dm.tg.texts()[start:]
    assert len(sent) >= 15
    for text in sent:
        assert _unsafe(text) == [], text
        for label, _data in card(dm, text):
            assert _unsafe(label) == [] and "\n" not in label, label
    joined = "\n".join(sent)
    for name in (pane, pipe, gate, job, hook, plugin, host, win):
        assert clean(name) in joined, clean(name)
    assert clean(prompt, None) in joined
    assert [label for label, _ in card(dm, next(t for t in sent if t.startswith(
        notice_text.text("zh-TW", "pick_title", name=job))))] == [clean(pane)]


async def test_an_unlisted_plugin_measure_is_worded_for_the_user(dm: Env) -> None:
    await dm.m.notify_plugin_paused("acme.tool", "R1", 7, 5, "someInternalCounter")
    assert "someInternalCounter" not in last(dm)
    assert notice_text.text("zh-TW", "plugin_measure_other", value="7", threshold="5") in last(dm)


async def test_a_picked_pane_and_a_plugin_id_are_made_safe_in_the_replies(dm: Env, jobs, plugin_host,
                                                                         monkeypatch) -> None:
    from types import SimpleNamespace

    from agent_team_backend import agent_messaging
    from agent_team_backend.channels import notice_actions

    pane, plugin = _bad("api"), _bad("acme.tool")
    panes = [SimpleNamespace(pane_id="p-bad", name=pane, workspace_path="/ws")]
    monkeypatch.setattr(agent_messaging, "list_panes", lambda workspace_path=None: panes)
    monkeypatch.setattr(agent_messaging, "current", lambda pane_id: panes[0] if pane_id == "p-bad" else None)
    start = len(dm.tg.sent)
    await dm.m.notify_schedule_not_sent(name="每週快報", target_pane_id="gone-1", workspace="/ws", job_id="j1")
    await press(dm, card(dm, last(dm))[0][1])
    await press(dm, card(dm, last(dm))[0][1])  # picked: the reply names the pane
    assert jobs[0][1]["action"]["pane_name"] == pane  # the action keeps the raw name
    for answer in ({"ok": True, "changed": True}, {"ok": False, "error_code": "NOT_INSTALLED"},
                   {"ok": False, "error_code": "ACTION_FAILED"}):
        plugin_host["answers"]["resume"] = plugin_host["answers"]["stop"] = answer
        await press(dm, notice_actions.resume_plugin_button("zh-TW", plugin)[1])
        await press(dm, notice_actions.disable_plugin_button("zh-TW", plugin)[1])
    assert {p for _a, p in plugin_host["asked"]} == {plugin}  # the actions keep the raw id
    for text in dm.tg.texts()[start:]:
        assert _unsafe(text) == [], text


# ── no dead ends: a refusal pressing again cannot change (12-17 review) ────


async def test_bring_back_on_a_user_only_finding_offers_reclaim_not_itself_again(dm: Env, window) -> None:
    window["answers"]["ui.pane.rescue"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": False, "needsUser": ["login-expired"]}]}}
    data = notice_buttons.REGISTRY.issue("rs", pane_id="pane-dm", workspace_path="/ws", pane="api")
    await press(dm, data)
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "reclaim_button")]
    assert notice_buttons.REGISTRY.lookup(data)[1] is None  # spent: no second dead-end press


async def test_bring_back_that_failed_on_its_own_still_offers_another_try(dm: Env, window) -> None:
    window["answers"]["ui.pane.rescue"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": False, "problems": ["exited"]}]}}
    data = notice_buttons.REGISTRY.issue("rs", pane_id="pane-dm", workspace_path="/ws", pane="api")
    await press(dm, data)
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "rescue_again_button"),
                                    notice_text.text("zh-TW", "reclaim_button")]


@pytest.mark.parametrize("reason", ["not-idle", "focused", "mid-turn", "has-draft", "no-resume-id"])
async def test_a_refused_reclaim_leaves_at_most_one_live_reclaim(dm: Env, window, reason) -> None:
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": [], "refused": [
        {"paneId": "pane-dm", "reason": reason}]}}
    data = notice_buttons.REGISTRY.issue("rk", pane_id="pane-dm", workspace_path="/ws", pane="api")
    await press(dm, data)
    assert notice_buttons.REGISTRY.lookup(data)[1] is None


async def test_a_pane_that_cannot_be_resumed_is_not_offered_reclaim_again(dm: Env, window) -> None:
    text = await _reclaim_refused(dm, window, "no-resume-id")
    assert text == notice_text.text("zh-TW", "reclaim_refused_unresumable", pane="api")
    assert labels(dm, text) == []


async def test_restart_on_a_menu_says_so_and_sends_the_menu_not_busy(dm: Env, window) -> None:
    _on_menu(dm)
    window["answers"]["ui.pane.rebuild"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": False, "reason": "pane-awaiting"}]}}
    data = notice_buttons.REGISTRY.issue("rb", pane_id="pane-dm", workspace_path="/ws", pane="api")
    await press(dm, data)
    said = notice_text.text("zh-TW", "rebuild_on_menu", pane="api")
    assert said in dm.tg.texts() and notice_text.text("zh-TW", "rebuild_busy", pane="api") not in dm.tg.texts()
    assert labels(dm, said) == [notice_text.text("zh-TW", "reclaim_force_button")]
    assert dm.tg.texts()[-1].startswith("⏸ 分格需要確認")
    assert notice_buttons.REGISTRY.lookup(data)[1] is not None  # works once the menu is answered


async def test_reconnect_on_a_menu_says_so_and_sends_the_menu_not_busy(dm: Env, window) -> None:
    _on_menu(dm)
    window["answers"]["ui.pane.reconnectMcp"] = {"ok": True, "result": {"sent": False, "reason": "busy"}}
    data = notice_buttons.REGISTRY.issue("rc", pane_id="pane-dm", workspace_path="/ws", pane="api")
    await press(dm, data)
    said = notice_text.text("zh-TW", "reconnect_on_menu", pane="api")
    assert said in dm.tg.texts()
    assert labels(dm, said) == [notice_text.text("zh-TW", "reclaim_force_button")]
    assert dm.tg.texts()[-1].startswith("⏸ 分格需要確認")


@pytest.mark.parametrize("reason", ["not-running", "unsupported-cli"])
async def test_reconnect_that_cannot_work_spends_its_button(dm: Env, window, reason) -> None:
    window["answers"]["ui.pane.reconnectMcp"] = {"ok": True, "result": {"sent": False, "reason": reason}}
    data = notice_buttons.REGISTRY.issue("rc", pane_id="pane-dm", workspace_path="/ws", pane="api")
    await press(dm, data)
    assert notice_buttons.REGISTRY.lookup(data)[1] is None
    assert notice_text.text("zh-TW", "reconnect_button") not in labels(dm, last(dm))


def test_every_menu_and_unresumable_text_is_in_every_language() -> None:
    for lang, strings in notice_text.STRINGS.items():
        for key in ("reconnect_on_menu", "rebuild_on_menu", "reclaim_refused_unresumable"):
            assert key in strings, (lang, key)


# ── a pane's health buttons survive a backend restart (12-17 review) ──────


async def test_a_pane_health_button_still_works_after_a_restart(dm: Env, window, tmp_path, monkeypatch) -> None:
    store = tmp_path / notice_buttons.STORE_NAME
    before = notice_buttons.Registry(store=lambda: store)
    monkeypatch.setattr(notice_buttons, "REGISTRY", before)
    data = notice_buttons.REGISTRY.issue("rk", pane_id="pane-dm", workspace_path="/ws", pane="api")
    other = notice_buttons.REGISTRY.issue("ud", version="9.9.9")
    if sys.platform != "win32":  # NTFS has no POSIX mode bits
        assert oct(store.stat().st_mode & 0o777) == "0o600"
    monkeypatch.setattr(notice_buttons, "REGISTRY", notice_buttons.Registry(store=lambda: store))  # restarted
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": ["pane-dm"], "refused": []}}
    await press(dm, data)
    assert last(dm) == notice_text.text("zh-TW", "reclaim_ok", pane="api")
    assert notice_buttons.REGISTRY.lookup(data)[1] is None  # spent, on disk too
    assert notice_buttons.REGISTRY.lookup(other)[1] is None  # only a pane's health buttons are kept


def test_a_kept_button_expires_with_the_rest(tmp_path) -> None:
    store = tmp_path / notice_buttons.STORE_NAME
    wall = [1_000_000.0]
    reg = notice_buttons.Registry(store=lambda: store, wall=lambda: wall[0])
    data = reg.issue("rs", pane_id="p", workspace_path="/ws", pane="api")
    wall[0] += notice_buttons.TTL_S + 1
    assert notice_buttons.Registry(store=lambda: store, wall=lambda: wall[0]).lookup(data)[1] is None


# ── a reclaimed pane: "Bring back now" (D3, 12-17 user's pick b) ──────────


class _Held:
    def __init__(self, pane_id: str, realized: bool) -> None:
        self.pane_id, self.realized, self.workspace_path = pane_id, realized, "/ws"
        self.qualified_name = "ws/api"


@pytest.fixture
def held(monkeypatch) -> dict[str, Any]:
    """The registry's entries by pane id (agent_messaging.current)."""
    from agent_team_backend import agent_messaging
    from agent_team_backend.channels import notice_actions

    entries: dict[str, Any] = {"pane-dm": _Held("pane-dm", False)}
    monkeypatch.setattr(agent_messaging, "current", lambda pane_id: entries.get(pane_id))
    monkeypatch.setattr(notice_actions, "OPEN_MENU_POLL_S", 0.01)
    monkeypatch.setattr(notice_actions, "OPEN_MENU_WATCH_S", 0.5)
    return entries


async def _bring_back_offer(dm: Env, window) -> str:
    window["answers"]["ui.pane.rescue"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": False, "reason": "pane-not-open"}]}}
    data = notice_buttons.REGISTRY.issue("rs", pane_id="pane-dm", workspace_path="/ws", pane="api")
    await press(dm, data)
    assert notice_buttons.REGISTRY.lookup(data)[1] is None  # spent: it cannot answer otherwise
    return card(dm, last(dm))[0][1]


async def test_bring_back_on_a_reclaimed_pane_says_so_and_offers_to_open_it(dm: Env, window, held) -> None:
    # 12-17: "還沒接回（-）" for a pane that was simply reclaimed.
    await _bring_back_offer(dm, window)
    assert last(dm) == notice_text.text("zh-TW", "rescue_reclaimed", pane="api")
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "rescue_open_button")]
    assert "（-）" not in last(dm)


async def test_bring_back_now_opens_it_like_a_messages_open_as_the_users_own(dm: Env, window, held) -> None:
    import asyncio

    ro = await _bring_back_offer(dm, window)
    window["answers"]["ui.pane.open"] = {"ok": True, "result": {"realized": True, "reason": "opened"}}
    await press(dm, ro)
    opened = window["asked"][-1]
    assert opened["action"] == "ui.pane.open"
    assert opened["args"] == {"paneId": "pane-dm", "requireResume": True, "throttle": True, "byUser": True}
    assert last(dm) == notice_text.text("zh-TW", "rescue_ok", pane="api")
    assert notice_buttons.REGISTRY.lookup(ro)[1] is None
    # It stops on the resume menu: the user's own open, so the menu comes to the chat.
    _on_menu(dm)
    await asyncio.sleep(0.05)
    assert dm.tg.texts()[-1].startswith("⏸ 分格需要確認")


async def test_bring_back_now_without_a_menu_sends_no_menu(dm: Env, window, held) -> None:
    import asyncio

    ro = await _bring_back_offer(dm, window)
    window["answers"]["ui.pane.open"] = {"ok": True, "result": {"realized": True, "reason": "opened"}}
    await press(dm, ro)
    await asyncio.sleep(0.6)
    assert not any(t.startswith("⏸ 分格需要確認") for t in dm.tg.texts())


@pytest.mark.parametrize("reason, key", [
    ("session-unavailable", "open_failed_unresumable"), ("resume-unavailable", "open_failed_unresumable"),
    ("session-open-elsewhere", "open_failed_elsewhere"), ("fresh-refused", "open_failed_fresh"),
    ("foreign-workspace", "open_failed_workspace"), ("no-deferred", "open_failed_gone")])
async def test_bring_back_now_that_cannot_work_says_why_with_no_button_again(dm: Env, window, held,
                                                                              reason, key) -> None:
    ro = await _bring_back_offer(dm, window)
    window["answers"]["ui.pane.open"] = {"ok": True, "result": {"realized": False, "reason": reason}}
    await press(dm, ro)
    assert last(dm) == notice_text.text("zh-TW", key, pane="api")
    assert card(dm, last(dm)) == []
    assert notice_buttons.REGISTRY.lookup(ro)[1] is None


async def test_bring_back_now_that_failed_for_a_passing_reason_can_be_pressed_again(dm: Env, window, held) -> None:
    ro = await _bring_back_offer(dm, window)
    window["answers"]["ui.pane.open"] = {"ok": True, "result": {"realized": False, "reason": "cancelled"}}
    await press(dm, ro)
    assert last(dm) == notice_text.text("zh-TW", "open_failed_error", pane="api")
    assert card(dm, last(dm)) == []  # no second copy of the button: the first still works
    assert notice_buttons.REGISTRY.lookup(ro)[1] is not None


async def test_bring_back_now_without_a_window_says_so(dm: Env, window, held) -> None:
    ro = await _bring_back_offer(dm, window)
    window["answers"].pop("ui.pane.open", None)
    await press(dm, ro)
    assert last(dm) == notice_text.text("zh-TW", "no_window")


async def test_bring_back_now_on_a_pane_already_back_or_gone(dm: Env, window, held) -> None:
    ro = await _bring_back_offer(dm, window)
    held["pane-dm"] = _Held("pane-dm", True)
    await press(dm, ro)
    assert last(dm) == notice_text.text("zh-TW", "rescue_ok", pane="api")
    assert not any(a["action"] == "ui.pane.open" for a in window["asked"])
    ro = notice_buttons.REGISTRY.issue("ro", pane_id="pane-gone", workspace_path="/ws", pane="old")
    await press(dm, ro)
    assert last(dm) == notice_text.text("zh-TW", "open_failed_gone", pane="old")


def test_every_bring_back_now_text_is_in_every_language() -> None:
    keys = ["rescue_reclaimed", "rescue_open_button", "open_failed_gone", "open_failed_unresumable",
            "open_failed_elsewhere", "open_failed_fresh", "open_failed_workspace", "open_failed_error"]
    for lang in notice_text.STRINGS:
        for key in keys:
            assert key in notice_text.STRINGS[lang], (lang, key)
    assert "ro" in notice_buttons.PERSISTED
