"""What the user manages in Navide's window and app, as agent tools through
the change gate (0.2.57, mcp_server/window_admin_tools.py): app updates,
tab order, a pane's minimize / collapse / mute, the recent workspaces list
and detaching a tab group. With a receipt each runs at once; without one
nothing changes until the user approves, and a rejection leaves everything
as it was. Main (the updater) and the window (ui actions) are faked."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import pytest

from agent_team_backend import app, change_gate, change_gate_text
from agent_team_backend.channels import app_update
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.mcp_server import window_admin_tools as tools

from .test_gated_admin_tools import _pending, _receipt, gate  # noqa: F401 - gate is a fixture


class FakeMain:
    """Answers app.update.request and app.update_install.request as main does."""

    def __init__(self) -> None:
        self.state: dict[str, Any] = {"status": "available", "currentVersion": "0.2.58",
                                      "availableVersion": "0.2.59"}
        self.settings: dict[str, Any] = {"autoCheck": True, "autoDownload": False, "autoInstallOnQuit": False,
                                         "channel": "stable", "notifyOnCheckFailure": True,
                                         "checkFailureThreshold": 3, "retryDownload": True,
                                         "downloadRetryCount": 2, "installTimeoutSeconds": 30}
        self.events: list[str] = []

    def _answer(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = payload.get("action")
        self.events.append(str(action or "install"))
        if action is None:
            return {"ok": self.state["status"] == "downloaded", "state": dict(self.state)}
        if action == "state":
            return {"ok": True, "state": dict(self.state)}
        if action == "check":
            return {"ok": True, "state": dict(self.state)}
        if action == "download":
            self.state["status"] = "downloading"
            return {"ok": True, "started": True, "state": dict(self.state)}
        if action == "settings":
            return {"ok": True, "settings": dict(self.settings)}
        before = dict(self.settings)
        self.settings.update(payload["patch"])
        return {"ok": True, "before": before, "settings": dict(self.settings)}

    async def unicast_host(self, event: dict[str, Any]) -> bool:
        assert event["type"] in (app_update.UPDATER_REQUEST_TYPE, app_update.REQUEST_TYPE)
        payload = event["payload"]
        asyncio.get_running_loop().call_soon(app_update._pending.resolve, payload["request_id"],
                                              self._answer(payload))
        return True


class FakeWindow:
    """The window's ui actions, as App.vue answers them."""

    def __init__(self) -> None:
        self.tabs = [{"id": "g-1", "name": "Build"}, {"id": "g-2", "name": "Review"}]
        self.fixed = [{"id": "manual", "name": "Panes", "reorderable": False, "detachable": False}]
        self.panes: dict[str, dict[str, bool]] = {}
        self.detached: list[str] = []
        self.calls: list[str] = []

    async def request(self, workspace: str, op: str, *, action: str = "", args: Any = None, **_k: Any) -> dict:
        assert op == "invoke"
        self.calls.append(action)
        args = args or {}
        if action == "ui.tab.list":
            return {"ok": True, "result": {"tabs": [dict(t) for t in self.fixed + self.tabs]}}
        if action == "ui.tab.reorder":
            before = [t["id"] for t in self.tabs]
            self.tabs = sorted(self.tabs, key=lambda t: args["order"].index(t["id"]))
            return {"ok": True, "result": {"before": before, "after": list(args["order"])}}
        if action == "ui.tab.detach":
            self.detached.append(args["groupId"])
            return {"ok": True, "result": {"groupId": args["groupId"]}}
        field = {"ui.pane.minimize": "minimized", "ui.pane.collapse": "collapsed", "ui.pane.mute": "muted"}[action]
        pane = self.panes.setdefault(args["paneId"], {})
        before = pane.get(field, False)
        pane[field] = args[field]
        return {"ok": True, "result": {"before": before, "after": args[field]}}


