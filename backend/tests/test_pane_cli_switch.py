"""Switching a pane to another CLI in place (pane_cli_switch): the handoff is
written before the window restarts the pane, and a commander follows."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import (
    acp_vendors, agent_messaging, app, channels, cli_handoff, commander_service, commander_swap, pane_cli_switch,
)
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


@pytest.mark.parametrize("source,by_user", [("user", True), ("channel", True), ("agent", False)])
def test_the_window_is_told_when_the_user_asked_for_the_switch(env, source, by_user):
    asyncio.run(pane_cli_switch.switch_pane_cli(_pane(), "codex", caller=None, who="x", source=source))
    assert env.window.calls[0]["args"].get("byUser", False) is by_user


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


@pytest.mark.parametrize("text", [NOTE, "OK.", ""])
def test_the_window_is_asked_once_the_old_cli_has_been_quiet_for_a_while(env, monkeypatch, text):
    # 12-27: "OK." was no handoff, and the switch went on at once: the window
    # still counted the pane as busy and refused the switch the user had asked for.
    order: list[Any] = []

    async def sleep(seconds: float) -> None:
        order.append(seconds)

    monkeypatch.setattr(pane_cli_switch, "NOTE_SETTLE_S", 3.0)
    monkeypatch.setattr(pane_cli_switch, "asyncio", SimpleNamespace(**{**vars(asyncio), "sleep": sleep}))
    real = env.window.__call__

    async def window(*a: Any, **kw: Any) -> Any:
        order.append(kw.get("action"))
        return await real(*a, **kw)

    monkeypatch.setattr(core, "_ui_request", window)
    env.answer["value"] = _done(text)
    assert _switch(_pane(), "codex")["ok"] is True
    assert order == ["ui.pane.getStatus", 3.0, "ui.pane.setCli"]


class Turn:
    """The old CLI's turn, looked at again and again: cli_wait_idle on a clock of its own."""

    def __init__(self, monkeypatch, env, ends_after: float | None, text: str = NOTE) -> None:
        self.now, self.looks, self.ends_after = 0.0, [], ends_after
        env.window.status = {"status": "idle"}
        self.while_answering: dict[str, Any] = {"status": "running"}
        self.busy = {"ok": True, "source": "timeout", "reason": "busy", "idle": False,
                     "last_activity": {"text": "ab" * 40}}
        self.on_look = lambda: None

        async def first(*a: Any, **kw: Any) -> dict[str, Any]:
            env.asked.append(kw)
            env.window.status = self.while_answering
            return self.busy

        async def wait_idle(target: str, ctx: Any, timeout_s: float = 60.0, pane_id: str = "") -> dict[str, Any]:
            self.looks.append(timeout_s)
            self.now += timeout_s
            self.on_look()
            await asyncio.sleep(0)
            if self.ends_after is None or self.now < self.ends_after:
                return {k: v for k, v in self.busy.items() if k != "ok"}
            env.window.status = {"status": "idle"}
            return {"idle": True, "source": "turn_complete", "last_activity": {"text": text}}

        monkeypatch.setattr(core, "cli_send_and_wait", first)
        monkeypatch.setattr(core, "cli_wait_idle", wait_idle)
        monkeypatch.setattr(pane_cli_switch, "time", SimpleNamespace(monotonic=lambda: self.now, time=lambda: 0.0))


def test_an_answer_after_its_time_is_waited_for_and_used(env, monkeypatch):
    turn = Turn(monkeypatch, env, ends_after=60)
    out = _switch(_pane(), "codex")
    assert out["ok"] is True and out["note"] == "written"
    assert env.gathered[0]["note"] == NOTE and turn.now == 60


