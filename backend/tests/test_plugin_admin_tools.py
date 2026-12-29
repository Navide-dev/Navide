"""What the user manages about Navide plugins, as agent tools through the
change gate (0.2.57, mcp_server/plugin_admin_tools.py): with a receipt each
runs at once; without one nothing changes until the user approves, and a
rejection leaves everything as it was. The Host is faked the way the
plugins_enable / plugins_disable tests fake it; no Testplace code reaches a
card, an answer or the audit."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import pytest

from agent_team_backend import app, change_gate, change_gate_text, guard_off, user_commands
from agent_team_backend.mcp_server import plugin_admin_tools as tools
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.plugins import agent_tools_contract as contract

from .test_gated_admin_tools import _pending, _receipt, gate  # noqa: F401 - gate is a fixture

PLUGIN = "acme.notes"
DEV = "acme.devtool"
OTHER = "acme.other"
PACK = "acme.pack"


def _code() -> str:
    # Built at run time: no credential-shaped literal in the repository.
    return "tp" + "c_" + "Zq81" + "x9Lm"


class FakeHost:
    """Answers marketplace.query (installed) and the admin actions as the Host does."""

    def __init__(self) -> None:
        self.installed = [
            {"id": PLUGIN, "version": "1.2.0", "enabled": True, "source": "marketplace", "name": "Notes"},
            {"id": DEV, "version": "0.0.1", "enabled": True, "source": "developer-unpacked"},
        ]
        self.state: dict[str, Any] = {
            "stopped": [PLUGIN], "userStopped": [OTHER], "networkStrict": True, "prerelease": False,
            "notifyAgents": False, "restarts": 0, "packs": [{"id": PACK, "version": "1.0.0", "displayName": "Pack!",
                                                             "members": ["acme.a", "acme.b"],
                                                             "installedByPack": ["acme.a"]}],
            "removedMembers": [], "devReloads": 0, "devFolders": [DEV], "joined": [], "left": [],
            "revoked": [], "promoted": [], "devDigest": "a" * 64, "devConsented": "a" * 64, "devFolder": "/Users/me/dev/devtool",
            "devTrusted": True,
        }
        self.requests: list[dict[str, Any]] = []
        self.answer: dict[str, Any] | None = None

    def _act(self, payload: dict[str, Any]) -> dict[str, Any]:
        s, action, args = self.state, payload["action"], payload["args"]
        if self.answer is not None:
            return self.answer
        if action == "globalStopState":
            result: dict[str, Any] = {"stopped": [{"id": i, "byUser": False} for i in s["stopped"]]
                                      + [{"id": i, "byUser": True} for i in s["userStopped"]]}
        elif action == "resumeAll":
            resumed, s["stopped"] = s["stopped"], []
            if args["includeUserStopped"]:
                resumed, s["userStopped"] = resumed + s["userStopped"], []
            result = {"resumed": resumed, "failed": []}
        elif action in ("networkStrict", "prerelease", "notifyAgents"):
            field = {"networkStrict": "strict", "prerelease": "enabled", "notifyAgents": "allowed"}[action]
            result = {"before": s[action], field: args[field]}
            s[action] = args[field]
        elif action == "restart":
            s["restarts"] += 1
            result = {"packageVersion": "1.2.0"}
        elif action == "packList":
            result = {"packs": s["packs"]}
        elif action == "packRemove":
            s["packs"] = [p for p in s["packs"] if p["id"] != payload["plugin_id"]]
            s["removedMembers"] += args["members"]
            result = {"removed": True}
        elif action == "devReloadPreview":
            result = {"changed": s["devDigest"] != s["devConsented"], "permissionsDigest": s["devDigest"],
                      "folder": s["devFolder"], "trusted": s["devTrusted"],
                      "capabilities": [{"key": "nativeBackend", "params": {}},
                                       {"key": "network", "params": {"hosts": ["api.example.com"]}}],
                      "risk": "high"}
        elif action == "devReload":
            if args["expectedDigest"] != s["devDigest"] or args.get("expectedFolder", s["devFolder"]) != s["devFolder"]:
                return {"ok": False, "error": "DEVELOPER_FOLDER_CHANGED", "error_code": "ACTION_FAILED"}
            s["devReloads"] += 1
            s["devConsented"] = s["devDigest"]
            result = {"reloaded": True}
        elif action == "devRemove":
            s["devFolders"].remove(payload["plugin_id"])
            result = {}
        elif action == "testplaceJoin":
            s["joined"].append(args["code"])
            result = {"id": PLUGIN}
        elif action == "testplaceLeave":
            s["left"].append(payload["plugin_id"])
            result = {}
        elif action == "testplaceManage" and args["op"] == "codes":
            result = {"codes": [{"id": 7, "state": "active", "max_testers": 5, "testers": 1, "created_at": None}]}
        elif action == "testplaceManage" and args["op"] == "promote":
            s["promoted"].append(args["version"])
            result = {"version": args["version"], "state": "pending_review"}
        elif action == "testplaceManage" and args["op"] == "code-revoke":
            s["revoked"].append(args["codeId"])
            result = {"id": 7, "state": "revoked"}
        else:
            return {"ok": False, "error": "unknown", "error_code": "BAD_REQUEST"}
        return {"ok": True, "admin": True, "action": action, "pluginId": payload["plugin_id"], "result": result}

    async def unicast_host(self, event: dict[str, Any]) -> bool:
        payload = event["payload"]
        if event["type"] == contract.MARKETPLACE_QUERY_REQUEST_EVENT and payload["query"]["kind"] == "detail":
            resolve, answer = mcp.resolve_marketplace_query, {
                "ok": True, "result": {"kind": "detail", "item": {"publisher": {"name": "Acme Inc"}}}}
        elif event["type"] == contract.MARKETPLACE_QUERY_REQUEST_EVENT:
            resolve, answer = mcp.resolve_marketplace_query, {
                "ok": True, "result": {"kind": "installed", "items": self.installed}}
        else:
            assert event["type"] == contract.PLUGIN_AGENT_ACTION_REQUEST_EVENT
            self.requests.append(payload)
            resolve, answer = mcp.resolve_plugin_agent_action, self._act(payload)
        asyncio.get_running_loop().call_soon(resolve, payload["request_id"], answer)
        return True


@pytest.fixture
def host(gate, monkeypatch: pytest.MonkeyPatch) -> FakeHost:
    fake = FakeHost()
    monkeypatch.setattr(app, "unicast_host", fake.unicast_host)
    return fake


@dataclass
class Case:
    kind: str
    call: Callable[[str], Awaitable[dict[str, Any]]]
    changed: Callable[[], bool]


def _cases(h: FakeHost) -> dict[str, Case]:
    s = h.state
    restarts, reloads = s["restarts"], s["devReloads"]
    return {
        "plugins_enable_all": Case(
            "plugin.resume_all", lambda ui: tools.plugins_enable_all(ctx=None, user_instruction=ui),
            lambda: s["stopped"] == []),
        "plugins_enable_all_user_stopped": Case(
            "plugin.resume_all",
            lambda ui: tools.plugins_enable_all(include_user_stopped=True, ctx=None, user_instruction=ui),
            lambda: s["stopped"] == [] and s["userStopped"] == []),
        "plugins_set_network_strict": Case(
            "plugin.network_on",
            lambda ui: tools.plugins_set_network_strict(plugin_id=PLUGIN, strict=True, ctx=None, user_instruction=ui),
            lambda: bool(h.requests)),
        "plugins_set_prerelease": Case(
            "plugin.prerelease",
            lambda ui: tools.plugins_set_prerelease(plugin_id=PLUGIN, enabled=True, ctx=None, user_instruction=ui),
            lambda: s["prerelease"] is True),
        "plugins_set_notify_agents_off": Case(
            "plugin.notify_agents_off",
            lambda ui: tools.plugins_set_notify_agents(plugin_id=PLUGIN, allowed=False, ctx=None, user_instruction=ui),
            lambda: any(r["action"] == "notifyAgents" for r in h.requests)),
        "plugins_restart": Case(
            "plugin.restart", lambda ui: tools.plugins_restart(plugin_id=PLUGIN, ctx=None, user_instruction=ui),
            lambda: s["restarts"] > restarts),
        "plugins_pack_remove": Case(
            "plugin_pack.remove",
            lambda ui: tools.plugins_pack_remove(pack_id=PACK, members=["acme.a"], ctx=None, user_instruction=ui),
            lambda: s["packs"] == [] and s["removedMembers"] == ["acme.a"]),
        "plugins_dev_reload": Case(
            "plugin_dev.reload", lambda ui: tools.plugins_dev_reload(plugin_id=DEV, ctx=None, user_instruction=ui),
            lambda: s["devReloads"] > reloads),
        "plugins_dev_remove": Case(
            "plugin_dev.remove", lambda ui: tools.plugins_dev_remove(plugin_id=DEV, ctx=None, user_instruction=ui),
            lambda: s["devFolders"] == []),
        "marketplace_testplace_join": Case(
            "testplace.join",
            lambda ui: tools.marketplace_testplace_join(code="join me: " + _code(), ctx=None, user_instruction=ui),
            lambda: s["joined"] == [_code()]),
        "marketplace_testplace_leave": Case(
            "testplace.leave",
            lambda ui: tools.marketplace_testplace_leave(plugin_id=PLUGIN, ctx=None, user_instruction=ui),
            lambda: s["left"] == [PLUGIN]),
        "marketplace_testplace_manage": Case(
            "testplace.code_revoke",
            lambda ui: tools.marketplace_testplace_manage(plugin_id=PLUGIN, action="code-revoke", code_id="7",
                                                          ctx=None, user_instruction=ui),
            lambda: s["revoked"] == ["7"]),
        "marketplace_testplace_promote": Case(
            "testplace.promote",
            lambda ui: tools.marketplace_testplace_manage(plugin_id=PLUGIN, action="promote", version="1.2.0",
                                                          ctx=None, user_instruction=ui),
            lambda: s["promoted"] == ["1.2.0"]),
    }


CASE_NAMES = ["plugins_enable_all", "plugins_enable_all_user_stopped", "plugins_set_network_strict",
              "plugins_set_prerelease",
              "plugins_set_notify_agents_off", "plugins_restart", "plugins_pack_remove", "plugins_dev_reload",
              "plugins_dev_remove", "marketplace_testplace_join", "marketplace_testplace_leave",
              "marketplace_testplace_manage", "marketplace_testplace_promote"]
KINDS = ["plugin.resume_all", "plugin.network_on", "plugin.network_off", "plugin.prerelease", "plugin.notify_agents_on",
         "plugin.notify_agents_off", "plugin.restart", "plugin_pack.remove", "plugin_dev.reload", "plugin_dev.remove",
         "testplace.join", "testplace.leave", "testplace.code_revoke", "testplace.promote"]


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_with_a_receipt_it_runs_at_once(host, name: str) -> None:
    case = _cases(host)[name]
    assert not case.changed()
    out = await case.call(_receipt())
    assert out["ok"] is True and out["status"] == "executed", out
    rows = change_gate.audit().recent()
    assert [r["kind"] for r in rows] == [case.kind] and rows[0]["status"] == "executed"
    assert case.changed()


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_without_a_receipt_the_user_approves_first(host, gate, name: str) -> None:
    case = _cases(host)[name]
    out = await case.call("")
    _pending(out, gate, case.kind)
    assert not case.changed()
    done = await change_gate.decide(out["request_id"], True)
    assert done["status"] == "completed" and all(r["ok"] for r in done["results"]), done
    assert case.changed()


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_a_rejected_request_changes_nothing(host, gate, name: str) -> None:
    case = _cases(host)[name]
    out = await case.call("")
    _pending(out, gate, case.kind)
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected"
    # Only reads (what a card is built from) reached the Host.
    assert not case.changed() and all(r["action"] in ("packList", "globalStopState", "devReloadPreview")
                                      for r in host.requests)


def test_every_kind_has_a_summary_and_a_card_title_in_both_languages() -> None:
    for lang in ("zh-TW", "en"):
        assert all(change_gate_text._VERBS[lang].get(kind) for kind in KINDS), lang
        assert all(change_gate_text._ASKS.get(kind, {}).get(lang) for kind in KINDS), lang
        assert not any("變更" in change_gate_text._VERBS["zh-TW"][k] + change_gate_text.ask_line(k, 1, "lead", "zh-TW")
                       for k in KINDS)


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_the_card_reads_as_lines(host, gate, name: str) -> None:
    await _cases(host)[name].call("")
    request = gate["seen"]["announced"][-1]
    for lang in ("zh-TW", "en"):
        text = change_gate_text.card_text(request, lang)
        assert "{" not in text and '"' not in text and "True" not in text and "False" not in text, text


# ── the network rule ────────────────────────────────────────────────────────


WIDENING = {
    "plugin.network_off": (
        lambda ui: tools.plugins_set_network_strict(plugin_id=PLUGIN, strict=False, ctx=None, user_instruction=ui),
        lambda h: h.state["networkStrict"] is False,
        ["這個外掛可以連到任何網站。", "This plugin can connect to any website."]),
    "plugin.notify_agents_on": (
        lambda ui: tools.plugins_set_notify_agents(plugin_id=PLUGIN, allowed=True, ctx=None, user_instruction=ui),
        lambda h: h.state["notifyAgents"] is True,
        ["這個外掛可以把訊息送進 agent。", "This plugin can send messages into agents."]),
}


def _ui() -> str:
    return user_commands.issue("p-1", "telegram", "do it", {"channel": "telegram", "chat_id": "42"})


@pytest.mark.parametrize("kind", list(WIDENING))
async def test_a_widening_switch_runs_with_a_receipt(host, gate, kind: str) -> None:
    call, changed, _lines = WIDENING[kind]
    if kind == "plugin.network_off":  # under Guard's master switch: never from a chat
        out = await call(_ui())
        assert out["code"] == "CHANGE_REFUSED" and not changed(host), out
        out = await call(user_commands.issue("p-1", "local", "do it"))
    else:
        out = await call(_ui())
    assert out["status"] == "executed" and changed(host), out


@pytest.mark.parametrize("kind", list(WIDENING))
async def test_a_widening_switch_says_what_follows_and_a_chat_button_confirms_it(host, gate, kind: str) -> None:
    call, changed, lines = WIDENING[kind]
    out = await call("")
    request = _pending(out, gate, kind)
    assert host.requests == []
    assert lines[0] in change_gate_text.card_text(request, "zh-TW")
    assert lines[1] in change_gate_text.card_text(request, "en")
    approve = await _chat_approve_button(out["request_id"])
    pressed = await change_gate.decide_by_button(approve, presser_is_allowed=True,
                                                 pressed_in={"channel": "telegram", "chat_id": "42"})
    assert pressed.get("status") == "completed" and changed(host), pressed


@pytest.mark.parametrize("kind", list(WIDENING))
async def test_a_rejected_widening_switch_changes_nothing(host, gate, kind: str) -> None:
    call, changed, _lines = WIDENING[kind]
    out = await call("")
    _pending(out, gate, kind)
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected"
    assert not changed(host) and host.requests == []


async def test_resume_all_leaves_the_users_own_stops_alone_by_default(host, gate) -> None:
    out = await tools.plugins_enable_all(ctx=None)
    text = change_gate_text.card_text(gate["seen"]["announced"][-1], "zh-TW")
    assert f"會恢復：{PLUGIN}" in text and "也會恢復你自己停掉的" not in text
    await change_gate.decide(out["request_id"], True)
    assert host.state["stopped"] == [] and host.state["userStopped"] == [OTHER]
    assert host.requests[-1]["args"] == {"includeUserStopped": False}


async def test_resume_all_can_include_the_users_own_stops(host, gate) -> None:
    out = await tools.plugins_enable_all(include_user_stopped=True, ctx=None)
    request = gate["seen"]["announced"][-1]
    assert f"也會恢復你自己停掉的：{OTHER}" in change_gate_text.card_text(request, "zh-TW")
    assert f"Also resumes the ones you stopped yourself: {OTHER}" in change_gate_text.card_text(request, "en")
    await change_gate.decide(out["request_id"], True)
    assert host.state["userStopped"] == []


# ── reads, refusals, what is never shown ────────────────────────────────────


async def test_the_card_names_the_plugin_by_its_name_version_and_source(host, gate) -> None:
    await tools.plugins_restart(plugin_id=PLUGIN, ctx=None)
    text = change_gate_text.card_text(gate["seen"]["announced"][-1], "zh-TW")
    assert "• Notes 1.2.0\n" in text and "來源：已審核" in text and PLUGIN not in text


async def test_a_same_named_plugin_is_told_apart_by_publisher_and_namespace(host, gate) -> None:
    # The same name once folded (NFKC, case): a full-width name cannot pass for it.
    host.installed.append({"id": "other.notes2", "version": "9.9.9", "enabled": True, "name": "ＮＯＴＥＳ"})
    await tools.plugins_restart(plugin_id=PLUGIN, ctx=None)
    request = gate["seen"]["announced"][-1]
    assert "• Notes 1.2.0（Acme Inc · acme）" in change_gate_text.card_text(request, "zh-TW")
    assert "• Notes 1.2.0 (Acme Inc · acme)" in change_gate_text.card_text(request, "en")


async def test_a_plugin_name_is_cleaned_and_falls_back_to_its_short_id(host, gate) -> None:
    host.installed[0]["name"] = "No\u202etes\u200b"
    await tools.plugins_restart(plugin_id=PLUGIN, ctx=None)
    text = change_gate_text.card_text(gate["seen"]["announced"][-1], "en")
    assert "• No tes 1.2.0\n" in text and "\u202e" not in text and "\u200b" not in text
    await tools.plugins_dev_reload(plugin_id=DEV, ctx=None)
    assert "• devtool 0.0.1" in change_gate_text.card_text(gate["seen"]["announced"][-1], "en")


# ── a developer folder whose permissions changed ────────────────────────────


async def test_a_reload_with_unchanged_permissions_says_a_later_change_stops_it(host, gate) -> None:
    out = await tools.plugins_dev_reload(plugin_id=DEV, ctx=None)
    _pending(out, gate, "plugin_dev.reload")
    request = gate["seen"]["announced"][-1]
    zh, en = (change_gate_text.card_text(request, lang) for lang in ("zh-TW", "en"))
    assert "如果在你核准前權限或背景程式有變動，就不會重新載入。" in zh and "後端" not in zh
    assert "If its permissions or background program change before you approve, it is not reloaded." in en
    assert "backend" not in en and "This reload gives it new permissions." not in en


async def test_a_reload_with_new_permissions_lists_them_and_unloads_nothing_before_the_approval(host, gate) -> None:
    host.state["devDigest"] = "b" * 64
    out = await tools.plugins_dev_reload(plugin_id=DEV, ctx=None)
    _pending(out, gate, "plugin_dev.reload")
    request = gate["seen"]["announced"][-1]
    zh, en = (change_gate_text.card_text(request, lang) for lang in ("zh-TW", "en"))
    first_zh = zh.split("• devtool 0.0.1", 1)[1].splitlines()[1].strip()
    first_en = en.split("• devtool 0.0.1", 1)[1].splitlines()[1].strip()
    assert first_zh == "這次重新載入會給它新的權限。" and first_en == "This reload gives it new permissions."
    assert "api.example.com" in en and "Risk: High" in en
    # Only the read the card is built from reached the Host: the running plugin is untouched.
    assert [r["action"] for r in host.requests] == ["devReloadPreview"]
    approve = await _chat_approve_button(out["request_id"])
    pressed = await change_gate.decide_by_button(approve, presser_is_allowed=True,
                                                 pressed_in={"channel": "telegram", "chat_id": "42"})
    assert pressed.get("status") == "completed", pressed
    assert host.requests[-1]["action"] == "devReload" and host.requests[-1]["args"] == {"expectedDigest": "b" * 64,
                                                                                       "expectedFolder": "/Users/me/dev/devtool"}
    assert host.state["devReloads"] == 1 and host.state["devConsented"] == "b" * 64


async def test_a_folder_that_changes_again_before_the_approval_is_not_reloaded(host, gate) -> None:
    host.state["devDigest"] = "b" * 64
    out = await tools.plugins_dev_reload(plugin_id=DEV, ctx=None)
    host.state["devDigest"] = "c" * 64
    done = await change_gate.decide(out["request_id"], True)
    assert not all(r["ok"] for r in done.get("results") or [{"ok": False}]), done
    assert host.state["devReloads"] == 0 and host.state["devConsented"] == "a" * 64


async def test_the_reload_card_names_the_folder(host, gate) -> None:
    for digest in ("a" * 64, "b" * 64):
        host.state["devDigest"] = digest
        await tools.plugins_dev_reload(plugin_id=DEV, ctx=None)
        request = gate["seen"]["announced"][-1]
        assert "資料夾：/Users/me/dev/devtool" in change_gate_text.card_text(request, "zh-TW")
        assert "Folder: /Users/me/dev/devtool" in change_gate_text.card_text(request, "en")


async def test_a_folder_moved_before_the_approval_is_not_reloaded(host, gate) -> None:
    host.state["devDigest"] = "b" * 64
    out = await tools.plugins_dev_reload(plugin_id=DEV, ctx=None)
    host.state["devFolder"] = "/Users/me/elsewhere/devtool"
    done = await change_gate.decide(out["request_id"], True)
    assert not all(r["ok"] for r in done.get("results") or [{"ok": False}]), done
    assert host.state["devReloads"] == 0 and host.state["devConsented"] == "a" * 64


async def test_a_folder_another_program_added_says_so_on_the_card(host, gate) -> None:
    host.state.update(devDigest="b" * 64, devTrusted=False)
    await tools.plugins_dev_reload(plugin_id=DEV, ctx=None)
    request = gate["seen"]["announced"][-1]
    assert "這個資料夾是其他程式加進來的，Navide 還沒信任過它。" in change_gate_text.card_text(request, "zh-TW")
    assert "Another program added this folder; Navide has not trusted it yet." in (
        change_gate_text.card_text(request, "en"))


async def test_a_reload_by_the_users_instruction_tells_the_user_what_it_gave(host, gate, monkeypatch) -> None:
    told: list[str] = []

    async def summary(_ref: dict, text: str, _items: list) -> None:
        told.append(text)

    monkeypatch.setattr(change_gate, "post_summary_to_chat", summary)
    host.state["devDigest"] = "b" * 64
    out = await tools.plugins_dev_reload(plugin_id=DEV, ctx=None, user_instruction=_ui())
    assert out["ok"] is True and out["status"] == "executed", out
    assert host.state["devReloads"] == 1 and host.state["devConsented"] == "b" * 64
    await change_gate.flush_all_summaries()
    [text] = told
    assert "This reload gave it new permissions:" in text and "api.example.com" in text, text
    assert "Another program added this folder" not in text, text


@pytest.mark.parametrize("off", [True, False])
@pytest.mark.parametrize("digest", ["a" * 64, "b" * 64], ids=["same permissions", "new permissions"])
async def test_the_notice_says_a_folder_is_not_trusted(host, gate, monkeypatch, digest: str, off: bool) -> None:
    told: list[str] = []

    async def is_off() -> bool:
        return off

    async def window(payload: dict) -> None:
        told.append(change_gate_text.summary_text(payload, "zh-TW"))

    monkeypatch.setattr(guard_off, "is_off", is_off)
    monkeypatch.setattr(change_gate, "notify_window", window)
    host.state.update(devDigest=digest, devTrusted=False)
    out = await tools.plugins_dev_reload(plugin_id=DEV, ctx=None)
    said = "這個資料夾是其他程式加進來的，Navide 還沒信任過它。"
    if not off:
        # The card is as it was: it says so with new permissions only.
        card = change_gate_text.card_text(gate["seen"]["announced"][-1], "zh-TW")
        assert (said in card) is (digest == "b" * 64)
        return
    assert out["status"] == "executed", out
    await change_gate.flush_all_summaries()
    [text] = told
    assert text.count(said) == 1


async def test_a_folder_another_program_added_is_asked_on_the_card_even_with_an_instruction(host, gate) -> None:
    host.state.update(devDigest="b" * 64, devTrusted=False)
    out = await tools.plugins_dev_reload(plugin_id=DEV, ctx=None, user_instruction=_ui())
    assert out["ok"] is True and out["status"] == "pending_confirmation", out
    assert host.state["devReloads"] == 0 and host.state["devConsented"] == "a" * 64
    request = gate["seen"]["announced"][-1]
    card = change_gate_text.card_text(request, "en")
    assert "Folder: /Users/me/dev/devtool" in card and "api.example.com" in card, card
    assert "Another program added this folder; Navide has not trusted it yet." in card, card
    # The card went to the chat the instruction came from, and its button approves it there.
    await change_gate.cards_sent()
    rec = change_gate.requests.get(out["request_id"])
    approve = next(t for t, d in rec.button_tokens.items() if d == "approve")
    assert (await change_gate.decide_by_button(approve, presser_is_allowed=True,
                                               pressed_in={"channel": "telegram", "chat_id": "42"}))["status"] == "completed"
    assert host.state["devReloads"] == 1 and host.state["devConsented"] == "b" * 64


async def test_a_rejected_reload_with_new_permissions_changes_nothing(host, gate) -> None:
    host.state["devDigest"] = "b" * 64
    out = await tools.plugins_dev_reload(plugin_id=DEV, ctx=None)
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected"
    assert [r["action"] for r in host.requests] == ["devReloadPreview"] and host.state["devReloads"] == 0


async def test_an_unknown_plugin_is_refused_before_anyone_is_asked(host, gate) -> None:
    out = await tools.plugins_restart(plugin_id="acme.gone", ctx=None, user_instruction=_receipt())
    assert out["error_code"] == "NOT_INSTALLED" and gate["seen"]["announced"] == []
    out = await tools.plugins_dev_reload(plugin_id=PLUGIN, ctx=None, user_instruction=_receipt())
    assert out["error_code"] == "NOT_DEVELOPER_PLUGIN" and gate["seen"]["announced"] == []


async def test_the_pack_list_is_read_without_a_gate_and_drops_the_publishers_name(host, gate) -> None:
    out = await tools.plugins_pack_list(ctx=None)
    assert out == {"ok": True, "packs": [{"id": PACK, "version": "1.0.0", "members": ["acme.a", "acme.b"],
                                          "installedByPack": ["acme.a"]}]}
    assert gate["seen"]["announced"] == []


async def test_a_pack_member_it_did_not_install_is_refused(host, gate) -> None:
    out = await tools.plugins_pack_remove(pack_id=PACK, members=["acme.b"], ctx=None, user_instruction=_receipt())
    assert out["error_code"] == "BAD_REQUEST" and host.state["removedMembers"] == []


async def test_the_join_code_is_on_no_card_answer_or_audit_row(host, gate) -> None:
    out = await _cases(host)["marketplace_testplace_join"].call("")
    request = gate["seen"]["announced"][-1]
    assert _code() not in json.dumps(request) and _code() not in json.dumps(out)
    assert "邀請碼或公開測試碼（不顯示）" in change_gate_text.card_text(request, "zh-TW")
    done = await change_gate.decide(out["request_id"], True)
    assert done["status"] == "completed" and host.state["joined"] == [_code()]
    assert _code() not in json.dumps(done) and _code() not in json.dumps(change_gate.audit().recent())
    assert (await tools.marketplace_testplace_join(code="nothing here", ctx=None))["error_code"] == "BAD_CODE"


async def test_creating_a_code_is_the_users_own_press(host, gate) -> None:
    out = await tools.marketplace_testplace_manage(plugin_id=PLUGIN, action="code-create", ctx=None,
                                                   user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "USER_ONLY"
    assert host.requests == [] and gate["seen"]["announced"] == []


async def test_sending_a_build_to_review_says_who_can_install_it_and_a_chat_button_confirms_it(host, gate) -> None:
    out = await tools.marketplace_testplace_manage(plugin_id=PLUGIN, action="promote", version="1.2.0", ctx=None)
    _pending(out, gate, "testplace.promote")
    request = gate["seen"]["announced"][-1]
    zh, en = change_gate_text.card_text(request, "zh-TW"), change_gate_text.card_text(request, "en")
    assert "會把這個版本送進 Navide 市集審核；通過後所有人都能從市集安裝。" in zh and "1.2.0" in zh, zh
    assert "Sends this version to Navide Marketplace review; once approved, anyone can install it from the " \
           "Marketplace." in en and "1.2.0" in en, en
    assert host.state["promoted"] == []
    approve = await _chat_approve_button(out["request_id"])
    assert (await change_gate.decide_by_button(approve, presser_is_allowed=True,
                                               pressed_in={"channel": "telegram", "chat_id": "42"}))["status"] == "completed"
    assert host.state["promoted"] == ["1.2.0"]
    assert host.requests[-1]["args"] == {"op": "promote", "version": "1.2.0"}


@pytest.mark.parametrize("version", ["", "  ", "1.2.0/../x", "v" * 129])
async def test_a_build_to_review_needs_a_version(host, gate, version: str) -> None:
    out = await tools.marketplace_testplace_manage(plugin_id=PLUGIN, action="promote", version=version, ctx=None,
                                                   user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "BAD_REQUEST", out
    assert host.requests == [] and gate["seen"]["announced"] == []


async def test_the_code_list_is_read_without_a_gate(host, gate) -> None:
    out = await tools.marketplace_testplace_manage(plugin_id=PLUGIN, action="codes", ctx=None)
    assert out["ok"] is True and out["codes"][0]["id"] == 7 and gate["seen"]["announced"] == []
    assert host.requests[-1]["args"] == {"op": "codes"}


async def test_a_host_error_reaches_the_agent_in_navides_words(host, gate) -> None:
    host.answer = {"ok": False, "error": "TESTPLACE_ERROR [BAD_CODE]: <publisher text>", "error_code": "ACTION_FAILED"}
    out = await _cases(host)["marketplace_testplace_join"].call(_receipt())
    assert out["ok"] is False and "<publisher text>" not in json.dumps(out) and "BAD_CODE" in out["error"]


async def _chat_approve_button(request_id: str) -> str:
    """The approve button of the request's card in a chat. A request with no
    instruction behind it has no chat yet; it is sent there as the chat's
    "resend" sends a waiting card."""
    rec = change_gate.requests.get(request_id)
    rec.chat_ref = {"channel": "telegram", "chat_id": "42"}
    assert await change_gate.resend_in_chat(lambda ref: ref is rec.chat_ref) >= 1
    await change_gate.cards_sent()
    return next(t for t, d in rec.button_tokens.items() if d == "approve")
