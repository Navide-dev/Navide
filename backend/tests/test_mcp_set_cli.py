"""cli_set_cli: switch a running pane to another CLI in place.

What these pin: a pane the caller opened (directly or through panes it
opened) is switched through pane_cli_switch with the caller's `handoff` and
`ask_old`; a pane it did not open is refused; switching itself is queued
until its own turn ends, then runs without asking itself for a note; a
refusal the switch would give (an unknown CLI) comes back at once, also for
a self-switch.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, channels, commander_swap, pane_cli_switch
from agent_team_backend.mcp_server import pane_cli_tool, wiring
from agent_team_backend.mcp_server import server as core


@pytest.fixture(autouse=True)
def _registry() -> Any:
    agent_messaging._reset_for_test()
    agent_messaging.register("pa", "lead", "/ws/alpha", agent_key="claude")
    agent_messaging.register("pc", "child", "/ws/alpha", agent_key="claude", spawned_by="pa", opened_by="pa")
    agent_messaging.register("pg", "grandchild", "/ws/alpha", agent_key="claude", spawned_by="pc", opened_by="pc")
    agent_messaging.register("po", "other", "/ws/alpha", agent_key="claude")
    yield
    agent_messaging._reset_for_test()


@pytest.fixture(autouse=True)
def audits(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    monkeypatch.setattr(pane_cli_switch, "_audit",
                        lambda pane, who, agent_key, **kw: rows.append({"pane_id": pane.pane_id, **kw}))
    return rows


class Told:
    """Where a failed self-switch is reported: the pane, and its chats."""

    def __init__(self) -> None:
        self.panes: list[dict[str, Any]] = []
        self.chats: list[dict[str, Any]] = []

    async def notify_cli_switch_failed(self, pane_id: str, code: str, **kw: Any) -> int:
        self.chats.append({"pane_id": pane_id, "code": code, **kw})
        return 1


@pytest.fixture(autouse=True)
def told(monkeypatch: pytest.MonkeyPatch) -> Told:
    t = Told()

    async def send(to: str, text: str, ctx: Any, **kw: Any) -> dict[str, Any]:
        t.panes.append({"text": text, **kw})
        return {"ok": True}

    monkeypatch.setattr(core, "cli_send", send)
    monkeypatch.setattr(channels, "get_manager", lambda: t)
    monkeypatch.setattr(commander_swap, "_vendor_labels", lambda: {"claude": "Claude Code", "codex": "Codex"})
    return t


@pytest.fixture
def switched(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def precheck(pane: Any, agent_key: str, account_id: str = "", **kw: Any) -> dict[str, Any] | None:
        if agent_key == "nope":
            return {"ok": False, "error": "unknown CLI", "error_code": "unknown-cli"}
        return None

    async def switch(pane: Any, agent_key: str, **kw: Any) -> dict[str, Any]:
        calls.append({"pane_id": pane.pane_id, "agent_key": agent_key, **kw})
        return {"ok": True, "pane_id": f"{pane.pane_id}-new", "agent_key": agent_key}

    monkeypatch.setattr(pane_cli_switch, "precheck", precheck)
    monkeypatch.setattr(pane_cli_switch, "switch_pane_cli", switch)
    return calls


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["child", "grandchild"])
async def test_a_pane_you_opened_is_switched(switched: list[dict[str, Any]], target: str) -> None:
    out = await pane_cli_tool.cli_set_cli(target, "codex", _ctx(), account="acct-codex")
    assert out["ok"] is True
    call = switched[0]
    assert call["agent_key"] == "codex" and call["account_id"] == "acct-codex"
    assert call["source"] == "agent" and call["ask_old"] is True and call["note"] == ""


@pytest.mark.asyncio
async def test_your_own_handoff_replaces_asking_the_old_cli(switched: list[dict[str, Any]]) -> None:
    await pane_cli_tool.cli_set_cli("child", "codex", _ctx(), handoff="next: the PDF")
    assert switched[0]["note"] == "next: the PDF" and switched[0]["ask_old"] is False


@pytest.mark.asyncio
async def test_a_pane_you_did_not_open_is_refused(switched: list[dict[str, Any]]) -> None:
    out = await pane_cli_tool.cli_set_cli("other", "codex", _ctx())
    assert out["ok"] is False and out["error_code"] == "set-cli-not-permitted"
    assert switched == []
    # Opened-by goes one way: a child may not switch its opener.
    out = await pane_cli_tool.cli_set_cli("lead", "codex", _ctx("pc"))
    assert out["error_code"] == "set-cli-not-permitted"


@pytest.mark.asyncio
async def test_refusals_are_audited(switched: list[dict[str, Any]], audits: list[dict[str, Any]]) -> None:
    await pane_cli_tool.cli_set_cli("other", "codex", _ctx())
    await pane_cli_tool.cli_set_cli("child", "nope", _ctx())
    assert [(a["pane_id"], a["refused"]) for a in audits] == [("po", "set-cli-not-permitted"), ("pc", "unknown-cli")]


@pytest.mark.asyncio
async def test_a_refusal_comes_back_at_once_also_for_yourself(switched: list[dict[str, Any]]) -> None:
    for target in ("child", "lead"):
        out = await pane_cli_tool.cli_set_cli(target, "nope", _ctx())
        assert out["error_code"] == "unknown-cli"
    assert switched == []


@pytest.mark.asyncio
async def test_switching_yourself_waits_for_this_turn_to_end(
    switched: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pane_cli_tool, "SELF_SWITCH_POLL_S", 0)
    states = iter([{"status": "running"}, {"status": "running"}, {"status": "idle"}])
    looks: list[str] = []

    async def window(workspace: str, kind: str, **kw: Any) -> dict[str, Any]:
        looks.append(kw["action"])
        return {"ok": True, "result": next(states)}

    monkeypatch.setattr(core, "_ui_request", window)
    out = await pane_cli_tool.cli_set_cli("lead", "codex", _ctx(), handoff="mine")
    assert out == {"ok": True, "queued": True, "target": "alpha/lead", "agent_key": "codex"}
    assert switched == []
    await asyncio.gather(*pane_cli_tool._PENDING)
    assert looks == ["ui.pane.getStatus"] * 3
    assert switched[0]["pane_id"] == "pa" and switched[0]["note"] == "mine" and switched[0]["ask_old"] is False


@pytest.mark.asyncio
async def test_a_self_switch_goes_when_the_turn_ends_on_a_question_in_words(
    switched: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pane_cli_tool, "SELF_SWITCH_POLL_S", 0)
    monkeypatch.setattr(pane_cli_tool, "SELF_SWITCH_WAIT_S", 0.5)
    # A box the user must answer first, then only words.
    states = [{"status": "awaiting", "awaitingKind": "question"},
              {"status": "awaiting", "awaitingKind": "question", "askedInWords": True}]
    looks = 0

    async def window(workspace: str, kind: str, **kw: Any) -> dict[str, Any]:
        nonlocal looks
        looks += 1
        await asyncio.sleep(0)
        return {"ok": True, "result": states[min(looks, 2) - 1]}

    monkeypatch.setattr(core, "_ui_request", window)
    await pane_cli_tool.cli_set_cli("lead", "codex", _ctx())
    await asyncio.gather(*pane_cli_tool._PENDING)
    assert [s["pane_id"] for s in switched] == ["pa"]
    assert looks == 2


@pytest.mark.asyncio
async def test_a_self_switch_is_dropped_if_the_turn_never_ends(
    switched: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pane_cli_tool, "SELF_SWITCH_POLL_S", 0)
    monkeypatch.setattr(pane_cli_tool, "SELF_SWITCH_WAIT_S", 0.05)

    async def window(workspace: str, kind: str, **kw: Any) -> dict[str, Any]:
        await asyncio.sleep(0.01)
        return {"ok": True, "result": {"status": "running"}}

    monkeypatch.setattr(core, "_ui_request", window)
    await pane_cli_tool.cli_set_cli("lead", "codex", _ctx())
    await asyncio.gather(*pane_cli_tool._PENDING)
    assert switched == []


@pytest.mark.asyncio
async def test_a_failed_self_switch_is_told_to_the_pane_and_its_chats(
    monkeypatch: pytest.MonkeyPatch, told: Told,
) -> None:
    # The pane got {queued: true}; a log line alone would leave it waiting.
    monkeypatch.setattr(pane_cli_tool, "SELF_SWITCH_POLL_S", 0)

    async def precheck(pane: Any, agent_key: str, account_id: str = "", **kw: Any) -> None:
        return None

    async def switch(pane: Any, agent_key: str, **kw: Any) -> dict[str, Any]:
        return {"ok": False, "error": "spawn failed", "error_code": "switch-spawn-failed", "restored": True}

    async def window(workspace: str, kind: str, **kw: Any) -> dict[str, Any]:
        return {"ok": True, "result": {"status": "idle"}}

    monkeypatch.setattr(pane_cli_switch, "precheck", precheck)
    monkeypatch.setattr(pane_cli_switch, "switch_pane_cli", switch)
    monkeypatch.setattr(core, "_ui_request", window)
    await pane_cli_tool.cli_set_cli("lead", "codex", _ctx())
    await asyncio.gather(*pane_cli_tool._PENDING)
    assert told.panes[0]["pane_id"] == "pa" and "switch-spawn-failed" in told.panes[0]["text"]
    assert told.chats == [{"pane_id": "pa", "code": "switch-spawn-failed", "restored": True, "current": "Claude Code",
                           "workspace_path": "/ws/alpha", "parent_pane_id": ""}]


@pytest.mark.asyncio
@pytest.mark.parametrize(("not_back", "old", "now"), [("itself", "claude", "codex"), ("asked", "codex", "claude")])
async def test_a_self_switch_that_left_the_old_cli_out_says_which_cli_the_pane_is_on(
    told: Told, not_back: str, old: str, now: str,
) -> None:
    pane = SimpleNamespace(pane_id="pa", agent_key="claude", workspace_path="/ws/alpha", spawned_by="")
    await pane_cli_tool._tell_self_switch_failed(pane, "codex", {
        "ok": False, "error": "x", "error_code": "switch-spawn-failed", "restored": False, "not_back": not_back})
    text = told.panes[0]["text"]
    assert text.startswith(f"{old} did not start") and f"on {now}." in text
    assert text.endswith("The handoff follows by itself.")
    assert told.chats == []  # the window told them
    await pane_cli_tool._tell_self_switch_failed(pane, "codex", {
        "ok": False, "error": "x", "error_code": "switch-spawn-failed", "restored": False,
        "not_back": not_back, "handoff_unsure": True})
    assert told.panes[1]["text"].endswith("it is not sent again.")


@pytest.mark.asyncio
async def test_a_handoff_that_did_not_go_in_after_a_self_switch_is_told(
    monkeypatch: pytest.MonkeyPatch, told: Told,
) -> None:
    # 2026-12-09 VM #17: switched, but the new CLI never got the handoff.
    monkeypatch.setattr(pane_cli_tool, "SELF_SWITCH_POLL_S", 0)

    async def precheck(pane: Any, agent_key: str, account_id: str = "", **kw: Any) -> None:
        return None

    async def switch(pane: Any, agent_key: str, **kw: Any) -> dict[str, Any]:
        return {"ok": True, "pane_id": "pa-new", "agent_key": agent_key, "handoff_path": "/h/pa.md",
                "kickoff_status": "failed"}

    async def window(workspace: str, kind: str, **kw: Any) -> dict[str, Any]:
        return {"ok": True, "result": {"status": "idle"}}

    monkeypatch.setattr(pane_cli_switch, "precheck", precheck)
    monkeypatch.setattr(pane_cli_switch, "switch_pane_cli", switch)
    monkeypatch.setattr(core, "_ui_request", window)
    await pane_cli_tool.cli_set_cli("lead", "codex", _ctx())
    await asyncio.gather(*pane_cli_tool._PENDING)
    assert told.panes[0]["pane_id"] == "pa-new" and "/h/pa.md" in told.panes[0]["text"]
    assert told.chats == [{"pane_id": "pa-new", "code": "kickoff-failed", "restored": False, "current": "",
                           "workspace_path": "/ws/alpha", "parent_pane_id": ""}]