class FakeRecent:
    def __init__(self, paths: list[str]) -> None:
        self.entries = [{"path": p, "name": os.path.basename(p), "pinned": False} for p in paths]
        self.ops: list[str] = []

    def list(self) -> list[dict[str, Any]]:
        return [dict(e) for e in self.entries]

    def pin(self, path: str) -> None:
        next(e for e in self.entries if e["path"] == path)["pinned"] = True

    def unpin(self, path: str) -> None:
        self.ops.append("unpin")
        next(e for e in self.entries if e["path"] == path)["pinned"] = False

    def remove(self, path: str) -> None:
        self.entries = [e for e in self.entries if e["path"] != path]


@dataclass
class Env:
    main: FakeMain
    window: FakeWindow
    recent: FakeRecent
    other: str


@pytest.fixture
def env(gate, monkeypatch: pytest.MonkeyPatch, tmp_path) -> Env:
    main, window = FakeMain(), FakeWindow()
    other = str(tmp_path / "other")
    recent = FakeRecent([str(gate["ws"]), other])
    monkeypatch.setattr(app, "unicast_host", main.unicast_host)
    monkeypatch.setattr(mcp, "_ui_request", window.request)
    monkeypatch.setattr(app, "recent_workspaces_store", recent, raising=False)
    return Env(main, window, recent, other)


@dataclass
class Case:
    kind: str
    call: Callable[[str], Awaitable[dict[str, Any]]]
    changed: Callable[[], bool]


def _cases(e: Env) -> dict[str, Case]:
    pane = lambda field: lambda: e.window.panes.get("p-2", {}).get(field)  # noqa: E731
    return {
        "download": Case("app_update.download",
                         lambda ui: tools.settings_app_update_download(ctx=None, user_instruction=ui),
                         lambda: "download" in e.main.events),
        "settings": Case("app_update.settings",
                         lambda ui: tools.settings_app_update_set(settings={"autoCheck": False}, ctx=None,
                                                                  user_instruction=ui),
                         lambda: e.main.settings["autoCheck"] is False),
        "reorder": Case("tab.reorder",
                        lambda ui: tools.workspace_reorder_tabs(order=["g-2", "g-1"], ctx=None, user_instruction=ui),
                        lambda: [t["id"] for t in e.window.tabs] == ["g-2", "g-1"]),
        "detach": Case("window.detach_group",
                       lambda ui: tools.window_detach_group(group="Review", ctx=None, user_instruction=ui),
                       lambda: e.window.detached == ["g-2"]),
        "minimize": Case("pane.minimize",
                         lambda ui: tools.cli_minimize_pane(target="helper", minimized=True, ctx=None,
                                                            user_instruction=ui), pane("minimized")),
        "restore": Case("pane.restore",
                        lambda ui: tools.cli_minimize_pane(target="helper", minimized=False, ctx=None,
                                                           user_instruction=ui),
                        lambda: "minimized" in e.window.panes.get("p-2", {})),
        "collapse": Case("pane.collapse",
                         lambda ui: tools.cli_collapse_pane(target="helper", collapsed=True, ctx=None,
                                                            user_instruction=ui), pane("collapsed")),
        "expand": Case("pane.expand",
                       lambda ui: tools.cli_collapse_pane(target="helper", collapsed=False, ctx=None,
                                                          user_instruction=ui),
                       lambda: "collapsed" in e.window.panes.get("p-2", {})),
        "mute": Case("pane.mute",
                     lambda ui: tools.cli_mute_pane(target="helper", muted=True, ctx=None, user_instruction=ui),
                     pane("muted")),
        "unmute": Case("pane.unmute",
                       lambda ui: tools.cli_mute_pane(target="helper", muted=False, ctx=None, user_instruction=ui),
                       lambda: "muted" in e.window.panes.get("p-2", {})),
        "pin": Case("workspace.pin",
                    lambda ui: tools.workspace_recent_pin(path=e.other, pinned=True, ctx=None, user_instruction=ui),
                    lambda: e.recent.entries[1]["pinned"] is True),
        "unpin": Case("workspace.unpin",
                      lambda ui: tools.workspace_recent_pin(path=e.other, pinned=False, ctx=None,
                                                            user_instruction=ui),
                      lambda: e.recent.ops == ["unpin"]),
        "remove": Case("workspace.remove",
                       lambda ui: tools.workspace_recent_remove(path=e.other, ctx=None, user_instruction=ui),
                       lambda: [x["path"] for x in e.recent.entries] == [e.recent.entries[0]["path"]]),
    }