def test_one_still_answering_at_the_limit_is_left_to_the_window_and_may_be_switched_again(env, monkeypatch):
    turn = Turn(monkeypatch, env, ends_after=None)
    env.window.result = {"ok": False, "error_code": "pane-busy", "error": "the pane is not idle (mid-turn)", "hold": "mid-turn"}
    out = _switch(_pane(), "codex")
    assert out["ok"] is False and out["error_code"] == "pane-busy" and out["hold"] == "mid-turn" and out["still_writing"] is True
    assert turn.now == pane_cli_switch.NOTE_MORE_S == 90 and set(turn.looks) == {pane_cli_switch.NOTE_LOOK_S}
    # Nothing but the switch itself was asked of the window: no interrupt, and what is queued stays.
    assert [c["action"] for c in env.window.calls] == ["ui.pane.setCli"] and env.withdrawn == []
    assert env.gathered[0]["note"] == ""  # half an answer is none
    env.window.result = {"ok": True, "paneId": "p2"}
    env.window.status, turn.ends_after = {"status": "idle"}, 0
    assert _switch(_pane(), "codex")["note"] == "written"


@pytest.mark.parametrize("status", [
    {"status": "awaiting"}, {"status": "awaiting", "awaitingKind": "question"}, {"status": "exited"}, {},
    {"status": "running", "usageLimitUntil": 9_999_999_999_999}, {"status": "running", "loginExpired": True},
    {"status": "idle", "signInOnScreen": True}, {"status": "idle", "loginStep": True},
    {"status": "idle", "limitMenuOnScreen": True},
])
def test_one_that_waits_for_the_user_is_not_waited_for_longer(env, monkeypatch, status):
    turn = Turn(monkeypatch, env, ends_after=60)
    turn.while_answering = status
    assert _switch(_pane(), "codex")["note"] == "timeout" and turn.looks == []


@pytest.mark.parametrize("reason", ["awaiting", "unreachable", "never_started"])
def test_only_one_in_its_turn_is_waited_for_longer(env, monkeypatch, reason):
    turn = Turn(monkeypatch, env, ends_after=60)
    turn.busy["reason"] = reason
    assert _switch(_pane(), "codex")["note"] == "timeout" and turn.looks == []


def test_it_stops_waiting_once_the_old_cli_meets_its_limit(env, monkeypatch):
    turn = Turn(monkeypatch, env, ends_after=60)
    turn.on_look = lambda: turn.while_answering.update(usageLimitUntil=9_999_999_999_999)
    assert _switch(_pane(), "codex")["note"] == "timeout" and len(turn.looks) == 1


def test_the_user_can_call_it_off_while_the_old_cli_answers(env, monkeypatch):
    turn = Turn(monkeypatch, env, ends_after=None)
    said: list[bool] = []
    turn.on_look = lambda: said.append(pane_cli_switch.cancel("p1"))
    out = _switch(_pane(), "codex")
    assert out["ok"] is False and out["error_code"] == "switch-cancelled"
    assert said[0] is True and not any(said[1:])  # twice counts once
    assert env.window.calls == [] and env.gathered == []
    assert env.audits == [{"source": "agent", "refused": "switch-cancelled"}]
    assert pane_cli_switch.cancel("p1") is False
    turn.on_look, turn.ends_after = (lambda: None), 0
    assert _switch(_pane(), "codex")["ok"] is True


def test_it_is_too_late_to_call_it_off_once_the_window_was_asked(env, monkeypatch):
    env.answer["value"] = _done(NOTE)
    late: list[bool] = []
    inner = env.window

    async def window(*a: Any, **kw: Any) -> Any:
        if kw.get("action") == "ui.pane.setCli":
            late.append(pane_cli_switch.cancel("p1"))
        return await inner(*a, **kw)

    monkeypatch.setattr(core, "_ui_request", window)
    assert _switch(_pane(), "codex")["ok"] is True and late == [False]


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


@pytest.mark.parametrize("status", ["sent", "unverified", "waiting", "failed", "with-role"])
def test_the_answer_says_whether_the_handoff_went_in(env, status):
    env.window.result = {"ok": True, "paneId": "p2", "kickoffStatus": status}
    out = _switch(_pane(), "codex")
    assert out["kickoff_status"] == status
    # Still there for a handoff typed after the switch has answered.
    assert open(out["handoff_path"], encoding="utf-8").read()


# --- 0.2.60: a new CLI that has not taken the handoff yet --------------------------------


