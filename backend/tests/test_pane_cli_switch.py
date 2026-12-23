"""Switching a pane to another CLI in place (pane_cli_switch): the handoff is
written before the window restarts the pane, and a commander follows."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import cli_handoff, commander_service, commander_swap, pane_cli_switch
from agent_team_backend.cli_handoff import HandoffSources
from agent_team_backend.mcp_server import server as core

from .commander_fakes import World, service

LABELS = {"claude": "Claude Code", "codex": "Codex", "terminal": "Terminal"}


def _pane(pane_id: str = "p1", agent_key: str = "claude", name: str = "Lead") -> SimpleNamespace:
    return SimpleNamespace(pane_id=pane_id, name=name, workspace_path="/ws", agent_key=agent_key,
                           qualified_name=f"ws/{name}")


class Window:
    """ui.pane.setCli and ui.pane.getStatus as the window answers them."""

    def __init__(self, result: dict[str, Any] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.result = result if result is not None else {"ok": True, "paneId": "p2"}
        self.status: dict[str, Any] | None = {"status": "idle"}

    async def __call__(self, workspace: str, kind: str, **kw: Any) -> dict[str, Any]:
        if kw.get("action") == "ui.pane.getStatus":
            return {"ok": self.status is not None, "result": self.status}
        self.calls.append({"workspace": workspace, "kind": kind, **kw})
        return {"ok": True, "result": self.result}


@pytest.fixture
def env(tmp_path, monkeypatch):
    svc = service(tmp_path, World())
    commander_service.configure(svc)
    window = Window()
    gathered: list[dict[str, Any]] = []

    async def gather(**kw: Any) -> HandoffSources:
        gathered.append(kw)
        return HandoffSources(name=kw["name"], old_label=kw["old_label"], new_label=kw["new_label"],
                              turns=[{"prompt": "ship it", "reply": "done", "started_at": "", "ended_at": ""}],
                              note=kw["note"])

    monkeypatch.setattr(commander_swap, "_vendor_labels", lambda: {k: v for k, v in LABELS.items() if k != "terminal"})
    monkeypatch.setattr(cli_handoff, "gather", gather)
    real_write = cli_handoff.write_full
    monkeypatch.setattr(cli_handoff, "write_full", lambda src, pid: real_write(src, pid, root=tmp_path))
    monkeypatch.setattr(core, "_ui_request", window)
    audits: list[dict[str, Any]] = []
    monkeypatch.setattr(pane_cli_switch, "_audit", lambda pane, who, agent_key, **k: audits.append(k))
    missing: set[str] = set()
    monkeypatch.setattr(commander_swap, "_missing_clis", lambda: missing)
    monkeypatch.setattr(pane_cli_switch, "_account_ok", lambda agent, acct: acct == "acct-codex")
    monkeypatch.setattr(pane_cli_switch, "NOTE_SETTLE_S", 0)
    asked: list[dict[str, Any]] = []
    answer = {"value": {"ok": True, "source": "timeout", "reason": "never_started"}}

    async def send_and_wait(to, text, ctx, timeout_s=60.0, pane_id="", reply_to=""):
        asked.append({"to": to, "text": text, "timeout_s": timeout_s, "pane_id": pane_id})
        return answer["value"]

    monkeypatch.setattr(core, "cli_send_and_wait", send_and_wait)
    withdrawn: list[str] = []

    async def cancel(msg_key, ctx):
        withdrawn.append(msg_key)
        return {"ok": True, "msg_key": msg_key, "status": "cancelled"}

    monkeypatch.setattr(core, "cli_cancel_message", cancel)
    yield SimpleNamespace(svc=svc, window=window, gathered=gathered, tmp=tmp_path, asked=asked, answer=answer,
                          withdrawn=withdrawn, audits=audits, missing=missing)
    commander_service.configure(None)


def _switch(pane, agent_key, **kw):
    return asyncio.run(pane_cli_switch.switch_pane_cli(pane, agent_key, caller=object(), who="me",
                                                       source="agent", **kw))


@pytest.mark.parametrize("pane,agent,account,code", [
    (_pane(agent_key="terminal"), "codex", "", "not-agent-pane"),
    (_pane(), "nope", "", "unknown-cli"),
    (_pane(), "claude", "", "same-cli"),
    (_pane(), "codex", "acct-other", "unknown-account"),
])
def test_refusals_change_nothing(env, pane, agent, account, code):
    out = _switch(pane, agent, account_id=account)
    assert out["ok"] is False and out["error_code"] == code
    assert env.window.calls == [] and env.gathered == []
    assert env.audits == [{"source": "agent", "refused": code}]


def test_a_cli_that_is_not_installed_is_refused_before_anything_stops(env):
    env.missing.add("codex")
    out = _switch(_pane(), "codex")
    assert out["ok"] is False and out["error_code"] == "cli-not-installed"
    assert env.window.calls == [] and env.gathered == []


def test_switch_writes_the_handoff_then_asks_the_window(env):
    out = _switch(_pane(), "codex", account_id="acct-codex")
    assert out["ok"] is True and out["pane_id"] == "p2" and out["agent_key"] == "codex"
    assert "commander" not in out
    call = env.window.calls[0]
    assert call["action"] == "ui.pane.setCli" and call["route_pane_id"] == "p1"
    args = call["args"]
    assert args["paneId"] == "p1" and args["agentKey"] == "codex" and args["profileId"] == "acct-codex"
    assert "Claude Code to Codex" in args["kickoff"] and "ship it" in args["kickoff"]
    assert args["kickoff"].endswith(out["handoff_path"])
    assert len(args["kickoff"]) <= cli_handoff.KICKOFF_BUDGET
    assert env.gathered[0]["pane_id"] == "p1" and env.gathered[0]["commander_id"] == ""


def test_a_commander_carries_its_identity_and_follows_the_new_cli(env):
    svc = env.svc
    c = svc.store.create(name="Lead", duty="Run the release.", workspaces=["/ws"], agent_key="claude",
                         model="opus")
    svc.store.attach_body(c.id, pane_id="p1", workspace="/ws", agent_key="claude")
    out = _switch(_pane(), "codex")
    assert out["ok"] is True and out["commander"] == c.id
    kickoff = env.window.calls[0]["args"]["kickoff"]
    assert 'You are the commander "Lead"' in kickoff and "Run the release." in kickoff
    assert "a summary of the previous conversation follows" in kickoff
    assert kickoff.index("Run the release.") < kickoff.index("ship it")
    after = svc.store.get(c.id)
    assert (after.agent_key, after.model) == ("codex", "")
    body = svc.store.current_body(c.id)
    assert (body.pane_id, body.agent_key) == ("p2", "codex")
    assert env.gathered[0]["commander_id"] == c.id


def test_a_refused_restart_is_reported_and_the_commander_stays(env):
    svc = env.svc
    c = svc.store.create(name="Lead", workspaces=["/ws"], agent_key="claude")
    svc.store.attach_body(c.id, pane_id="p1", workspace="/ws", agent_key="claude")
    env.window.result = {"ok": False, "error_code": "switch-spawn-failed", "error": "x", "restored": True}
    out = _switch(_pane(), "codex")
    assert out == {"ok": False, "error": "x", "error_code": "switch-spawn-failed", "target": "ws/Lead",
                   "restored": True}
    assert svc.store.get(c.id).agent_key == "claude"
    assert svc.store.current_body(c.id).pane_id == "p1"


@pytest.mark.parametrize("reply", [
    {"ok": False, "error_code": "pane-busy", "error": "busy"},
    {"ok": False, "error_code": "switch-spawn-failed", "error": "x", "restored": True},
])
def test_a_handoff_no_cli_will_read_is_removed(env, reply):
    env.window.result = reply
    _switch(_pane(), "codex")
    assert list((env.tmp / cli_handoff.HANDOFF_DIR).glob("*.md")) == []
    assert env.audits[-1]["refused"] == reply["error_code"]


def test_one_switch_per_pane_at_a_time(env):
    pane_cli_switch._IN_FLIGHT.add("p1")
    try:
        out = _switch(_pane(), "codex")
    finally:
        pane_cli_switch._IN_FLIGHT.discard("p1")
    assert out["error_code"] == "switch-in-progress"


NOTE = "Task: release report. Done: sections 1-3. Next: the PDF. Owe AWS指揮 a reply on the deploy."


def _done(text: str) -> dict[str, Any]:
    return {"ok": True, "source": "turn_complete", "idle": True, "last_activity": {"text": text}}


def test_the_old_cli_is_asked_first_and_its_note_leads_the_kickoff(env):
    env.answer["value"] = _done(NOTE)
    out = _switch(_pane(), "codex")
    assert out["ok"] is True and out["note"] == "written"
    ask = env.asked[0]
    assert ask["pane_id"] == "p1" and ask["timeout_s"] == pane_cli_switch.NOTE_TIMEOUT_S
    assert "switch this pane to Codex" in ask["text"] and "credential" in ask["text"]
    assert env.gathered[0]["note"] == NOTE
    kickoff = env.window.calls[0]["args"]["kickoff"]
    assert kickoff.index("Next: the PDF") < kickoff.index("ship it")


@pytest.mark.parametrize("status,answer,why", [
    ({"status": "idle", "usageLimitUntil": 9_999_999_999_999}, None, "quota"),
    ({"status": "idle", "loginExpired": True}, None, "login"),
    ({"status": "running"}, None, "busy"),
    (None, None, "unreachable"),
    ({"status": "idle"}, {"ok": True, "source": "timeout", "reason": "never_started"}, "timeout"),
    ({"status": "idle"}, {"ok": True, "source": "not_delivered", "delivery_status": "queued"}, "timeout"),
    ({"status": "idle"}, _done("OK."), "no-text"),
])
def test_without_a_note_the_switch_goes_on_with_navides_summary(env, status, answer, why):
    env.window.status = status
    if answer is not None:
        env.answer["value"] = answer
    out = _switch(_pane(), "codex")
    assert out["ok"] is True and out["note"] == why
    assert env.gathered[0]["note"] == ""
    assert (env.asked != []) == (answer is not None)
    assert "ship it" in env.window.calls[0]["args"]["kickoff"]


def test_a_past_usage_limit_does_not_stop_the_ask(env):
    env.window.status = {"status": "idle", "usageLimitUntil": 1000}
    env.answer["value"] = _done(NOTE)
    assert _switch(_pane(), "codex")["note"] == "written"


def test_ask_old_false_skips_the_question(env):
    out = _switch(_pane(), "codex", ask_old=False)
    assert out["note"] == "skipped" and env.asked == []


def test_the_request_itself_is_not_repeated_in_the_handoff(env, monkeypatch):
    env.answer["value"] = _done(NOTE)
    asked = pane_cli_switch.NOTE_PROMPT.format(new_label="Codex")

    async def gather(**kw: Any) -> HandoffSources:
        return HandoffSources(
            name=kw["name"], old_label=kw["old_label"], new_label=kw["new_label"], note=kw["note"],
            turns=[{"prompt": "ship it", "reply": "done"}, {"prompt": f"[from host]\n{asked}", "reply": NOTE}],
            incoming=[{"sender": "host", "status": "delivered", "content": asked, "created_at": 1}],
        )

    monkeypatch.setattr(cli_handoff, "gather", gather)
    kickoff = _switch(_pane(), "codex")["handoff_path"]
    body = open(kickoff, encoding="utf-8").read()
    assert body.count("Next: the PDF") == 1
    assert "about to switch this pane" not in body


def test_an_unanswered_request_is_left_out_too(env, monkeypatch):
    # 2026-12-09 dev web run: the old CLI never answered, and the request
    # showed up in the handoff as terminal output and as an unanswered message.
    env.answer["value"] = _done("OK.")
    asked = pane_cli_switch.NOTE_PROMPT.format(new_label="Codex")
    tail = ("fake claude ready\nworked on the PDF\n" + "─" * 28 + "\n[→ AGENT-MSG @ 02:42:50]\n" + "─" * 28
            + "\n[Navide MSG] from: a host client\n" + asked + "\n[claude] got: " + asked)

    async def gather(**kw: Any) -> HandoffSources:
        return HandoffSources(
            name=kw["name"], old_label=kw["old_label"], new_label=kw["new_label"], note=kw["note"], pty_tail=tail,
            incoming=[{"sender": "host", "status": "queued", "content": asked, "created_at": 1},
                      {"sender": "AWS指揮", "status": "delivered", "content": "deploy done?", "created_at": 2}],
        )

    monkeypatch.setattr(cli_handoff, "gather", gather)
    out = _switch(_pane(), "codex")
    assert out["note"] == "no-text"
    body = open(out["handoff_path"], encoding="utf-8").read()
    assert "about to switch this pane" not in body and "AGENT-MSG" not in body
    assert "worked on the PDF" in body and "deploy done?" in body


def test_nothing_is_cut_when_nothing_was_asked(env, monkeypatch):
    env.window.status = {"status": "running"}
    tail = "line one\n" + pane_cli_switch._NOTE_MARK + "is only quoted here"

    async def gather(**kw: Any) -> HandoffSources:
        return HandoffSources(name=kw["name"], old_label=kw["old_label"], new_label=kw["new_label"],
                              note=kw["note"], pty_tail=tail)

    monkeypatch.setattr(cli_handoff, "gather", gather)
    out = _switch(_pane(), "codex")
    assert out["note"] == "busy"
    assert "is only quoted here" in open(out["handoff_path"], encoding="utf-8").read()


def test_a_request_that_never_went_in_is_withdrawn(env):
    # 2026-12-09 dev web run: the request sat queued behind a pane that had not
    # settled; left there, it would follow the queue to the new CLI.
    env.answer["value"] = {"ok": True, "source": "not_delivered", "delivery_status": "queued", "msg_key": "k-1"}
    out = _switch(_pane(), "codex")
    assert out["ok"] is True and out["note"] == "timeout"
    assert env.withdrawn == ["k-1"]


def test_a_request_typed_in_but_unconfirmed_is_kept_out_of_the_handoff(env, monkeypatch):
    # 2026-12-09 dev web run: typed into the old CLI, never confirmed; it was
    # not withdrawn (too late) and must not show up in the handoff either.
    env.answer["value"] = {"ok": True, "source": "not_delivered", "delivery_status": "unconfirmed", "msg_key": "k-2"}
    asked = pane_cli_switch.NOTE_PROMPT.format(new_label="Codex")

    async def gather(**kw: Any) -> HandoffSources:
        return HandoffSources(name=kw["name"], old_label=kw["old_label"], new_label=kw["new_label"],
                              note=kw["note"], pty_tail="earlier work\n[→ AGENT-MSG @ 03:15:20]\n" + asked)

    monkeypatch.setattr(cli_handoff, "gather", gather)
    out = _switch(_pane(), "codex")
    assert out["note"] == "timeout" and env.withdrawn == []
    body = open(out["handoff_path"], encoding="utf-8").read()
    assert "earlier work" in body and "about to switch this pane" not in body


@pytest.mark.parametrize("status", ["sent", "failed", "with-role"])
def test_the_answer_says_whether_the_handoff_went_in(env, status):
    env.window.result = {"ok": True, "paneId": "p2", "kickoffStatus": status}
    assert _switch(_pane(), "codex")["kickoff_status"] == status