CASE_NAMES = ["download", "settings", "reorder", "detach", "minimize", "restore", "collapse", "expand", "mute",
              "unmute", "pin", "unpin", "remove"]
KINDS = ["app_update.download", "app_update.install", "app_update.settings", "app_update.channel_beta",
         "tab.reorder", "window.detach_group", "pane.minimize", "pane.restore", "pane.collapse", "pane.expand",
         "pane.mute", "pane.unmute", "workspace.pin", "workspace.unpin", "workspace.remove"]


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_with_a_receipt_it_runs_at_once(env, name: str) -> None:
    case = _cases(env)[name]
    assert not case.changed()
    out = await case.call(_receipt())
    assert out["ok"] is True and out["status"] == "executed", out
    rows = change_gate.audit().recent()
    assert [r["kind"] for r in rows] == [case.kind] and rows[0]["status"] == "executed"
    assert case.changed()


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_without_a_receipt_the_user_approves_first(env, gate, name: str) -> None:
    case = _cases(env)[name]
    out = await case.call("")
    _pending(out, gate, case.kind)
    assert not case.changed()
    done = await change_gate.decide(out["request_id"], True)
    assert done["status"] == "completed" and all(r["ok"] for r in done["results"]), done
    assert case.changed()


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_a_rejected_request_changes_nothing(env, gate, name: str) -> None:
    case = _cases(env)[name]
    out = await case.call("")
    _pending(out, gate, case.kind)
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected"
    # Only reads (what a card is built from) reached main or the window.
    assert not case.changed()
    assert set(env.main.events) <= {"state", "settings"} and set(env.window.calls) <= {"ui.tab.list"}


def test_every_kind_has_a_summary_and_a_card_title_in_both_languages() -> None:
    for lang in ("zh-TW", "en"):
        assert all(change_gate_text._VERBS[lang].get(kind) for kind in KINDS), lang
        assert all(change_gate_text._ASKS.get(kind, {}).get(lang) for kind in KINDS), lang
    assert not any("變更" in change_gate_text._VERBS["zh-TW"][k] + change_gate_text.ask_line(k, 1, "lead", "zh-TW") for k in KINDS)


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_the_card_reads_as_lines(env, gate, name: str) -> None:
    await _cases(env)[name].call("")
    request = gate["seen"]["announced"][-1]
    for lang in ("zh-TW", "en"):
        text = change_gate_text.card_text(request, lang)
        assert "{" not in text and '"' not in text and "True" not in text and "False" not in text, text


# ── app updates ─────────────────────────────────────────────────────────────


async def test_status_and_check_change_nothing_and_ask_no_one(env, gate) -> None:
    out = await tools.settings_app_update_status(ctx=None)
    assert out == {"ok": True, "state": env.main.state, "settings": env.main.settings}
    assert (await tools.settings_app_update_check(ctx=None))["ok"] is True
    assert gate["seen"]["announced"] == [] and change_gate.audit().recent() == []


async def test_nothing_to_download_or_install_is_refused_before_anyone_is_asked(env, gate) -> None:
    env.main.state["status"] = "idle"
    assert (await tools.settings_app_update_download(ctx=None))["error_code"] == "NOT_AVAILABLE"
    assert (await tools.settings_app_update_install(ctx=None))["error_code"] == "NOT_READY"
    assert gate["seen"]["announced"] == []