class Chats:
    def __init__(self) -> None:
        self.told: list[tuple[Any, ...]] = []
        self.waits: list[tuple[Any, ...]] = []

    async def notify_switch_stalled(self, *args: Any, **kw: Any) -> int:
        self.told.append(("stalled", *args, kw))
        return 1

    async def notify_switch_delivered(self, *args: Any) -> int:
        self.told.append(("delivered", *args))
        return 1

    async def notify_switch_unverified(self, *args: Any) -> int:
        self.told.append(("unverified", *args))
        return 1

    async def notify_switch_not_back(self, *args: Any, unsure: bool = False) -> int:
        self.told.append(("not-back-unsure" if unsure else "not-back", *args))
        return 1

    async def notify_cli_switch_failed(self, *args: Any, **kw: Any) -> int:
        self.told.append(("failed", *args, kw))
        return 1

    async def notify_switch_writing(self, *args: Any) -> int:
        self.told.append(("writing", *args))
        return 1

    async def switch_written(self, run: str, *, cancelled: bool = False) -> None:
        self.waits.append(("written", run, cancelled))

    async def switch_over(self, run: str, result: dict[str, Any]) -> None:
        self.waits.append(("over", run, result))

    def switch_heard(self, run: str) -> bool:
        return any(t[0] == "writing" and t[1] == run for t in self.told)


@pytest.fixture
def waiting(env, monkeypatch):
    """Pane p1 (Claude Code) was switched to Codex, as p2, whose handoff waits."""
    chats = Chats()
    monkeypatch.setattr(channels, "get_manager", lambda: chats)
    monkeypatch.setattr(agent_messaging, "former_ids", lambda pane_id: {"p3": ["p2", "p1"], "p2": ["p1"]}.get(pane_id, []))
    monkeypatch.setattr(pane_cli_switch, "_CAME_FROM", {})
    monkeypatch.setattr(pane_cli_switch, "_HEARD_WAITING", set())
    env.window.result = {"ok": True, "paneId": "p2", "kickoffStatus": "waiting"}
    out = asyncio.run(pane_cli_switch.switch_pane_cli(_pane(), "codex", caller=None, who="user", source="user"))
    assert out["kickoff_status"] == "waiting"
    env.window.calls.clear()
    env.gathered.clear()
    env.chats = chats
    return env


def _new(pane_id: str = "p2", agent_key: str = "codex") -> SimpleNamespace:
    pane = _pane(pane_id, agent_key)
    pane.spawned_by = ""
    return pane


def test_going_back_resumes_the_old_cli_without_a_handoff(waiting):
    waiting.window.result = {"ok": True, "paneId": "p3", "resumed": True}
    out = asyncio.run(pane_cli_switch.switch_pane_cli(_new(), "claude", caller=None, who="user", source="channel"))
    assert (out["ok"], out["pane_id"], out["resumed"]) == (True, "p3", True)
    # The stuck CLI is not asked for notes and nothing is handed over.
    assert waiting.gathered == []
    assert [c["args"] for c in waiting.window.calls] == [{"paneId": "p2", "agentKey": "claude", "back": True, "chatsTold": True}]
    assert pane_cli_switch._CAME_FROM == {}


def test_going_back_to_an_acp_only_cli(waiting, monkeypatch):
    monkeypatch.setattr(acp_vendors, "ACP_LAUNCHES", dict(acp_vendors.VERIFIED_LAUNCHES))
    switch = lambda pane: asyncio.run(pane_cli_switch.switch_pane_cli(pane, "gemini", caller=None, who="user", source="user"))  # noqa: E731
    # A pane that did not come from it: as unknown as ever.
    assert switch(_new())["error_code"] == "unknown-cli"
    assert waiting.window.calls == []

    pane_cli_switch._CAME_FROM["p2"] = "gemini"
    waiting.window.result = {"ok": True, "paneId": "p3", "resumed": True}
    assert switch(_new())["pane_id"] == "p3"
    assert [c["args"] for c in waiting.window.calls] == [{"paneId": "p2", "agentKey": "gemini", "back": True}]


