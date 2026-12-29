"""System scheduled jobs, webhook triggers, chat bindings, the quota account
switch, share links and settings bundles as agent tools through the change
gate (0.2.57, mcp_server/gated_system_tools.py): with a receipt each runs at
once; without one nothing changes until the user approves, and a rejection
leaves everything as it was. No answer or audit row carries a webhook key."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

import pytest

from agent_team_backend import (
    agent_messaging, app, change_gate, change_gate_text, channels, executions_service, guard_fail_closed,
    quota_failover, settings_bundle, share_links, user_commands, webhook_service, webhook_triggers,
)
from agent_team_backend.mcp_server import gated_system_tools as tools
from agent_team_backend.mcp_server import server as mcp

from .test_gated_admin_tools import _pending, _receipt, gate  # noqa: F401 - gate is a fixture
from .test_webhook_service import GATE, PIPE, Window, graph, slot

KINDS = [
    "execution.enable", "execution.disable", "execution.remove", "webhook.create", "webhook.enable",
    "webhook.disable", "webhook.attended", "webhook.rotate", "channel.remove", "failover.policy", "share.rekey",
    "share.export", "share.import", "share.import_command", "mcp_server.command", "webhook.unattended_on",
    "webhook.create_unguarded",
]


# ── fakes ───────────────────────────────────────────────────────────────────


@dataclass
class Jobs:
    crontab: dict[str, bool] = field(default_factory=lambda: {"0 3 * * * /usr/local/bin/backup.sh": True})
    agents: dict[str, bool] = field(default_factory=lambda: {"com.me.sync": True})
    plist: str = ""

    async def listing(self) -> dict[str, Any]:
        return {
            "platform": "darwin", "scanned_at": 0,
            "crontab": {"supported": True, "entries": [
                {"name": "backup.sh", "schedule": "0 3 * * *", "command": raw.split(" ", 5)[-1], "raw": raw,
                 "enabled": on} for raw, on in self.crontab.items()]},
            "launch_agents": {"supported": True, "error": None, "unreadable": [], "agents": [
                {"label": label, "name": "Sync", "plist_path": self.plist, "scope": "user", "managed": True,
                 "loaded": on} for label, on in self.agents.items()]},
        }


class Bindings:
    def __init__(self, panes: list[str]) -> None:
        self.rows = {p: {"pane_id": p, "platform": "telegram", "title": f"chat {p}"} for p in panes}
        self.store = SimpleNamespace(bindings=lambda: [SimpleNamespace(pane_id=p, workspace_path="") for p in self.rows])

    def bindings(self) -> dict[str, Any]:
        return {"ok": True, "bindings": list(self.rows.values())}

    async def unbind_many(self, pane_ids: list[str]) -> dict[str, Any]:
        for p in pane_ids:
            self.rows.pop(p, None)
        return {"ok": True, "results": [{"pane_id": p, "ok": True, "removed": True} for p in pane_ids]}


class Failover:
    def __init__(self) -> None:
        self.mode = "notify"
        self.store = SimpleNamespace(policy=lambda: {"mode": self.mode, "updatedAt": None})

    async def set_policy(self, mode: str) -> dict[str, Any]:
        self.mode = mode
        return {"mode": mode, "updatedAt": "now"}


def _secret() -> str:
    # Built at run time: no credential-shaped literal in the repository.
    return "sh" + "are-" + "key-" + "xyz"


BUNDLE = {"bundleVersion": 1, "scopes": {}}


@pytest.fixture
def env(gate, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    out: dict[str, Any] = dict(gate)
    ws = str(gate["ws"])
    agent_messaging.register("p-3", "far", ws, agent_key="claude")

    # system scheduled jobs
    jobs = Jobs(plist=str(tmp_path / "com.me.sync.plist"))
    Path(jobs.plist).write_bytes(
        b'<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>Label</key><string>com.me.sync'
        b'</string><key>ProgramArguments</key><array><string>/usr/bin/rsync</string><string>-a</string></array>'
        b'</dict></plist>')

    async def set_cron(raw: str, enabled: bool) -> None:
        jobs.crontab[raw] = enabled

    async def remove_cron(raw: str) -> None:
        jobs.crontab.pop(raw)

    async def set_agent(label: str, enabled: bool) -> None:
        jobs.agents[label] = enabled

    async def remove_agent(label: str) -> None:
        jobs.agents.pop(label)

    monkeypatch.setattr(executions_service, "list_executions", jobs.listing)
    monkeypatch.setattr(executions_service, "set_crontab_enabled", set_cron)
    monkeypatch.setattr(executions_service, "remove_crontab_entry", remove_cron)
    monkeypatch.setattr(executions_service, "set_launch_agent_enabled", set_agent)
    monkeypatch.setattr(executions_service, "remove_launch_agent", remove_agent)
    out["jobs"] = jobs

    # webhook triggers
    monkeypatch.setattr(guard_fail_closed, "unattended_supported", lambda: True)
    monkeypatch.setattr(app, "database", gate["db"], raising=False)
    store = webhook_triggers.WebhookStore(gate["db"])
    service = webhook_service.WebhookService(
        store=store, db=gate["db"], window=Window(), pipeline={PIPE: {"id": PIPE, "graph": graph(GATE, slot("a"))}}.get,
        known_program=lambda agent, program: program == agent,
    )
    webhook_service.configure(service)
    keys: list[str] = []
    create, rotate = store.create, store.rotate

    def recording_create(**kw: Any) -> Any:
        trigger, key = create(**kw)
        keys.append(key)
        return trigger, key

    def recording_rotate(trigger_id: str) -> str:
        keys.append(rotate(trigger_id))
        return keys[-1]

    monkeypatch.setattr(store, "create", recording_create)
    monkeypatch.setattr(store, "rotate", recording_rotate)
    trigger, _key = store.create(name="deploy", workspace=ws, pipeline_id=PIPE)
    store.set_unattended(trigger["id"], True)
    out.update(store=store, trigger=trigger, keys=keys)

    # chat bindings
    bindings = Bindings(["p-2", "p-3"])
    monkeypatch.setattr(channels, "get_manager", lambda: bindings)
    out["bindings"] = bindings

    # the quota account switch
    failover = Failover()
    monkeypatch.setattr(app, "quota_failover", failover, raising=False)
    out["failover"] = failover

    # share links
    links = {"L1": {"linkId": "L1", "title": "plan"}}
    rekeyed: list[str] = []

    async def list_links(_client: Any) -> list[dict[str, Any]]:
        return list(links.values())

    async def rekey(_client: Any, link_id: str) -> Any:
        rekeyed.append(link_id)
        return SimpleNamespace(link_id="L2", url="https://share.example.com/s/L2#" + _secret(), expires_at=1,
                               replaced=True)

    monkeypatch.setattr(mcp, "_share_cloud_ready", lambda: True)
    monkeypatch.setattr(share_links, "ServerLinksClient", lambda: object())
    monkeypatch.setattr(share_links, "list_links", list_links)
    monkeypatch.setattr(share_links, "rekey", rekey)
    out["rekeyed"] = rekeyed

    # settings bundles
    imported: list[dict[str, Any]] = []
    exported: list[dict[str, Any]] = []
    items = {"mcp": {"local": {"transport": "stdio", "command": "npx", "args": ["-y", "tool"]},
                     "web": {"transport": "http", "url": "https://mcp.example.com/mcp"}},
             "skills": {"review": {"files": {}}}, "prompts": {}, "memory": {}}

    def export_bundle(selection: dict[str, Any], *, name: str = "", description: str = "") -> dict[str, Any]:
        exported.append(selection)
        scopes = {s: {"items": {i: items[s][i] for i in settings_bundle.selected_ids(selection, s)}}
                  for s in settings_bundle.SCOPES}
        return {"bundleVersion": 1, "name": name, "scopes": scopes}

    def read_bundle(raw: Any) -> dict[str, Any]:
        return {s: dict(items[s]) for s in settings_bundle.SCOPES}

    def preview_import(raw: Any) -> list[dict[str, Any]]:
        return [{"scope": s, "id": i, "action": "create", "reason": ""} for s in settings_bundle.SCOPES for i in items[s]]

    def apply_import(raw: Any, selection: dict[str, Any]) -> dict[str, Any]:
        imported.append(selection)
        rows = [{"scope": s, "id": i, "action": "create", "ok": True, "reason": ""}
                for s in settings_bundle.SCOPES for i in settings_bundle.selected_ids(selection, s)]
        return {"results": rows, "settings_deltas": [], "mcp_changed": False}

    monkeypatch.setattr(settings_bundle, "export_bundle", export_bundle)
    monkeypatch.setattr(settings_bundle, "read_bundle", read_bundle)
    monkeypatch.setattr(settings_bundle, "preview_import", preview_import)
    monkeypatch.setattr(settings_bundle, "apply_import", apply_import)
    monkeypatch.setattr(settings_bundle, "_local_state", lambda _scope: {})  # nothing here yet
    out.update(imported=imported, exported=exported)
    yield out
    webhook_service.configure(None)


# ── one case per gated tool ─────────────────────────────────────────────────


@dataclass
class Case:
    kind: str
    call: Callable[[str], Awaitable[dict[str, Any]]]
    changed: Callable[[], bool]


def _trig(e: dict[str, Any]) -> dict[str, Any]:
    return next(t for t in e["store"].list() if t["id"] == e["trigger"]["id"])


def _cases(e: dict[str, Any]) -> dict[str, Case]:
    jobs, raw, tid = e["jobs"], "0 3 * * * /usr/local/bin/backup.sh", e["trigger"]["id"]
    key_count = len(e["keys"])
    return {
        "scheduler_system_set_enabled": Case(
            "execution.disable",
            lambda ui: tools.scheduler_system_set_enabled(kind="crontab", target=raw, enabled=False, ctx=None,
                                                          user_instruction=ui),
            lambda: jobs.crontab[raw] is False),
        "scheduler_system_set_enabled_agent": Case(
            "execution.disable",
            lambda ui: tools.scheduler_system_set_enabled(kind="launchagent", target="com.me.sync", enabled=False,
                                                          ctx=None, user_instruction=ui),
            lambda: jobs.agents["com.me.sync"] is False),
        "scheduler_system_remove": Case(
            "execution.remove",
            lambda ui: tools.scheduler_system_remove(kind="crontab", target=raw, ctx=None, user_instruction=ui),
            lambda: raw not in jobs.crontab),
        "pipeline_webhook_create": Case(
            "webhook.create",
            lambda ui: tools.pipeline_webhook_create(name="ci", pipeline_id=PIPE, ctx=None, user_instruction=ui),
            lambda: any(t["name"] == "ci" for t in e["store"].list())),
        "pipeline_webhook_set_enabled": Case(
            "webhook.enable",
            lambda ui: tools.pipeline_webhook_set_enabled(id=tid, enabled=True, ctx=None, user_instruction=ui),
            lambda: _trig(e)["enabled"] is True),
        "pipeline_webhook_set_unattended": Case(
            "webhook.attended",
            lambda ui: tools.pipeline_webhook_set_unattended(id=tid, unattended=False, ctx=None, user_instruction=ui),
            lambda: _trig(e)["unattended"] is False),
        "pipeline_webhook_rotate": Case(
            "webhook.rotate",
            lambda ui: tools.pipeline_webhook_rotate(id=tid, ctx=None, user_instruction=ui),
            lambda: len(e["keys"]) > key_count),
        "channels_unbind_many": Case(
            "channel.remove",
            lambda ui: tools.channels_unbind_many(pane_ids=["p-2", "p-3"], ctx=None, user_instruction=ui),
            lambda: e["bindings"].rows == {}),
        "cli_failover_set_policy": Case(
            "failover.policy",
            lambda ui: tools.cli_failover_set_policy(mode="auto", ctx=None, user_instruction=ui),
            lambda: e["failover"].mode == "auto"),
        "share_rekey": Case(
            "share.rekey",
            lambda ui: tools.share_rekey(link_id="L1", ctx=None, user_instruction=ui),
            lambda: e["rekeyed"] == ["L1"]),
        "share_export": Case(
            "share.export",
            lambda ui: tools.share_export(selection={"skills": ["review"]}, name="team", ctx=None,
                                          user_instruction=ui),
            # One build to check the selection, one when it runs.
            lambda: len(e["exported"]) == 2),
        "share_import_apply": Case(
            "share.import",
            lambda ui: tools.share_import_apply(bundle=BUNDLE, selection={"skills": ["review"], "mcp": ["web"]},
                                                ctx=None, user_instruction=ui),
            # A sort at a time: each is recorded before it is written over.
            lambda: e["imported"] == [{"mcp": ["web"]}, {"skills": ["review"]}]),
    }


CASE_NAMES = ["scheduler_system_set_enabled", "scheduler_system_set_enabled_agent", "scheduler_system_remove",
              "pipeline_webhook_create", "pipeline_webhook_set_enabled", "pipeline_webhook_set_unattended",
              "pipeline_webhook_rotate", "channels_unbind_many", "cli_failover_set_policy", "share_rekey",
              "share_export", "share_import_apply"]


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_with_a_receipt_it_runs_at_once(env, name: str) -> None:
    case = _cases(env)[name]
    assert not case.changed()
    out = await case.call(_receipt())
    assert out["ok"] is True and out["status"] == "executed", out
    rows = change_gate.audit().recent()
    assert rows and {r["kind"] for r in rows} == {case.kind} and {r["status"] for r in rows} == {"executed"}
    assert case.changed()


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_without_a_receipt_the_user_approves_first(env, name: str) -> None:
    case = _cases(env)[name]
    out = await case.call("")
    _pending(out, env, case.kind)
    assert not case.changed()
    done = await change_gate.decide(out["request_id"], True)
    assert done["status"] == "completed" and all(r["ok"] for r in done["results"]), done
    assert case.changed()
    assert {r["status"] for r in change_gate.audit().recent()} == {"confirmed"}


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_a_rejected_request_changes_nothing(env, name: str) -> None:
    case = _cases(env)[name]
    out = await case.call("")
    _pending(out, env, case.kind)
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected"
    assert not case.changed()
    assert {r["status"] for r in change_gate.audit().recent()} == {"rejected"}


def test_every_kind_has_a_summary_and_a_card_title_in_both_languages() -> None:
    for lang in ("zh-TW", "en"):
        assert all(change_gate_text._VERBS[lang].get(kind) for kind in KINDS), lang
        assert all(change_gate_text._ASKS.get(kind, {}).get(lang) for kind in KINDS), lang


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_the_card_reads_as_lines_without_raw_values(env, name: str) -> None:
    out = await _cases(env)[name].call("")
    request = env["seen"]["announced"][-1]
    for lang in ("zh-TW", "en"):
        text = change_gate_text.card_text(request, lang)
        assert "{" not in text and '"' not in text and env["trigger"]["id"] not in text, text
    assert out["status"] == "pending_confirmation"


# ── reads ───────────────────────────────────────────────────────────────────


async def test_the_lists_read_without_a_gate_and_carry_no_key(env) -> None:
    jobs = await tools.scheduler_system_list(ctx=None)
    assert jobs["ok"] and jobs["crontab"]["entries"][0]["name"] == "backup.sh"
    hooks = await tools.pipeline_webhook_list(ctx=None)
    assert hooks["ok"] and [t["name"] for t in hooks["triggers"]] == ["deploy"]
    assert not any(k in json.dumps(hooks) for k in env["keys"])
    preview = await tools.share_import_preview(bundle=BUNDLE, ctx=None)
    assert preview["ok"] and preview["items"]
    assert env["seen"]["announced"] == [] and change_gate.audit().recent() == []


async def test_the_webhook_list_reads_what_the_window_shows(env) -> None:
    hooks = await tools.pipeline_webhook_list(ctx=None)
    assert hooks["ok"] is True and set(hooks) == {"ok", "accepting", "listening", "triggers"}, hooks


# ── system scheduled jobs ───────────────────────────────────────────────────


async def test_the_card_shows_a_launch_agents_full_command(env) -> None:
    await _cases(env)["scheduler_system_set_enabled_agent"].call("")
    detail = env["seen"]["announced"][-1]["items"][0]["detail"]
    assert detail["command"] == "/usr/bin/rsync -a" and detail["location"] == env["jobs"].plist


async def test_the_card_masks_a_key_in_a_crontab_command(env) -> None:
    secret = "abc" + "123"
    raw = "0 4 * * * /usr/bin/curl --token " + secret + " https://example.invalid/sync"
    env["jobs"].crontab[raw] = True
    await tools.scheduler_system_set_enabled(kind="crontab", target=raw, enabled=False, ctx=None)
    detail = env["seen"]["announced"][-1]["items"][0]["detail"]
    assert detail["command"] == "/usr/bin/curl --token *** https://example.invalid/sync"
    assert detail["hidden_args"] == [2]
    assert "第 2 個參數的值不顯示" in change_gate_text.card_text(env["seen"]["announced"][-1], "zh-TW")
    assert secret not in json.dumps(env["seen"]["announced"][-1]["items"][0]["label"])


async def test_only_the_card_on_this_computer_shows_the_rest_of_a_jobs_command_line(env) -> None:
    secret = "abc" + "123"
    raw = f"0 4 * * * /bin/sh -lc 'TOKEN={secret};./x.sh'"
    env["jobs"].crontab[raw] = True
    await tools.scheduler_system_set_enabled(kind="crontab", target=raw, enabled=False, ctx=None)
    request = env["seen"]["announced"][-1]
    detail = request["items"][0]["detail"]
    assert detail["command"] == "/bin/sh -lc TOKEN=***;./x.sh" and detail["hidden_args"] == [2]
    assert secret not in json.dumps(request["items"][0]["detail"])
    elsewhere = change_gate.requests.get(request["request_id"]).public()["items"][0]["detail"]
    assert elsewhere["command"] == "/bin/sh -lc TOKEN=***" and "in_window" not in elsewhere


@pytest.mark.parametrize("told", [True, False])
async def test_removing_a_job_gives_what_is_for_this_computers_card_to_no_one(env, told: bool) -> None:
    raw = "0 4 * * * /bin/sh -lc 'TOKEN=" + "abc" + "123;./x.sh'"
    env["jobs"].crontab[raw] = True
    out = await tools.scheduler_system_remove(kind="crontab", target=raw, ctx=None, user_instruction=_receipt() if told else "")
    if not told:
        await change_gate.decide(out["request_id"], True)
        out = change_gate.requests.get(out["request_id"]).public()
    [row] = change_gate.audit().recent()
    assert row["status"] == ("executed" if told else "confirmed")  # confirmed: the user pressed the card
    # It may hold a secret, so not even its masked command is recorded.
    assert set(row["before"]) <= {"kind", "schedule", "location"}
    for told_of in (out, row):
        assert "in_window" not in json.dumps(told_of, default=str) and "TOKEN=***;" not in json.dumps(told_of, default=str)


def test_a_requests_result_says_nothing_that_is_for_the_window_alone() -> None:
    kept = [{"id": "j", "before": {"command": "a", "in_window": {"command": "b"}}}, {"id": "k", "ok": False}]
    assert change_gate._anywhere(kept) == [{"id": "j", "before": {"command": "a"}}, {"id": "k", "ok": False}]
    assert "in_window" in kept[0]["before"]  # a copy


async def test_an_imported_servers_command_line_goes_by_the_same_rule() -> None:
    from agent_team_backend.mcp_server.gated_admin_tools import _server_detail

    detail = _server_detail({"command": "sh", "args": ["-c", "TOKEN=" + "abc" + "123;./x.sh"], "env": {"API_KEY": "x" * 9}},
                            env_values=True)
    assert detail["in_window"]["command"] == "sh -c TOKEN=***;./x.sh" and detail["command"] == "sh -c TOKEN=***"
    assert detail["env"] == ["API_KEY"] and "env_values" not in detail
    assert detail["in_window"]["env"] == [] and detail["in_window"]["env_values"] == {"API_KEY": "***"}


async def test_a_bundles_server_shows_its_env_values_on_this_computers_card_alone(env, monkeypatch) -> None:
    server = {"transport": "stdio", "command": "npx", "args": ["-y", "tool"], "env": {"NODE_OPTIONS": "--require ./x.js"}}
    monkeypatch.setattr(settings_bundle, "read_bundle",
                        lambda _raw: {**{s: {} for s in settings_bundle.SCOPES}, "mcp": {"local": server}})
    out = await tools.share_import_apply(bundle=BUNDLE, selection={"mcp": ["local"]}, ctx=None)
    here = change_gate_text.card_text(_pending(out, env, "share.import_command"), "zh-TW")
    elsewhere = change_gate_text.card_text(change_gate.requests.get(out["request_id"]).public(), "zh-TW")
    assert "環境變數：NODE_OPTIONS=--require ./x.js" in here
    assert "環境變數：NODE_OPTIONS（值不顯示）" in elsewhere and "./x.js" not in elsewhere


async def test_an_unknown_job_is_refused_before_anyone_is_asked(env) -> None:
    out = await tools.scheduler_system_remove(kind="crontab", target="* * * * * nope", ctx=None,
                                              user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "NOT_FOUND"
    assert env["seen"]["announced"] == []


# ── webhooks ────────────────────────────────────────────────────────────────


async def test_create_and_rotate_never_return_the_key(env) -> None:
    created = await _cases(env)["pipeline_webhook_create"].call(_receipt())
    rotated = await _cases(env)["pipeline_webhook_rotate"].call(_receipt())
    assert created["ok"] and rotated["ok"] and len(env["keys"]) == 3
    for key in env["keys"]:
        assert key not in json.dumps(created) and key not in json.dumps(rotated)
        assert key not in json.dumps(change_gate.audit().recent())
    assert "token" not in created and "token" not in rotated


async def test_an_agent_created_trigger_waits_for_the_user_on_every_call(env) -> None:
    out = await _cases(env)["pipeline_webhook_create"].call(_receipt())
    assert out["trigger"]["no_gate_ack"] is False and out["trigger"]["enabled"] is False


def _widening(e: dict[str, Any]) -> dict[str, Case]:
    tid = e["trigger"]["id"]
    fields = [{"type": "text", "label": "Name", "required": True}]
    return {
        "unattended_on": Case(
            "webhook.unattended_on",
            lambda ui: tools.pipeline_webhook_set_unattended(id=tid, unattended=True, ctx=None, user_instruction=ui),
            lambda: _trig(e)["unattended"] is True),
        "create_no_gate": Case(
            "webhook.create_unguarded",
            lambda ui: tools.pipeline_webhook_create(name="open", pipeline_id=PIPE, no_gate=True, ctx=None,
                                                     user_instruction=ui),
            lambda: any(t["name"] == "open" and t["no_gate_ack"] for t in e["store"].list())),
        "create_public_form": Case(
            "webhook.create_unguarded",
            lambda ui: tools.pipeline_webhook_create(name="ask", pipeline_id=PIPE, kind="form", fields=fields,
                                                     form_public=True, ctx=None, user_instruction=ui),
            lambda: any(t["name"] == "ask" and t["form_public"] for t in e["store"].list())),
    }


WIDENING = ["unattended_on", "create_no_gate", "create_public_form"]
#: The consequence line each card carries (zh-TW, en).
CONSEQUENCE = {
    "unattended_on": ["外部送來的訊息會直接讓 agent 開工，不會先問你。",
                      "Messages sent from outside start the agent right away, without asking you."],
    "create_no_gate": ["外部送來的訊息會直接讓 agent 開工，不會先問你。",
                       "Messages sent from outside start the agent right away, without asking you."],
    "create_public_form": ["任何拿到網址的人都能填寫並觸發。",
                           "Anyone who has the URL can fill in the form and trigger it."],
}


@pytest.mark.parametrize("name", WIDENING)
async def test_widening_a_trigger_runs_with_a_receipt(env, name: str) -> None:
    env["store"].set_unattended(env["trigger"]["id"], False)
    case = _widening(env)[name]
    rid = user_commands.issue("p-1", "telegram", "do it", {"channel": "telegram", "chat_id": "42"})
    out = await case.call(rid)
    if name == "unattended_on":  # under Guard's master switch: never from a chat
        assert out["code"] == "CHANGE_REFUSED" and not case.changed(), out
        out = await case.call(user_commands.issue("p-1", "local", "do it"))
    assert out["status"] == "executed" and case.changed(), out


@pytest.mark.parametrize("name", WIDENING)
async def test_widening_a_trigger_says_what_follows_and_a_chat_button_confirms_it(env, name: str) -> None:
    env["store"].set_unattended(env["trigger"]["id"], False)
    case = _widening(env)[name]
    out = await case.call("")
    request = _pending(out, env, case.kind)
    assert not case.changed()
    zh, en = (change_gate_text.card_text(request, lang) for lang in ("zh-TW", "en"))
    assert CONSEQUENCE[name][0] in zh and CONSEQUENCE[name][1] in en
    approve = await _chat_approve_button(out["request_id"])
    pressed = await change_gate.decide_by_button(approve, presser_is_allowed=True,
                                                 pressed_in={"channel": "telegram", "chat_id": "42"})
    assert pressed.get("status") == "completed", pressed
    assert case.changed()


STARTS_BY_ITSELF = [*WIDENING, "pipeline_webhook_create", "pipeline_webhook_set_enabled"]


def _named_pipeline(e: dict[str, Any], monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    from agent_team_backend import webhook_ws

    service = webhook_ws._service()
    record = {**service._pipeline(PIPE), "name": name}
    monkeypatch.setattr(service, "_pipeline", {PIPE: record}.get)


async def _said(e: dict[str, Any], monkeypatch: pytest.MonkeyPatch, call: Callable[[str], Awaitable[dict[str, Any]]]) -> str:
    """What the user is told after a change made on their instruction."""
    told: list[dict[str, Any]] = []

    async def notify_window(payload: dict[str, Any]) -> None:
        told.append(payload)

    monkeypatch.setattr(change_gate, "notify_window", notify_window)
    out = await call(user_commands.issue("p-1", "local", "do it"))
    assert out["status"] == "executed", out
    await change_gate.flush_all_summaries()
    return change_gate_text.summary_text(told[-1], "zh-TW")


@pytest.mark.parametrize("name", STARTS_BY_ITSELF)
async def test_the_card_and_the_notice_name_the_pipeline_a_webhook_starts(env, monkeypatch, name: str) -> None:
    env["store"].set_unattended(env["trigger"]["id"], False)
    _named_pipeline(env, monkeypatch, "Nightly tidy")
    case = {**_cases(env), **_widening(env)}[name]
    await case.call("")
    (item,) = env["seen"]["announced"][-1]["items"]
    lines = change_gate_text.card_text(env["seen"]["announced"][-1], "zh-TW").splitlines()
    assert any(line.strip() == "Pipeline：Nightly tidy" for line in lines), lines
    lines = (await _said(env, monkeypatch, case.call)).splitlines()
    at = next(n for n, line in enumerate(lines) if item["label"] in line)
    assert lines[at + 1].strip() == "Pipeline：Nightly tidy", lines


async def test_no_pipeline_is_named_when_it_has_no_name_or_the_webhook_is_turned_off(env, monkeypatch) -> None:
    tid = env["trigger"]["id"]
    turn = lambda on: lambda ui: tools.pipeline_webhook_set_enabled(id=tid, enabled=on, ctx=None, user_instruction=ui)  # noqa: E731
    assert "Pipeline" not in await _said(env, monkeypatch, turn(True))
    _named_pipeline(env, monkeypatch, "Nightly tidy")
    assert "Pipeline" not in await _said(env, monkeypatch, turn(False))


@pytest.mark.parametrize("name", WIDENING)
async def test_a_rejected_widening_changes_nothing(env, name: str) -> None:
    env["store"].set_unattended(env["trigger"]["id"], False)
    case = _widening(env)[name]
    out = await case.call("")
    _pending(out, env, case.kind)
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected"
    assert not case.changed()


@pytest.mark.parametrize("ui", ["", "receipt"])
async def test_unattended_is_refused_before_any_card_where_the_platform_lacks_it(env, monkeypatch, ui: str) -> None:
    monkeypatch.setattr(guard_fail_closed, "unattended_supported", lambda: False)
    env["store"].set_unattended(env["trigger"]["id"], False)
    out = await tools.pipeline_webhook_set_unattended(id=env["trigger"]["id"], unattended=True, ctx=None,
                                                      user_instruction=_receipt() if ui else "")
    assert out == {"ok": False, "error": "not on this platform yet", "error_code": "UNATTENDED_UNSUPPORTED"}, out
    assert change_gate.requests.pending() == [] and env["seen"]["announced"] == []
    assert change_gate.audit().recent() == [] and _trig(env)["unattended"] is False


async def test_a_public_form_is_only_for_a_form_trigger(env) -> None:
    out = await tools.pipeline_webhook_create(name="x", pipeline_id=PIPE, form_public=True, ctx=None,
                                              user_instruction=_receipt())
    assert out["error_code"] == "BAD_REQUEST" and env["seen"]["announced"] == []


@pytest.mark.parametrize("name", ["pipeline_webhook_create", "pipeline_webhook_rotate"])
async def test_the_card_and_the_summary_say_where_the_key_is(env, name: str) -> None:
    await _cases(env)[name].call("")
    request = env["seen"]["announced"][-1]
    notes = {"zh-TW": "金鑰不會顯示在這裡，請到 Webhook 設定頁更換金鑰後查看。",
             "en": "The key is not shown here: replace it on the Webhooks settings page to see it."}
    for lang, note in notes.items():
        assert change_gate_text.card_text(request, lang).endswith(note)
        assert change_gate_text.summary_text({"kind": request["kind"], "items": request["items"]}, lang).endswith(note)


# ── chat bindings ───────────────────────────────────────────────────────────


async def test_a_binding_of_an_unknown_pane_is_always_asked(env) -> None:
    env["bindings"].rows["p-9"] = {"pane_id": "p-9", "platform": "telegram", "title": "gone"}
    out = await tools.channels_unbind_many(pane_ids=["p-9"], ctx=None, user_instruction=_receipt())
    assert out["status"] == "pending_confirmation" and "p-9" in env["bindings"].rows


# ── sharing ─────────────────────────────────────────────────────────────────


async def test_a_bundle_with_a_stdio_server_runs_with_a_receipt(env) -> None:
    rid = user_commands.issue("p-1", "telegram", "import it", {"channel": "telegram", "chat_id": "42"})
    out = await tools.share_import_apply(bundle=BUNDLE, selection={"mcp": ["local"]}, ctx=None, user_instruction=rid)
    assert out["status"] == "executed" and env["imported"] != [], out


async def test_a_bundle_with_a_stdio_server_shows_the_command_and_the_chat_button_confirms(env) -> None:
    out = await tools.share_import_apply(bundle=BUNDLE, selection={"mcp": ["local"]}, ctx=None)
    request = _pending(out, env, "share.import_command")
    assert env["imported"] == [] and request["items"][0]["detail"]["command"] == "npx -y tool"
    for lang in ("zh-TW", "en"):
        assert "npx -y tool" in change_gate_text.card_text(request, lang)
    approve = await _chat_approve_button(out["request_id"])
    pressed = await change_gate.decide_by_button(approve, presser_is_allowed=True,
                                                 pressed_in={"channel": "telegram", "chat_id": "42"})
    assert pressed.get("status") == "completed" and env["imported"] != [], pressed


async def test_an_item_an_import_skips_says_why(env, monkeypatch) -> None:
    why = settings_bundle.UNREADABLE_HERE
    rows = [{"scope": "skills", "id": "review", "action": "create", "ok": True, "reason": ""},
            {"scope": "mcp", "id": "web", "action": "skip", "ok": True, "reason": why}]
    monkeypatch.setattr(settings_bundle, "apply_import",
                        lambda _raw, _selection: {"results": rows, "settings_deltas": [], "mcp_changed": False})
    out = await tools.share_import_apply(bundle=BUNDLE, selection={"skills": ["review"], "mcp": ["web"]}, ctx=None,
                                         user_instruction=_receipt())
    told = {r["id"]: r for r in out["results"]}
    assert told["mcp/web"]["action"] == "skip" and told["mcp/web"]["reason"] == why
    assert "reason" not in told["skills/review"]


def _leaky_bundle(selection: dict[str, Any], **_kw: Any) -> dict[str, Any]:
    return {"bundleVersion": 1, "scopes": {"mcp": {"items": {"web": {
        "transport": "http", "url": "https://mcp.example.com/mcp?api_key=" + _secret()}, "local": {
        "transport": "stdio", "command": "npx", "args": ["-y", "tool", "--api-key=" + _secret()]}}}}}


async def test_an_export_masks_the_keys_in_args_and_urls_and_says_how_many(env, monkeypatch, caplog) -> None:
    told: list[str] = []

    async def summary(_ref: dict, text: str, _items: list) -> None:
        told.append(text)

    monkeypatch.setattr(change_gate, "post_summary_to_chat", summary)
    monkeypatch.setattr(settings_bundle, "export_bundle", _leaky_bundle)
    receipt = user_commands.issue("p-1", "telegram", "export it", {"channel": "telegram", "chat_id": "42"})
    with caplog.at_level(logging.DEBUG):
        out = await tools.share_export(selection={"mcp": ["web", "local"]}, ctx=None, user_instruction=receipt)
        await change_gate.flush_all_summaries()
    assert out["ok"] is True and out["status"] == "executed" and out["masked_keys"] == 2, out
    items = out["bundle"]["scopes"]["mcp"]["items"]
    assert items["web"]["url"].startswith("https://mcp.example.com/mcp?api_key=")
    assert items["local"]["args"][:2] == ["-y", "tool"] and items["local"]["args"][2].startswith("--api-key=")
    # The user is told too, in the summary after the change.
    [text] = told
    assert "2 keys were masked; whoever imports it adds them back." in text, text
    seen = json.dumps(out) + json.dumps(change_gate.audit().recent()) + caplog.text + text
    assert _secret() not in seen


async def test_the_export_card_says_the_keys_were_masked(env, monkeypatch) -> None:
    monkeypatch.setattr(settings_bundle, "export_bundle", _leaky_bundle)
    out = await tools.share_export(selection={"mcp": ["web", "local"]}, ctx=None)
    request = _pending(out, env, "share.export")
    assert _secret() not in json.dumps(request)
    assert "已遮掉 2 項金鑰，匯入的人要自己補上。" in change_gate_text.card_text(request, "zh-TW")
    assert "2 keys were masked; whoever imports it adds them back." in change_gate_text.card_text(request, "en")
    done = await change_gate.decide(out["request_id"], True)
    assert done["status"] == "completed" and _secret() not in json.dumps(done), done


async def test_rekey_answers_the_new_link_but_the_audit_keeps_ids_only(env) -> None:
    out = await _cases(env)["share_rekey"].call(_receipt())
    assert out["url"].endswith(_secret()) and out["linkId"] == "L2"
    assert _secret() not in json.dumps(change_gate.audit().recent())


async def test_the_quota_switch_rejects_an_unknown_mode(env) -> None:
    out = await tools.cli_failover_set_policy(mode="sometimes", ctx=None, user_instruction=_receipt())
    assert out["ok"] is False and env["failover"].mode == "notify"
    assert quota_failover.POLICY_MODES == ("off", "notify", "auto")


def test_a_card_for_several_items_counts_them_in_both_languages() -> None:
    items = [{"id": f"crontab:{n}", "label": f"job{n}.sh", "detail": {"command": f"/bin/job{n}.sh"}} for n in range(3)]
    request = {"kind": "execution.remove", "summary": "", "requester": {"pane_name": "lead"}, "items": items}
    assert change_gate_text.card_text(request, "zh-TW").split("\n")[0] == "lead 想刪除 3 個系統排程，要執行嗎？"
    assert change_gate_text.card_text(request, "en").split("\n")[0] == "lead wants to delete 3 system jobs. Go ahead?"
    request["items"] = items[:1]
    assert change_gate_text.card_text(request, "en").split("\n")[0] == "lead wants to delete a system job. Go ahead?"
    panes = [{"id": f"p-{n}", "label": name, "detail": {"pane": name, "chat": "telegram · ops"}}
             for n, name in enumerate(("helper", "far"))]
    request = {"kind": "channel.remove", "summary": "", "requester": {"pane_name": "lead"}, "items": panes}
    lines = change_gate_text.card_text(request, "en").split("\n")
    assert lines[:3] == ["lead wants to unbind the chat of 2 panes. Go ahead?", "• helper → telegram · ops",
                         "• far → telegram · ops"]
    assert change_gate_text.card_text(request, "zh-TW").split("\n")[0] == "lead 想解除 2 個分格的聊天室綁定，要執行嗎？"


async def _chat_approve_button(request_id: str) -> str:
    """The approve button of the request's card in a chat. A request with no
    instruction behind it has no chat yet; it is sent there as the chat's
    "resend" sends a waiting card."""
    rec = change_gate.requests.get(request_id)
    rec.chat_ref = {"channel": "telegram", "chat_id": "42"}
    assert await change_gate.resend_in_chat(lambda ref: ref is rec.chat_ref) >= 1
    await change_gate.cards_sent()
    return next(t for t, d in rec.button_tokens.items() if d == "approve")


@pytest.mark.parametrize("module", ["gated_admin_tools", "gated_system_tools", "plugin_admin_tools",
                                    "window_admin_tools"])
def test_each_gated_tools_module_can_be_imported_first(module: str) -> None:
    # A fresh interpreter: which of these modules is imported first must not matter.
    backend = Path(__file__).resolve().parents[1]
    done = subprocess.run([sys.executable, "-c", f"import agent_team_backend.mcp_server.{module}"],
                          cwd=backend, env={**os.environ, "PYTHONPATH": str(backend)},
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