@pytest.mark.parametrize("ui", ["", "receipt"])
async def test_the_install_answers_and_sums_up_before_the_restart(env, gate, monkeypatch, ui: str) -> None:
    env.main.state["status"] = "downloaded"
    order: list[str] = []
    monkeypatch.setattr(tools, "INSTALL_DELAY_S", 0.05)

    async def summary(_ref: dict, text: str, _items: list) -> None:
        order.append("summary:" + text)

    async def notify(payload: dict) -> None:
        order.append("summary:" + change_gate_text.summary_text(payload, "zh-TW"))

    monkeypatch.setattr(change_gate, "post_summary_to_chat", summary)
    monkeypatch.setattr(change_gate, "notify_window", notify)
    # The restart waits for the answer below instead of racing it: a slow runner took
    # longer than INSTALL_DELAY_S to come back from change_gate.decide.
    answered = asyncio.Event()
    real_flush = change_gate.flush_all_summaries

    async def flush_after_the_answer() -> None:
        await asyncio.wait_for(answered.wait(), 5)
        await real_flush()

    monkeypatch.setattr(change_gate, "flush_all_summaries", flush_after_the_answer)
    real = env.main.unicast_host

    async def host(event: dict[str, Any]) -> bool:
        if event["type"] == app_update.REQUEST_TYPE:
            order.append("install")
        return await real(event)

    monkeypatch.setattr(app, "unicast_host", host)
    out = await tools.settings_app_update_install(ctx=None, user_instruction=_receipt() if ui else "")
    if not ui:
        request = _pending(out, gate, "app_update.install")
        for lang, line in (("zh-TW", "安裝後 Navide 會重新啟動，所有分格都會中斷。"),
                           ("en", "Navide restarts to install: every pane is interrupted.")):
            assert line in change_gate_text.card_text(request, lang)
        out = await change_gate.decide(out["request_id"], True)
        assert out["status"] == "completed" and out["results"][0]["restart_in_s"] == 0.05
    else:
        assert out["status"] == "executed" and out["version"] == "0.2.59"
    order.append("answer")
    answered.set()
    assert "install" not in order[:-1]
    await asyncio.sleep(0.2)
    assert order[0] == "answer" and order[-1] == "install", order
    summaries = [o for o in order if o.startswith("summary:")]
    assert len(summaries) == 1 and "安裝後 Navide 會重新啟動，所有分格都會中斷。" in summaries[0]
    assert order.index(summaries[0]) < order.index("install")


async def test_switching_to_beta_says_so_and_the_chat_button_confirms(env, gate) -> None:
    out = await tools.settings_app_update_set(settings={"channel": "beta"}, ctx=None)
    request = _pending(out, gate, "app_update.channel_beta")
    assert "beta 版沒有經過完整驗證，可能比較不穩定。" in change_gate_text.card_text(request, "zh-TW")
    assert "Beta builds are not fully tested and may be less stable." in change_gate_text.card_text(request, "en")
    assert env.main.settings["channel"] == "stable"
    approve = await _chat_approve_button(out["request_id"])
    pressed = await change_gate.decide_by_button(approve, presser_is_allowed=True,
                                                 pressed_in={"channel": "telegram", "chat_id": "42"})
    assert pressed.get("status") == "completed" and env.main.settings["channel"] == "beta", pressed


async def test_switching_to_beta_with_a_receipt_runs_and_back_to_stable_has_no_warning(env, gate) -> None:
    out = await tools.settings_app_update_set(settings={"channel": "beta"}, ctx=None, user_instruction=_receipt())
    assert out["status"] == "executed" and env.main.settings["channel"] == "beta"
    await tools.settings_app_update_set(settings={"channel": "stable"}, ctx=None)
    request = gate["seen"]["announced"][-1]
    assert request["kind"] == "app_update.settings"
    assert "beta 版" not in change_gate_text.card_text(request, "zh-TW")


async def test_turning_automatic_updates_off_keeps_the_normal_gate(env, gate) -> None:
    out = await tools.settings_app_update_set(settings={"autoCheck": False, "autoDownload": False}, ctx=None,
                                              user_instruction=_receipt())
    assert out["status"] == "executed" and out["settings"]["autoCheck"] is False
    text = change_gate_text.card_text({"kind": "app_update.settings", "items": [{
        "label": "app_update_settings", "detail": {"update_settings": {"autoCheck": False}}}]}, "zh-TW")
    assert "自動檢查更新：關閉" in text and "Navide 的更新設定" in text


@pytest.mark.parametrize("patch", [{}, {"nope": True}, {"autoCheck": "no"}, {"channel": "nightly"},
                                   {"downloadRetryCount": 1.5}, {"autoCheck": 1}])