def test_a_pane_that_ran_an_acp_only_cli_can_move_to_it_again_with_a_handoff(env, monkeypatch):
    monkeypatch.setattr(acp_vendors, "ACP_LAUNCHES", dict(acp_vendors.VERIFIED_LAUNCHES))
    monkeypatch.setattr(pane_cli_switch, "_CAME_FROM", {})
    monkeypatch.setattr(pane_cli_switch, "_RAN_ACP_ONLY", {})
    monkeypatch.setattr(agent_messaging, "former_ids", lambda _id: [])

    def switch(pane_id: str, on: str, to: str, new_id: str) -> dict[str, Any]:
        env.window.calls.clear()
        env.window.result = {"ok": True, "paneId": new_id, "kickoffStatus": "sent"}
        return asyncio.run(pane_cli_switch.switch_pane_cli(
            _new(pane_id, on), to, caller=None, who="user", source="user", ask_old=False))

    assert switch("p1", "gemini", "codex", "p2")["ok"]
    assert "acp" not in env.window.calls[0]["args"]
    assert switch("p2", "codex", "claude", "p3")["ok"]  # by way of another one too
    assert switch("p3", "claude", "gemini", "p4")["ok"]
    args = env.window.calls[0]["args"]
    assert args["acp"] is True and args["kickoff"] and "back" not in args
    # A pane that never ran it.
    assert switch("p9", "codex", "gemini", "p10")["error_code"] == "unknown-cli"
    assert env.window.calls == []


def test_another_cli_or_account_is_an_ordinary_switch(waiting):
    waiting.window.result = {"ok": True, "paneId": "p3"}
    asyncio.run(pane_cli_switch.switch_pane_cli(_new(), "claude", account_id="acct-codex", caller=None, who="user", source="user"))
    assert all("back" not in c["args"] for c in waiting.window.calls)


def test_no_way_back_any_more_falls_through_to_an_ordinary_switch(waiting):
    waiting.window.result = {"ok": False, "error": "nothing to take back", "error_code": "no-way-back"}
    out = asyncio.run(pane_cli_switch.switch_pane_cli(_new(), "claude", caller=None, who="user", source="user"))
    assert [c["args"].get("back", False) for c in waiting.window.calls] == [True, False]
    assert waiting.gathered and out["ok"] is False


@pytest.mark.parametrize("source", ["user", "channel"])
def test_a_way_back_that_left_the_new_cli_in_the_pane_says_so(waiting, source):
    waiting.window.result = {"ok": False, "error": "did not start", "error_code": "switch-spawn-failed", "restored": False, "handoffQueued": True}
    out = asyncio.run(pane_cli_switch.switch_pane_cli(_new(), "claude", caller=None, who="user", source=source))
    assert out["not_back"] == "asked"
    assert waiting.window.calls[0]["args"].get("chatsTold", False) is (source == "channel")


def test_a_way_back_that_failed_is_said(waiting):
    waiting.window.result = {"ok": False, "error": "did not start", "error_code": "switch-spawn-failed", "restored": False}
    out = asyncio.run(pane_cli_switch.switch_pane_cli(_new(), "claude", caller=None, who="user", source="user"))
    assert (out["error_code"], out["restored"]) == ("switch-spawn-failed", False)
    assert len(waiting.window.calls) == 1


@pytest.mark.parametrize("state,told", [
    ("stopped", ("stalled", "p2", "Lead", "/ws", "", {"screen": "Trust this folder?", "withheld": False, "approval": ""})),
    ("starting", ("stalled", "p2", "Lead", "/ws", "", {"screen": "", "withheld": False, "approval": ""})),
    ("unverified", ("unverified", "p2", "/ws", "", "Codex")),
    ("failed", ("failed", "p2", "kickoff-failed", {"restored": False, "current": "Codex", "workspace_path": "/ws", "parent_pane_id": ""})),
    ("not-back", ("not-back", "p2", "/ws", "", "Claude Code", "Codex")),
    ("not-back-unsure", ("not-back-unsure", "p2", "/ws", "", "Claude Code", "Codex")),
    ("sent", None),
])
def test_what_became_of_the_handoff_reaches_the_chats(waiting, state, told):
    asyncio.run(pane_cli_switch.handoff_state(_new(), state, screen="Trust this folder?", came_from="claude"))
    assert waiting.chats.told == ([told] if told else [])
    assert ("p2" in pane_cli_switch._CAME_FROM) is (state in ("stopped", "starting"))


