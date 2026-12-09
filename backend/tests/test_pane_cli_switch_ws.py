"""pane.switch_cli*: the window's entrance to an in-place CLI switch. Main
windows only; the switch is pane_cli_switch's, audited as from the user."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import (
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