async def test_a_bad_settings_patch_is_refused(env, gate, patch: dict) -> None:
    out = await tools.settings_app_update_set(settings=patch, ctx=None)
    assert out["error_code"] == "BAD_REQUEST" and gate["seen"]["announced"] == []


# ── the window ──────────────────────────────────────────────────────────────


async def test_a_reorder_must_name_every_tab_once(env, gate) -> None:
    for order in (["g-1"], ["g-1", "g-1"], ["g-1", "g-2", "g-3"], ["manual", "g-2", "g-1"]):
        assert (await tools.workspace_reorder_tabs(order=order, ctx=None))["error_code"] == "BAD_REQUEST"
    assert gate["seen"]["announced"] == []


async def test_cards_name_the_workspace_and_what_changes(env, gate) -> None:
    await tools.workspace_reorder_tabs(order=["g-2", "g-1"], ctx=None)
    text = change_gate_text.card_text(gate["seen"]["announced"][-1], "zh-TW")
    assert f"工作區：{gate['ws']}" in text and "原本：Build、Review" in text and "新順序：Review → Build" in text
    await tools.cli_mute_pane(target="helper", muted=True, ctx=None)
    text = change_gate_text.card_text(gate["seen"]["announced"][-1], "en")
    assert "helper" in text and f"Workspace: {gate['ws']}" in text
    await tools.workspace_recent_remove(path=env.other, ctx=None)
    text = change_gate_text.card_text(gate["seen"]["announced"][-1], "zh-TW")
    assert "只會從最近的工作區清單移除，資料夾和裡面的檔案都不會動。" in text and env.other in text


async def test_unknown_tabs_panes_and_paths_are_refused_before_anyone_is_asked(env, gate) -> None:
    assert (await tools.window_detach_group(group="Nope", ctx=None))["error_code"] == "NOT_FOUND"
    assert (await tools.window_detach_group(group="manual", ctx=None))["error_code"] == "BAD_REQUEST"
    assert (await tools.cli_minimize_pane(target="nobody", minimized=True, ctx=None))["ok"] is False
    assert (await tools.workspace_recent_pin(path="/not/recent", pinned=True, ctx=None))["error_code"] == "NOT_FOUND"
    assert gate["seen"]["announced"] == []


def test_removing_a_recent_workspace_counts_as_a_deletion() -> None:
    assert "workspace.remove".rsplit(".", 1)[1] in change_gate.DELETE_VERBS


def test_the_ui_actions_are_refused_on_ui_invoke() -> None:
    for action, tool in {"ui.tab.reorder": "workspace_reorder_tabs", "ui.tab.detach": "window_detach_group",
                         "ui.pane.minimize": "cli_minimize_pane", "ui.pane.collapse": "cli_collapse_pane",
                         "ui.pane.mute": "cli_mute_pane"}.items():
        assert mcp._DEDICATED_CLOSE_ACTIONS[action] == tool


def test_a_card_for_several_panes_counts_them_in_both_languages() -> None:
    items = [{"id": f"p-{n}", "label": name, "detail": {"workspace": "/w"}} for n, name in enumerate(("a", "b"))]
    request = {"kind": "pane.minimize", "summary": "", "requester": {"pane_name": "lead"}, "items": items}
    assert change_gate_text.card_text(request, "zh-TW").split("\n")[0] == "lead 想把 2 個分格縮到側邊欄，要執行嗎？"
    assert change_gate_text.card_text(request, "en").split("\n")[0] == "lead wants to minimize 2 panes to the sidebar. Go ahead?"


async def _chat_approve_button(request_id: str) -> str:
    """The approve button of the request's card in a chat. A request with no
    instruction behind it has no chat yet; it is sent there as the chat's
    "resend" sends a waiting card."""
    rec = change_gate.requests.get(request_id)
    rec.chat_ref = {"channel": "telegram", "chat_id": "42"}
    assert await change_gate.resend_in_chat(lambda ref: ref is rec.chat_ref) >= 1
    await change_gate.cards_sent()
    return next(t for t, d in rec.button_tokens.items() if d == "approve")