@pytest.mark.parametrize("stuck", ["stopped", "starting"])
def test_chats_told_of_a_stuck_handoff_hear_once_when_it_is_in(waiting, stuck):
    for state in (stuck, "sent", "sent"):
        asyncio.run(pane_cli_switch.handoff_state(_new(), state))
    assert [told[0] for told in waiting.chats.told] == ["stalled", "delivered"]
    assert waiting.chats.told[1] == ("delivered", "p2", "/ws", "", "Codex")


def test_they_hear_it_too_when_the_pane_came_back_under_a_new_id_meanwhile(waiting):
    asyncio.run(pane_cli_switch.handoff_state(_new(), "starting"))
    asyncio.run(pane_cli_switch.handoff_state(_new("p3"), "waiting", came_from="claude"))
    asyncio.run(pane_cli_switch.handoff_state(_new("p3"), "sent"))
    assert [told[:2] for told in waiting.chats.told] == [("stalled", "p2"), ("delivered", "p3")]


@pytest.mark.parametrize("queued", [True, False])
def test_the_handoff_file_stays_only_while_a_cli_may_still_read_it(env, queued):
    env.window.result = {"ok": False, "error_code": "switch-spawn-failed", "error": "x", "restored": False,
                         **({"handoffQueued": True} if queued else {})}
    out = _switch(_pane(), "codex")
    assert out["ok"] is False and out.get("not_back") == ("itself" if queued else None)
    assert Path(env.window.calls[-1]["args"]["kickoff"].split()[-1]).exists() is queued


def test_a_handoff_that_may_be_in_already_is_said_so_and_its_file_stays(env, waiting):
    answer = {"ok": False, "error_code": "switch-spawn-failed", "error": "x", "restored": False,
              "handoffQueued": True, "handoffUnsure": True}
    env.window.result = answer
    out = _switch(_pane(), "codex")
    assert out["not_back"] == "itself" and out["handoff_unsure"] is True
    assert Path(env.window.calls[-1]["args"]["kickoff"].split()[-1]).exists()
    waiting.window.result = answer
    out = asyncio.run(pane_cli_switch.switch_pane_cli(_new(), "claude", caller=None, who="user", source="user"))
    assert out["not_back"] == "asked" and out["handoff_unsure"] is True


@pytest.mark.parametrize("source,told", [("channel", ["delivered"]), ("user", [])])
def test_only_a_chat_that_switched_a_role_pane_hears_that_the_handoff_is_in(waiting, source, told):
    waiting.window.result = {"ok": True, "paneId": "p2", "kickoffStatus": "with-role"}
    asyncio.run(pane_cli_switch.switch_pane_cli(_pane(), "codex", caller=None, who="user", source=source))
    asyncio.run(pane_cli_switch.handoff_state(_new(), "sent"))
    assert [t[0] for t in waiting.chats.told] == told


def test_a_role_panes_way_back_is_known_too(env, monkeypatch):
    # Its commander follows the pane back only from the id it was moved to.
    monkeypatch.setattr(pane_cli_switch, "_CAME_FROM", {})
    env.window.result = {"ok": True, "paneId": "p2", "kickoffStatus": "with-role"}
    asyncio.run(pane_cli_switch.switch_pane_cli(_pane(), "codex", caller=None, who="user", source="user"))
    assert pane_cli_switch._CAME_FROM == {"p2": "claude"}


