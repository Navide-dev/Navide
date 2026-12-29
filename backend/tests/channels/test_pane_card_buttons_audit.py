"""Audit of every button on a pane-related chat notice: each card is produced the way
production produces it, its button is taken from the sent card (so the label and its
callback are tested together), pressed, and what it did is checked against what it says.
Fake adapter, fake seams and a fake window only; no real pane, bot or app."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from agent_team_backend import change_gate, resource_monitor
from agent_team_backend.channels import account_menu as am
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import notice_buttons, notice_text, quick_menu, wake
from agent_team_backend.channels.manager import MSG_WORKING

from .test_account_menu_flow import _buttons as menu_buttons
from .test_account_menu_flow import _data as menu_data
from .test_account_menu_flow import _setup as accounts_setup
from .test_manager import Env, _said, _until, env, fast_timers  # noqa: F401 — pytest fixtures
from .test_notice_buttons import ME, card, dm, labels, last, press, window  # noqa: F401 — fixtures

ZH = "zh-TW"


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch):
    monkeypatch.setattr(notice_buttons, "REGISTRY", notice_buttons.Registry())


def nt(key: str, **kw: Any) -> str:
    return notice_text.text(ZH, key, **kw)


def qm(key: str, **kw: Any) -> str:
    return quick_menu.text(ZH, key, **kw)


def button(env: Env, text: str, label: str) -> str:
    """The callback of the button labelled ``label`` on the card ``text``."""
    return next(data for lbl, data in card(env, text) if lbl == label)


# ── pane rescue cards (pane_rescue.record → notice_buttons) ───────────────


@pytest.fixture
def rescue_log(tmp_path, monkeypatch):
    from agent_team_backend import pane_rescue

    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(pane_rescue, "_last_notice", {})
    return pane_rescue


async def _rescue_card(dm: Env, rescue_log, **row: Any) -> str:
    entry = {"trigger": "auto", "pane_id": "pane-dm", "name": "api", "workspace_path": "/ws", **row}
    await rescue_log.record(entry)
    return last(dm)


async def test_failed_rescue_card_rescue_again_asks_the_window_and_says_back(dm: Env, window, rescue_log) -> None:
    text = await _rescue_card(dm, rescue_log, problems=["exited"], ok=False)
    assert labels(dm, text) == [nt("rescue_again_button"), nt("reclaim_button")]
    window["answers"]["ui.pane.rescue"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": True, "rescued": True, "newPaneId": "pane-new"}]}}
    await press(dm, button(dm, text, nt("rescue_again_button")))
    assert window["asked"][-1] == {"workspace_path": "/ws", "action": "ui.pane.rescue",
                                   "args": {"paneIds": ["pane-dm"], "trigger": "manual", "by": "chat:telegram"},
                                   "route_pane_id": "pane-dm", "caller": "host"}
    assert last(dm) == nt("rescue_ok", pane="api")


async def test_rescue_not_yet_offers_buttons_for_the_new_pane_id(dm: Env, window, rescue_log) -> None:
    text = await _rescue_card(dm, rescue_log, problems=["exited"], ok=False)
    window["answers"]["ui.pane.rescue"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": False, "newPaneId": "pane-new", "problems": ["exited"]}]}}
    await press(dm, button(dm, text, nt("rescue_again_button")))
    reply = last(dm)
    assert reply.startswith("⚠️ 分格「api」還沒接回")
    assert labels(dm, reply) == [nt("rescue_again_button"), nt("reclaim_button")]  # not a dead end
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": ["pane-new"], "refused": []}}
    await press(dm, button(dm, reply, nt("reclaim_button")))
    assert window["asked"][-1]["args"] == {"paneId": "pane-new"}
    assert last(dm) == nt("reclaim_ok", pane="api")


async def test_finished_pane_card_bring_back_and_reclaim(dm: Env, window, rescue_log) -> None:
    text = await _rescue_card(dm, rescue_log, ok=True, suggest_close=True)
    assert text == qm("pane_rescue_suggest_close", pane="api")
    assert labels(dm, text) == [nt("rescue_button"), nt("reclaim_button")]
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": ["pane-dm"], "refused": []}}
    await press(dm, button(dm, text, nt("reclaim_button")))
    assert window["asked"][-1] == {"workspace_path": "/ws", "action": "ui.pane.reclaim",
                                   "args": {"paneId": "pane-dm"}, "route_pane_id": "pane-dm", "caller": "host"}
    assert last(dm) == nt("reclaim_ok", pane="api")
    window["answers"]["ui.pane.rescue"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": True, "rescued": True}]}}
    await press(dm, button(dm, text, nt("rescue_button")))
    assert window["asked"][-1]["action"] == "ui.pane.rescue"
    assert last(dm) == nt("rescue_ok", pane="api")


async def test_needs_user_card_reclaim_on_a_menu_offers_reclaim_anyway_which_forces(dm: Env, window,
                                                                                    rescue_log) -> None:
    text = await _rescue_card(dm, rescue_log, problems=["login-expired"], needs_user=["login-expired"], ok=False)
    assert labels(dm, text) == [nt("rescue_again_button"), nt("reclaim_button")]
    dm.fake.states["pane-dm"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": [], "refused": [
        {"paneId": "pane-dm", "reason": "not-idle"}]}}
    await press(dm, button(dm, text, nt("reclaim_button")))
    refused = next(t for t in reversed(dm.tg.texts()) if t == nt("reclaim_refused_menu", pane="api"))
    assert labels(dm, refused) == [nt("reclaim_force_button")]
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": ["pane-dm"], "refused": []}}
    await press(dm, button(dm, refused, nt("reclaim_force_button")))
    assert window["asked"][-1]["args"] == {"paneId": "pane-dm", "force": "chat"}
    assert last(dm) == nt("reclaim_ok", pane="api")


async def test_reclaim_of_an_already_reclaimed_pane_and_without_a_window(dm: Env, window, rescue_log) -> None:
    text = await _rescue_card(dm, rescue_log, problems=["exited"], ok=False)
    reclaim = button(dm, text, nt("reclaim_button"))
    await press(dm, reclaim)  # no window answers
    assert last(dm) == nt("no_window")
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": [], "refused": [
        {"paneId": "pane-dm", "reason": "not-realized"}]}}
    await press(dm, reclaim)  # "press again in a moment": the same button still works
    assert last(dm) == nt("reclaim_already", pane="api")


# ── MCP connection cards ──────────────────────────────────────────────────


async def test_disconnected_card_reconnect_then_unsupported_offers_rebuild_which_restarts(dm: Env, window) -> None:
    await dm.m.notify_mcp_disconnected("api", "pane-dm", "/ws", "")
    text = last(dm)
    assert labels(dm, text) == [nt("reconnect_button")]
    window["answers"]["ui.pane.reconnectMcp"] = {"ok": True, "result": {"sent": False, "reason": "unsupported-cli"}}
    await press(dm, button(dm, text, nt("reconnect_button")))
    assert window["asked"][-1]["action"] == "ui.pane.reconnectMcp"
    assert window["asked"][-1]["args"] == {"paneId": "pane-dm"}
    reply = last(dm)
    assert reply == nt("reconnect_unsupported", pane="api")
    assert labels(dm, reply) == [nt("rebuild_button")]
    rebuild = button(dm, reply, nt("rebuild_button"))
    window["answers"]["ui.pane.rebuild"] = {"ok": True, "result": {"results": [
        {"paneId": "pane-dm", "ok": False, "reason": "pane-busy"}]}}
    await press(dm, rebuild)
    assert last(dm) == nt("rebuild_busy", pane="api")
    assert labels(dm, last(dm)) == [nt("rebuild_button")]
    window["answers"]["ui.pane.rebuild"] = {"ok": True, "result": {"results": [{"paneId": "pane-dm", "ok": True}]}}
    await press(dm, button(dm, last(dm), nt("rebuild_button")))
    assert window["asked"][-1] == {"workspace_path": "/ws", "action": "ui.pane.rebuild",
                                   "args": {"paneId": "pane-dm", "byUser": True},
                                   "route_pane_id": "pane-dm", "caller": "host"}
    assert last(dm) == nt("rebuild_ok", pane="api")


async def test_never_connected_card_reconnect_on_a_stopped_pane_offers_reclaim(dm: Env, window) -> None:
    await dm.m.notify_mcp_never_connected("api", "pane-dm", "/ws", "")
    text = last(dm)
    assert labels(dm, text) == [nt("reconnect_button")]
    window["answers"]["ui.pane.reconnectMcp"] = {"ok": True, "result": {"sent": False, "reason": "not-running"}}
    await press(dm, button(dm, text, nt("reconnect_button")))
    reply = last(dm)
    assert reply == nt("reconnect_not_running", pane="api")
    window["answers"]["ui.pane.reclaim"] = {"ok": True, "result": {"reclaimed": ["pane-dm"], "refused": []}}
    await press(dm, button(dm, reply, nt("reclaim_button")))
    assert window["asked"][-1]["action"] == "ui.pane.reclaim"
    assert last(dm) == nt("reclaim_ok", pane="api")


async def test_tool_service_card_restart_failure_is_said_in_plain_words(dm: Env, monkeypatch) -> None:
    from agent_team_backend.mcp_server import health

    calls: list[str] = []
    answers = [{"ok": False, "reason": "not-ready"}, {"ok": True}]

    async def soft_restart(trigger: str) -> dict[str, Any]:
        calls.append(trigger)
        return answers.pop(0)

    monkeypatch.setattr(health, "soft_restart", soft_restart)
    await dm.m.notify_mcp_endpoint_down()
    text = last(dm)
    data = button(dm, text, nt("restart_tools_button"))
    await press(dm, data)
    assert calls == ["chat"]
    assert last(dm) == nt("restart_tools_failed") + "\n" + nt("restart_tools_why_not_ready")
    await press(dm, data)  # a failure keeps the card's button pressable
    assert calls == ["chat", "chat"] and last(dm) == nt("restart_tools_ok")


# ── wake cards (manager._offline / _wake) ──────────────────────────────────


class Wakes:
    """The wake seams, accepting every keyword the manager passes."""

    def __init__(self, env: Env) -> None:
        self.env = env
        self.calls: list[dict[str, Any]] = []
        self.fresh_calls: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []
        self.paid = False

    async def wake(self, pane_id: str, workspace_path: str, session_id: str, **kw: Any) -> dict[str, Any]:
        self.calls.append({"pane": pane_id, "ws": workspace_path, "session": session_id, **kw})
        result = self.results.pop(0) if self.results else {"ok": True, "pane_id": "pane-1b", "paid": self.paid}
        if result.get("ok"):
            self.env.fake.gone.discard(result["pane_id"])
        return result

    async def wake_fresh(self, pane_id: str, workspace_path: str, agent: str, name: str,
                         **kw: Any) -> dict[str, Any]:
        self.fresh_calls.append({"pane": pane_id, "ws": workspace_path, "agent": agent, **kw})
        self.env.fake.gone.discard("fresh-1")
        return {"ok": True, "pane_id": "fresh-1"}


def _offline_pane(env: Env) -> Wakes:
    w = Wakes(env)
    env.m._seams = dataclasses.replace(env.m._seams, wake=w.wake, wake_fresh=w.wake_fresh,
                                       windows_open=lambda: True, wake_paid=lambda ws, sid: w.paid,
                                       wake_target=lambda _p: {"workspace_path": "/ws", "session_id": "sess-1"})
    env.store.set_wake_target("pane-1", "/ws", "sess-1", "claude")
    env.fake.gone.add("pane-1")
    return w


def _wk(key: str, **kw: Any) -> str:
    return wake.text(ZH, key, **kw)


def _offer(env: Env) -> str:
    return _wk("offline_wake", minutes=int(wake.STASH_TTL_S // 60))


async def test_wake_button_wakes_the_conversation_and_sends_what_was_kept(env: Env) -> None:
    w = _offline_pane(env)
    await env.inbound("hello")
    offer = _offer(env)
    assert [lbl for lbl, _ in env.tg.buttons[offer]] == [_wk("button"), _wk("unlink_button")]
    await env.inbound("", callback=button(env, offer, _wk("button")))
    assert w.calls == [{"pane": "pane-1", "ws": "/ws", "session": "sess-1"}]
    assert _wk("woke_sent", count=1) in env.tg.texts()
    assert env.fake.delivered[-1][:2] == ("pane-1b", "hello")


async def test_paid_wake_button_wakes_and_says_the_key_was_used(env: Env) -> None:
    w = _offline_pane(env)
    w.paid = True
    await env.inbound("hello")
    offer = _offer(env)
    assert env.tg.buttons[offer][0][0] == _wk("button_paid")
    await env.inbound("", callback=button(env, offer, _wk("button_paid")))
    assert len(w.calls) == 1 and _wk("woke_paid") in env.tg.texts()


async def test_unresumable_wake_offers_new_conversation_which_opens_one(env: Env) -> None:
    w = _offline_pane(env)
    w.results = [{"ok": False, "code": "session-unavailable", "started": False}]
    await env.inbound("", callback=mgr_mod.WAKE_CALLBACK)
    reply = env.tg.texts()[-1]
    assert [lbl for lbl, _ in env.tg.buttons[reply]] == [_wk("fresh_button"), _wk("unlink_button")]
    await env.inbound("", callback=button(env, reply, _wk("fresh_button")))
    assert w.fresh_calls == [{"pane": "pane-1", "ws": "/ws", "agent": "claude"}]
    assert _wk("woke_fresh") in env.tg.texts()


async def test_restore_scope_card_wakes_with_the_scope_or_cancels(env: Env) -> None:
    w = _offline_pane(env)
    w.results = [{"ok": False, "code": "ask-refused", "started": False}]
    await env.inbound("", callback=mgr_mod.WAKE_CALLBACK)
    scope = next(t for t in reversed(env.tg.texts()) if t == _wk("ask_scope"))
    page = button(env, scope, _wk("scope_page"))
    await env.inbound("", callback=page, direct=True, chat=ME, thread="")
    assert w.calls[-1] == {"pane": "pane-1", "ws": "/ws", "session": "sess-1", "restore": "page"}
    assert _wk("woke") in env.tg.texts()


async def test_restore_scope_card_cancel_wakes_nothing(env: Env) -> None:
    w = _offline_pane(env)
    w.results = [{"ok": False, "code": "ask-refused", "started": False}]
    await env.inbound("", callback=mgr_mod.WAKE_CALLBACK)
    cancel = button(env, _wk("ask_scope"), _wk("scope_cancel"))
    await env.inbound("", callback=cancel, direct=True, chat=ME, thread="")
    assert len(w.calls) == 1 and env.tg.texts()[-1] == _wk("scope_cancelled")


async def test_unlink_button_asks_then_keep_keeps_and_yes_unbinds(env: Env) -> None:
    _offline_pane(env)
    await env.inbound("hello")
    await env.inbound("", callback=button(env, _offer(env), _wk("unlink_button")))
    ask = env.tg.texts()[-1]
    assert ask == _wk("unlink_ask", name="api")
    await env.inbound("", callback=button(env, ask, _wk("unlink_keep")))
    assert env.tg.texts()[-1] == _wk("unlink_kept")
    assert any(b.pane_id == "pane-1" for b in env.store.bindings())
    await env.inbound("", callback=button(env, ask, _wk("unlink_yes")))
    assert not any(b.pane_id == "pane-1" for b in env.store.bindings())


@pytest.fixture
def gate(env: Env):
    change_gate._reset_for_test()
    change_gate.post_request_to_chat = env.m.post_change_request
    yield
    change_gate._reset_for_test()


async def test_unclear_key_confirm_card_approve_wakes_on_the_key(env: Env, gate: None) -> None:
    w = _offline_pane(env)
    w.results = [{"ok": False, "code": "key-account-unclear", "started": False}]
    await env.inbound("", callback=mgr_mod.WAKE_CALLBACK)
    await change_gate.cards_sent()
    cg = next(t for t in reversed(env.tg.texts()) if t in env.tg.buttons
              and env.tg.buttons[t][0][1].startswith(mgr_mod.CHANGE_CALLBACK_PREFIX))
    await env.inbound("", callback=env.tg.buttons[cg][0][1], direct=True, chat=ME, thread="")
    assert w.calls[-1]["key_confirmed"] is True and _wk("woke") in env.tg.texts()


# ── quota cards ───────────────────────────────────────────────────────────


async def test_usage_limit_card_switch_account_opens_the_menu_and_switches(env: Env) -> None:
    acc = accounts_setup(env)
    await env.inbound("long job", direct=True)
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    env.fake.limit = {"until": 1_800_000_000_000, "buffer": ""}
    await _until(lambda: _said(env, "額度已用完"))
    notice = next(t for t in env.tg.texts() if "額度已用完" in t)
    assert env.tg.buttons[notice] == [(am.text(ZH, "open"), am.OPEN_CALLBACK)]
    await env.inbound("", callback=env.tg.buttons[notice][0][1], direct=True)
    await _until(lambda: bool(env.tg.menus))
    await env.inbound("", callback=menu_data(menu_buttons(env), "Work"), direct=True)
    assert acc.calls == [("pane-1", "p-work", "__default__", "telegram:alice")]


async def test_failover_switch_card_switch_back_and_cancel(dm: Env) -> None:
    calls: list[tuple[str, str, str, str]] = []

    async def switch(pane_id, profile_id, from_id, who, on_settled=None):
        calls.append((pane_id, profile_id, from_id, who))
        return {"status": "switched", "from": "B", "to": "Work"}

    dm.m._seams.switch_account = switch
    args = {"agent_key": "claude", "pane_ids": ["pane-dm"], "from_id": "p-a", "from_label": "Work",
            "to_id": "p-b", "to_label": "Other"}
    await dm.m.notify_failover_switch(**args)
    body = am.text(ZH, "failover_done", **{"from": "Work", "to": "Other"})
    assert labels(dm, body) == [am.text(ZH, "switch_back", to="Work"), am.text(ZH, "cancel")]
    await press(dm, button(dm, body, am.text(ZH, "cancel")))
    assert calls == []
    await dm.m.notify_failover_switch(**args)
    await press(dm, button(dm, body, am.text(ZH, "switch_back", to="Work")))
    assert calls == [("pane-dm", "p-a", "p-b", "telegram:alice")]


@pytest.mark.parametrize("final", [False, True])
async def test_failover_stuck_card_switch_account_opens_the_menu_for_its_pane(dm: Env, final: bool) -> None:
    acc = accounts_setup(dm)
    assert await dm.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-dm"], reason="x",
                                            minutes=15, expires_in="1h", final=final) == 1
    body = last(dm)
    assert labels(dm, body) == [am.text(ZH, "open")]
    await press(dm, button(dm, body, am.text(ZH, "open")))
    await _until(lambda: bool(dm.tg.menus))
    await press(dm, menu_data(menu_buttons(dm), "Work"))
    assert acc.calls == [("pane-dm", "p-work", "__default__", "telegram:alice")]


# ── sign-in cards ─────────────────────────────────────────────────────────


async def test_login_expired_card_sign_in_again_asks_the_window(dm: Env, monkeypatch) -> None:
    from agent_team_backend import identity_notice

    asked: list[tuple[str, str]] = []
    opened = [True]

    async def request_sign_in(agent: str, profile_id: str) -> bool:
        asked.append((agent, profile_id))
        return opened[0]

    monkeypatch.setattr(identity_notice, "request_sign_in", request_sign_in)
    known = [True]
    monkeypatch.setattr(identity_notice, "account_known", lambda agent, profile_id: known[0])
    for status in ("needs-login", "expiring"):
        await dm.m.notify_identity("cli", status, label="Work", days=3, relogin=("claude", "p-work"))
        text = last(dm)
        assert labels(dm, text) == [qm("identity_relogin_button")], status
        await press(dm, button(dm, text, qm("identity_relogin_button")))
        assert asked[-1] == ("claude", "p-work")
        assert last(dm) == qm("identity_relogin_started")
    opened[0] = False
    await press(dm, button(dm, text, qm("identity_relogin_button")))
    assert last(dm) == qm("identity_relogin_no_window")
    known[0] = False  # the account was removed since the notice: no window would help
    await press(dm, button(dm, text, qm("identity_relogin_button")))
    assert last(dm) == qm("identity_relogin_no_account")


async def test_account_needs_login_card_has_no_button(dm: Env) -> None:
    await dm.m.notify_account_needs_login("Work")
    assert labels(dm, last(dm)) == []


# ── memory cards ──────────────────────────────────────────────────────────


@pytest.fixture
def reclaimer(monkeypatch):
    fake: dict[str, Any] = {"count": {"ok": True, "count": 2, "skipped": []}, "idle": [],
                            "result": {"ok": True, "reclaimed": 2, "names": ["api", "docs"], "skipped": []}}

    async def count(_source: str = "") -> dict[str, Any]:
        return fake["count"]

    async def idle(source: str) -> dict[str, Any]:
        fake["idle"].append(source)
        return fake["result"]

    monkeypatch.setattr(resource_monitor, "_reclaim_now_count", count)
    monkeypatch.setattr(resource_monitor, "_reclaim_idle", idle)
    return fake


async def _critical(dm: Env) -> str:
    await dm.m.notify_resource_critical({"available_bytes": 1 << 28, "total_bytes": 16 << 30,
                                         "swap_used_bytes": 8 << 30, "load1": 30.0},
                                        [{"name": "api", "bytes": 4 << 30}])
    return last(dm)


async def test_memory_card_reclaim_asks_first_then_ok_reclaims_the_idle_panes(dm: Env, reclaimer) -> None:
    text = await _critical(dm)
    assert labels(dm, text) == [qm("resource_reclaim_button")]
    await press(dm, button(dm, text, qm("resource_reclaim_button")))
    assert reclaimer["idle"] == []  # asked first, nothing reclaimed
    _mid, question, rows = dm.tg.menu_edits[-1]
    assert question.endswith(qm("resource_reclaim_confirm", count=2))
    yes, no = rows[0]
    assert yes[0] == qm("resource_reclaim_yes") and no[0] == qm("resource_reclaim_no")
    await press(dm, yes[1])
    assert reclaimer["idle"] == ["chat:telegram"]
    # The card itself says it was done, with no button left to press again (12-17 review 10).
    _mid, done, rows = dm.tg.menu_edits[-1]
    assert qm("resource_reclaimed", count=2, names="api, docs") in done
    assert rows == []


async def test_memory_card_cancel_reclaims_nothing_and_none_idle_is_said(dm: Env, reclaimer) -> None:
    text = await _critical(dm)
    data = button(dm, text, qm("resource_reclaim_button"))
    await press(dm, data)
    await press(dm, dm.tg.menu_edits[-1][2][0][1][1])  # Cancel
    assert reclaimer["idle"] == []
    assert dm.tg.menu_edits[-1][2] == [[(qm("resource_reclaim_button"), data)]]  # the button is back
    reclaimer["count"] = {"ok": True, "count": 0, "skipped": []}
    await press(dm, data)
    assert last(dm) == qm("resource_reclaim_none")


async def test_app_unresponsive_card_lists_reclaimable_panes_without_a_button(dm: Env, monkeypatch) -> None:
    monkeypatch.setattr(resource_monitor, "reclaimable_panes", lambda: [{"name": "api", "bytes": 1 << 30}])
    await dm.m.notify_app_unresponsive(5)
    text = last(dm)
    assert qm("app_unresponsive_reclaimable", panes="• api 1.0 GB").split("\n")[0] in text
    assert labels(dm, text) == []


# ── a turn stopped by an account switch ───────────────────────────────────


async def test_switch_interrupted_card_continue_types_the_word_into_the_pane(dm: Env) -> None:
    await dm.m.notify_switch_interrupted(pane_ids=["pane-dm"], pane="api", to_label="Work")
    body = am.text(ZH, "switch_interrupted", pane="api", to="Work")
    assert labels(dm, body) == [am.text(ZH, "continue_button")]
    await press(dm, button(dm, body, am.text(ZH, "continue_button")))
    assert dm.fake.delivered and dm.fake.delivered[-1][:2] == ("pane-dm", am.text(ZH, "continue_text"))
