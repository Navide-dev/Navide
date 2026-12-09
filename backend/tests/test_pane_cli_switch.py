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
    """ui.pane.setCli as the window answers it."""

    def __init__(self, result: dict[str, Any] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.result = result if result is not None else {"ok": True, "paneId": "p2"}

    async def __call__(self, workspace: str, kind: str, **kw: Any) -> dict[str, Any]:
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
    monkeypatch.setattr(pane_cli_switch, "_audit", lambda *a, **k: None)
    monkeypatch.setattr(pane_cli_switch, "_account_ok", lambda agent, acct: acct == "acct-codex")
    yield SimpleNamespace(svc=svc, window=window, gathered=gathered, tmp=tmp_path)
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


def test_switch_writes_the_handoff_then_asks_the_window(env):
    out = _switch(_pane(), "codex", account_id="acct-codex", note="next: the PDF")
    assert out["ok"] is True and out["pane_id"] == "p2" and out["agent_key"] == "codex"
    assert "commander" not in out
    call = env.window.calls[0]
    assert call["action"] == "ui.pane.setCli" and call["route_pane_id"] == "p1"
    args = call["args"]
    assert args["paneId"] == "p1" and args["agentKey"] == "codex" and args["profileId"] == "acct-codex"
    assert "Claude Code to Codex" in args["kickoff"] and "ship it" in args["kickoff"]
    assert "next: the PDF" in args["kickoff"]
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


def test_one_switch_per_pane_at_a_time(env):
    pane_cli_switch._IN_FLIGHT.add("p1")
    try:
        out = _switch(_pane(), "codex")
    finally:
        pane_cli_switch._IN_FLIGHT.discard("p1")
    assert out["error_code"] == "switch-in-progress"