def test_a_pane_back_after_a_restart_can_still_go_back(env, monkeypatch):
    monkeypatch.setattr(pane_cli_switch, "_CAME_FROM", {})  # a new backend knows of no switch
    asyncio.run(pane_cli_switch.handoff_state(_new("p5"), "waiting", came_from="claude"))
    env.window.result = {"ok": True, "paneId": "p6", "resumed": True}
    out = asyncio.run(pane_cli_switch.switch_pane_cli(_new("p5"), "claude", caller=None, who="user", source="user"))
    assert (out["ok"], out["resumed"], env.gathered) == (True, True, [])


def test_a_handoff_that_could_not_go_in_after_a_restart_is_said(waiting):
    asyncio.run(pane_cli_switch.handoff_state(_new("p3", "claude"), "undelivered"))
    assert waiting.chats.told == [("failed", "p3", "kickoff-failed", {"restored": True, "current": "Claude Code", "workspace_path": "/ws", "parent_pane_id": ""})]


def test_the_old_cli_coming_back_by_itself_is_said(waiting):
    asyncio.run(pane_cli_switch.handoff_state(_new("p3", "claude"), "restored"))
    assert waiting.chats.told == [("failed", "p3", "switch-spawn-failed", {"restored": True, "current": "Claude Code", "workspace_path": "/ws", "parent_pane_id": ""})]
    assert pane_cli_switch._CAME_FROM == {}


# --- the chats hear that a switch still waits for its old CLI -----------------------------


async def _seen_through(pane: Any, **kw: Any) -> dict[str, Any]:
    out = await pane_cli_switch.switch_pane_cli(pane, "codex", caller=None, who="user", source="user", **kw)
    # An earlier test's loop may have closed before its tasks left the set.
    while left := [t for t in pane_cli_switch._LEFT if not t.done()]:
        await asyncio.gather(*left, return_exceptions=True)
    return out


def test_a_long_wait_is_told_once_and_its_end_too(env, monkeypatch):
    chats = Chats()
    monkeypatch.setattr(channels, "get_manager", lambda: chats)
    monkeypatch.setattr(pane_cli_switch, "NOTE_TELL_S", 0)
    Turn(monkeypatch, env, ends_after=60)
    asking: list[bool] = []

    async def on_asking(now: bool) -> None:
        asking.append(now)

    out = asyncio.run(_seen_through(_pane(), on_asking=on_asking))
    assert out["ok"] is True and asking == [True, False]
    assert [t[0] for t in chats.told] == ["writing"] and chats.told[0][2] == "p1" and chats.told[0][-1] == "Codex"
    run = chats.told[0][1]
    assert run and chats.waits == [("written", run, False), ("over", run, out)]


def test_one_answered_in_time_is_not_told(env, monkeypatch):
    chats = Chats()
    monkeypatch.setattr(channels, "get_manager", lambda: chats)
    env.answer["value"] = _done(NOTE)
    assert asyncio.run(_seen_through(_pane()))["note"] == "written" and chats.told == []


def test_the_chats_hear_within_the_minute():
    assert pane_cli_switch.NOTE_TELL_S < 60


def test_a_cancelled_wait_is_told_as_cancelled(env, monkeypatch):
    chats = Chats()
    monkeypatch.setattr(channels, "get_manager", lambda: chats)
    monkeypatch.setattr(pane_cli_switch, "NOTE_TELL_S", 0)
    turn = Turn(monkeypatch, env, ends_after=None)
    turn.on_look = lambda: chats.told and pane_cli_switch.cancel("p1")
    assert asyncio.run(_seen_through(_pane()))["error_code"] == "switch-cancelled"
    assert chats.waits[0] == ("written", chats.told[0][1], True)


