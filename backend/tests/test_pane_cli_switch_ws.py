"""pane.switch_cli*: the window's entrance to an in-place CLI switch. Main
windows only; the switch is pane_cli_switch's, audited as from the user."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import (
    acp_vendors,
    agent_messaging,
    commander_swap,
    onboarding_deps,
    pane_cli_switch,
    pane_cli_switch_ws,
    ws_handlers,
)


class Session:
    def __init__(self, main: bool = True) -> None:
        self.navide_window = main
        self.ui_bus_ready = main
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def _call(message: str, *, main: bool = True, **payload: Any) -> dict[str, Any]:
    session = Session(main)
    await pane_cli_switch_ws.HANDLERS[message](session, "id", message, payload)
    return session.sent[-1]


def test_every_message_is_registered() -> None:
    for name, fn in pane_cli_switch_ws.HANDLERS.items():
        assert ws_handlers._REGISTRY[name] is fn


@pytest.mark.parametrize("message", list(pane_cli_switch_ws.HANDLERS))
async def test_only_a_main_window(message: str) -> None:
    sent = await _call(message, main=False, pane_id="p1", agent_key="codex")
    assert sent["error"]["code"] == "FORBIDDEN"


async def test_options_list_clis_and_accounts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(commander_swap, "_vendor_labels", lambda: {"codex": "Codex", "claude": "Claude Code"})
    monkeypatch.setattr(commander_swap, "_accounts", lambda: [{"id": "a1", "agent_key": "claude", "name": "Work"}])
    monkeypatch.setattr(onboarding_deps, "quick_status", lambda: {"deps": []})
    sent = await _call("pane.switch_cli_options")
    assert [a["agent_key"] for a in sent["payload"]["agents"]] == ["claude", "codex"]
    assert sent["payload"]["accounts"] == [{"id": "a1", "agent_key": "claude", "name": "Work"}]


async def test_options_put_a_cli_that_is_not_installed_last(monkeypatch: pytest.MonkeyPatch) -> None:
    # Switching to a CLI this machine lacks can only fail. "unknown" (PATH not
    # probed yet) is not "missing", as on the + menu.
    monkeypatch.setattr(commander_swap, "_vendor_labels", lambda: {"codex": "Codex", "claude": "Claude Code", "aider": "Aider"})
    monkeypatch.setattr(commander_swap, "_accounts", lambda: [])
    monkeypatch.setattr(onboarding_deps, "quick_status", lambda: {"deps": [
        {"id": "claude", "group": "agent_cli", "status": "missing"},
        {"id": "aider", "group": "agent_cli", "status": "unknown"},
        {"id": "codex", "group": "agent_cli", "status": "ok"},
    ]})
    agents = (await _call("pane.switch_cli_options"))["payload"]["agents"]
    assert [(a["agent_key"], a["installed"]) for a in agents][-1] == ("claude", False)
    assert all(a["installed"] for a in agents[:-1])


@pytest.mark.parametrize("came_from,acp_on,offered", [
    ("gemini", True, True), ("gemini", False, False), ("claude", True, False), ("", True, False),
])
async def test_gemini_is_offered_only_to_a_pane_that_can_go_back_to_it(
    monkeypatch: pytest.MonkeyPatch, came_from: str, acp_on: bool, offered: bool,
) -> None:
    monkeypatch.setattr(commander_swap, "_vendor_labels", lambda: {"codex": "Codex", "kimi": "Kimi", "aider": "Aider"})
    monkeypatch.setattr(commander_swap, "_accounts", lambda: [])
    monkeypatch.setattr(onboarding_deps, "quick_status", lambda: {"deps": [
        {"id": "aider", "group": "agent_cli", "status": "missing"},
    ]})
    monkeypatch.setattr(acp_vendors, "ACP_LAUNCHES", dict(acp_vendors.VERIFIED_LAUNCHES) if acp_on else {})
    monkeypatch.setattr(pane_cli_switch, "_CAME_FROM", {"p2": came_from} if came_from else {})
    plain = [("codex", "Codex", True), ("kimi", "Kimi", True), ("aider", "Aider", False)]

    async def rows(**payload: Any) -> list[tuple[str, str, bool]]:
        agents = (await _call("pane.switch_cli_options", **payload))["payload"]["agents"]
        return [(a["agent_key"], a["label"], a["installed"]) for a in agents]

    assert await rows(pane_id="p2") == (plain[:2] + [("gemini", "Gemini CLI", True)] + plain[2:] if offered else plain)
    assert await rows(pane_id="another") == plain
    assert await rows() == plain


async def test_gemini_stays_on_offer_once_the_handoff_was_taken(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(commander_swap, "_vendor_labels", lambda: {"codex": "Codex"})
    monkeypatch.setattr(commander_swap, "_accounts", lambda: [])
    monkeypatch.setattr(onboarding_deps, "quick_status", lambda: {"deps": []})
    monkeypatch.setattr(acp_vendors, "ACP_LAUNCHES", dict(acp_vendors.VERIFIED_LAUNCHES))
    monkeypatch.setattr(pane_cli_switch, "_CAME_FROM", {})
    monkeypatch.setattr(pane_cli_switch, "_RAN_ACP_ONLY", {"p2": "gemini"})
    on = {"p2": "codex"}
    monkeypatch.setattr(agent_messaging, "current", lambda pid: SimpleNamespace(pane_id=pid, agent_key=on.get(pid, "codex")))

    async def keys(pane_id: str) -> list[str]:
        return [a["agent_key"] for a in (await _call("pane.switch_cli_options", pane_id=pane_id))["payload"]["agents"]]

    assert await keys("p2") == ["codex", "gemini"]
    assert await keys("p5") == ["codex"]
    on["p2"] = "gemini"  # on it now: as for every other Gemini pane
    assert await keys("p2") == ["codex"]


async def test_switch_goes_through_pane_cli_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = SimpleNamespace(pane_id="p1")
    monkeypatch.setattr(agent_messaging, "current", lambda pid: pane if pid == "p1" else None)
    calls: list[dict[str, Any]] = []

    async def switch(p: Any, agent_key: str, **kw: Any) -> dict[str, Any]:
        calls.append({"pane": p, "agent_key": agent_key, **kw})
        return {"ok": False, "error": "busy", "error_code": "pane-busy"}

    monkeypatch.setattr(pane_cli_switch, "switch_pane_cli", switch)
    sent = await _call("pane.switch_cli", pane_id="p1", agent_key="codex", account_id="a1")
    assert sent["payload"] == {"ok": False, "error": "busy", "error_code": "pane-busy"}
    assert calls[0]["pane"] is pane and calls[0]["account_id"] == "a1"
    assert calls[0]["source"] == "user" and calls[0]["who"] == "user"
    sent = await _call("pane.switch_cli", pane_id="gone", agent_key="codex")
    assert sent["error"]["code"] == "NOT_FOUND"


async def test_a_switch_is_called_off_by_its_pane(monkeypatch: pytest.MonkeyPatch) -> None:
    # "old" is an id pane p1 had before.
    monkeypatch.setattr(agent_messaging, "current", lambda pid: {
        "p1": SimpleNamespace(pane_id="p1"), "old": SimpleNamespace(pane_id="p1"), "p2": SimpleNamespace(pane_id="p2")}.get(pid))
    monkeypatch.setattr(pane_cli_switch, "cancel", lambda pid: pid == "p1")
    assert (await _call("pane.switch_cli_cancel", pane_id="old"))["payload"] == {"ok": True}
    assert (await _call("pane.switch_cli_cancel", pane_id="gone"))["payload"] == {"ok": False}
    assert (await _call("pane.switch_cli_cancel", pane_id="p1"))["payload"] == {"ok": True}
    assert (await _call("pane.switch_cli_cancel", pane_id="p2"))["payload"] == {"ok": False}


async def test_the_handoff_state_goes_to_pane_cli_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = SimpleNamespace(pane_id="p1")
    monkeypatch.setattr(agent_messaging, "current", lambda pid: pane if pid == "p1" else None)
    calls: list[tuple[Any, ...]] = []

    async def state(p: Any, name: str, **kw: Any) -> None:
        calls.append((p, name, kw))

    monkeypatch.setattr(pane_cli_switch, "handoff_state", state)
    await _call("pane.handoff_state", pane_id="p1", state="stopped", screen="Pick one", came_from="claude")
    assert calls == [(pane, "stopped", {"screen": "Pick one", "withheld": False, "approval": "", "came_from": "claude"})]
    assert (await _call("pane.handoff_state", pane_id="p1", state="other"))["error"]["code"] == "BAD_REQUEST"
    assert (await _call("pane.handoff_state", pane_id="gone", state="sent"))["error"]["code"] == "NOT_FOUND"
    assert len(calls) == 1


async def test_the_window_that_switches_hears_while_the_old_cli_is_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_messaging, "current", lambda pid: SimpleNamespace(pane_id=pid))

    async def switch(p: Any, agent_key: str, *, on_asking: Any, **kw: Any) -> dict[str, Any]:
        await on_asking(True)
        await on_asking(False)
        return {"ok": True}

    monkeypatch.setattr(pane_cli_switch, "switch_pane_cli", switch)
    session = Session()
    await pane_cli_switch_ws.HANDLERS["pane.switch_cli"](session, "id", "pane.switch_cli", {"pane_id": "p1", "agent_key": "codex"})
    assert [(m["type"], m["payload"].get("asking")) for m in session.sent] == [
        ("pane.switch_cli_asking", True), ("pane.switch_cli_asking", False), ("pane.switch_cli.result", None)]
    assert session.sent[0]["payload"]["pane_id"] == "p1"