def test_a_refused_switch_meanwhile_is_not_the_one_that_waits(env, monkeypatch):
    chats = Chats()
    monkeypatch.setattr(channels, "get_manager", lambda: chats)
    monkeypatch.setattr(pane_cli_switch, "NOTE_TELL_S", 0)
    turn = Turn(monkeypatch, env, ends_after=10)
    seen: list[Any] = []

    async def meanwhile() -> None:
        seen.append((await pane_cli_switch.switch_pane_cli(_pane(), "claude", caller=None, who="x", source="user"))["error_code"])

    async def both() -> dict[str, Any]:
        def look() -> None:
            if not tasks:
                seen.append(pane_cli_switch.cancel("p1", "another"))
                tasks.append(asyncio.create_task(meanwhile()))

        turn.on_look = look
        tasks: list[Any] = []
        out = await _seen_through(_pane())
        await tasks[0]
        return out

    out = asyncio.run(both())
    run = chats.told[0][1]
    assert out["ok"] is True and seen == [False, "same-cli"]
    assert [w for w in chats.waits if w[1] == run] == [("written", run, False), ("over", run, out)]


def test_chats_told_of_the_wait_hear_when_a_waiting_handoff_goes_in(env, monkeypatch):
    chats = Chats()
    monkeypatch.setattr(channels, "get_manager", lambda: chats)
    monkeypatch.setattr(pane_cli_switch, "_HEARD_WAITING", set())
    monkeypatch.setattr(pane_cli_switch, "NOTE_TELL_S", 0)
    env.window.result = {"ok": True, "paneId": "p2", "kickoffStatus": "waiting"}
    Turn(monkeypatch, env, ends_after=10)
    asyncio.run(_seen_through(_pane()))
    assert pane_cli_switch._HEARD_WAITING == {"p2"}


def test_a_handoff_in_before_the_chats_messages_are_changed_is_still_said(env, monkeypatch):
    chats = Chats()
    monkeypatch.setattr(channels, "get_manager", lambda: chats)
    monkeypatch.setattr(pane_cli_switch, "_HEARD_WAITING", set())
    monkeypatch.setattr(pane_cli_switch, "NOTE_TELL_S", 0)
    env.window.result = {"ok": True, "paneId": "p2", "kickoffStatus": "waiting"}
    Turn(monkeypatch, env, ends_after=10)

    async def run() -> None:
        changed, over = asyncio.Event(), chats.switch_over

        async def slow(*a: Any) -> None:
            await changed.wait()
            await over(*a)

        chats.switch_over = slow
        await pane_cli_switch.switch_pane_cli(_pane(), "codex", caller=None, who="user", source="user")
        await pane_cli_switch.handoff_state(_new("p2", "codex"), "sent")
        changed.set()
        while left := [t for t in pane_cli_switch._LEFT if not t.done()]:
            await asyncio.gather(*left, return_exceptions=True)

    asyncio.run(run())
    assert [t[0] for t in chats.told] == ["writing", "delivered"]
    assert pane_cli_switch._HEARD_WAITING == set()


class QuietTurn(Turn):
    """The old CLI is in its turn, and its screen shows nothing new: the window calls it idle."""

    def __init__(self, monkeypatch, env, ends_after: float | None, *, record: str = "agent_activity", busy: bool = True) -> None:
        super().__init__(monkeypatch, env, ends_after)
        self.busy = {"ok": True, "idle": True, "source": "ui_status", "last_activity": {"text": "ab" * 40}}
        self.while_answering = {"status": "idle"}
        monkeypatch.setattr(agent_messaging, "get", lambda pane_id: SimpleNamespace(busy=busy))
        monkeypatch.setattr(app, "pane_activity", lambda pane_id: {"event_type": record, "text": "", "ts_monotonic": 0.0})

        async def slept(seconds: float) -> None:
            self.slept.append(seconds)

        self.slept: list[float] = []
        monkeypatch.setattr(pane_cli_switch, "asyncio", SimpleNamespace(**{**vars(asyncio), "sleep": slept}))


def test_a_turn_whose_screen_stands_still_is_waited_for(env, monkeypatch):
    turn = QuietTurn(monkeypatch, env, ends_after=60)
    assert _switch(_pane(), "codex")["note"] == "written"
    assert env.gathered[0]["note"] == NOTE and turn.now == 60
    assert turn.slept.count(pane_cli_switch.NOTE_LOOK_S) == len(turn.looks) == 12  # never asked without a pause


def test_a_lost_turn_end_is_waited_for_once_and_then_as_before(env, monkeypatch):
    turn = QuietTurn(monkeypatch, env, ends_after=None)
    out = _switch(_pane(), "codex")
    assert out["ok"] is True and "still_writing" not in out and out["note"] == "written"
    assert turn.now == pane_cli_switch.NOTE_MORE_S and env.gathered[0]["note"] == "ab" * 40
    turn.busy["last_activity"], env.window.status = {}, {"status": "idle"}
    assert _switch(_pane(), "codex")["note"] == "no-text" and env.gathered[1]["note"] == ""  # Navide's summary alone


def _old_record(monkeypatch, env, ends_after: float | None) -> QuietTurn:
    """The old CLI writes nothing to its conversation for so long that its turn counts as over."""
    turn = QuietTurn(monkeypatch, env, ends_after, busy=False)
    turn.busy["source"], turn.while_answering = "quiet_period", {"status": "running"}
    return turn


def test_one_that_still_runs_with_an_old_record_is_waited_for(env, monkeypatch):
    turn = _old_record(monkeypatch, env, ends_after=60)
    assert _switch(_pane(), "codex")["note"] == "written"
    assert env.gathered[0]["note"] == NOTE and turn.now == 60
    assert turn.slept.count(pane_cli_switch.NOTE_LOOK_S) == len(turn.looks) == 12


def test_one_that_still_runs_at_the_limit_is_not_switched(env, monkeypatch):
    turn = _old_record(monkeypatch, env, ends_after=None)
    out = _switch(_pane(), "codex")
    assert (out["ok"], out["error_code"], out["hold"], out["still_writing"]) == (False, "pane-busy", "mid-turn", True)
    assert turn.now == pane_cli_switch.NOTE_MORE_S and env.window.calls == [] and env.gathered == []
    # Stuck for good: it runs before it is asked, so the next switch does not ask and is not held here.
    out = _switch(_pane(), "codex")
    assert out["ok"] is True and out["note"] == "busy" and len(env.asked) == 1


@pytest.mark.parametrize("status", [{"status": "idle"}, {"status": "awaiting"}, {"status": "running", "usageLimitUntil": 9_999_999_999_999}])
def test_an_old_record_alone_is_not_waited_for(env, monkeypatch, status):
    turn = _old_record(monkeypatch, env, ends_after=None)
    turn.while_answering = status
    assert _switch(_pane(), "codex")["ok"] is True and turn.looks == []


@pytest.mark.parametrize("kw", [{"record": "turn_complete"}, {"busy": False}])
def test_one_that_is_done_is_not_waited_for_because_someone_types_there(env, monkeypatch, kw):
    turn = QuietTurn(monkeypatch, env, ends_after=60, **kw)
    assert _switch(_pane(), "codex")["ok"] is True and turn.looks == []


@pytest.mark.parametrize("status", [{"status": "awaiting"}, {"status": "idle", "loginStep": True}, {"status": "idle", "limitMenuOnScreen": True}])
def test_a_still_screen_that_waits_for_the_user_ends_the_wait(env, monkeypatch, status):
    turn = QuietTurn(monkeypatch, env, ends_after=60)
    turn.while_answering = status
    _switch(_pane(), "codex")
    assert turn.looks == []


@pytest.mark.parametrize("ends_after", [10, 90])
def test_the_text_of_a_turn_that_just_ended_is_waited_for(env, monkeypatch, ends_after):
    turn = Turn(monkeypatch, env, ends_after=ends_after)
    inner, pending = core.cli_wait_idle, [True]

    async def wait_idle(*a: Any, **kw: Any) -> dict[str, Any]:
        out = await inner(*a, **kw)
        if out.get("source") == "turn_complete" and pending:
            pending.clear()
            return {"idle": True, "source": "turn_complete", "last_activity": {}, "text_pending": True}
        return out

    monkeypatch.setattr(core, "cli_wait_idle", wait_idle)
    assert _switch(_pane(), "codex")["note"] == "written"
    assert env.gathered[0]["note"] == NOTE and turn.looks[-1] == pane_cli_switch.NOTE_TEXT_S
