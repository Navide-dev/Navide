"""pane.model_options / pane.set_model: the Formatted view's model chip.
Main windows only; the switch is cli_set_model's, audited as from the user."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, pane_model_ws, ws_handlers
from agent_team_backend.mcp_server import pane_model_tool


class Session:
    def __init__(self, main: bool = True) -> None:
        self.navide_window = main
        self.ui_bus_ready = main
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def _call(message: str, *, main: bool = True, **payload: Any) -> dict[str, Any]:
    session = Session(main)
    await pane_model_ws.HANDLERS[message](session, "id", message, payload)
    return session.sent[-1]


def test_every_message_is_registered() -> None:
    for name, fn in pane_model_ws.HANDLERS.items():
        assert ws_handlers._REGISTRY[name] is fn


@pytest.mark.parametrize("message", list(pane_model_ws.HANDLERS))
async def test_only_a_main_window(message: str) -> None:
    sent = await _call(message, main=False, pane_id="p1", model="opus")
    assert sent["error"]["code"] == "FORBIDDEN"


async def test_options_for_claude_are_its_picker_families(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_messaging, "current", lambda pid: SimpleNamespace(pane_id=pid) if pid == "p1" else None)
    monkeypatch.setattr(pane_model_tool, "pane_model_info", lambda pid: {
        "agent_key": "claude", "model": "sonnet", "effort": "high", "supports_model": True,
        "efforts": ["low", "high"], "known": ["opus"],
    })
    payload = (await _call("pane.model_options", pane_id="p1"))["payload"]
    assert payload["listed"] is True and payload["model"] == "sonnet" and payload["effort"] == "high"
    assert [m["id"] for m in payload["models"]] == ["opus", "sonnet", "haiku", "fable"]
    assert payload["efforts"] == ["low", "high"]
    assert (await _call("pane.model_options", pane_id="gone"))["error"]["code"] == "NOT_FOUND"


async def test_options_for_another_cli_are_the_models_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_messaging, "current", lambda pid: SimpleNamespace(pane_id=pid))
    monkeypatch.setattr(pane_model_tool, "pane_model_info", lambda pid: {
        "agent_key": "goose", "model": "gpt-x", "effort": "", "supports_model": True,
        "efforts": [], "known": ["gpt-y", "gpt-x"],
    })
    payload = (await _call("pane.model_options", pane_id="p1"))["payload"]
    assert payload["listed"] is False
    assert payload["models"] == [{"id": "gpt-x", "label": "gpt-x"}, {"id": "gpt-y", "label": "gpt-y"}]


async def test_switch_goes_through_cli_set_model(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = SimpleNamespace(pane_id="p1", agent_key="claude")
    monkeypatch.setattr(agent_messaging, "current", lambda pid: pane if pid == "p1" else None)
    calls: list[dict[str, Any]] = []

    async def switch(p: Any, model: str, effort: str, **kw: Any) -> dict[str, Any]:
        calls.append({"pane": p, "model": model, "effort": effort, **kw})
        return {"ok": True, "pane_id": "p1", "model": model, "method": "picker"}

    monkeypatch.setattr(pane_model_tool, "switch_pane_model", switch)
    sent = await _call("pane.set_model", pane_id="p1", model=" opus ", effort="")
    assert sent["payload"]["ok"] is True
    assert calls[0]["pane"] is pane and calls[0]["model"] == "opus"
    assert calls[0]["source"] == "user" and calls[0]["who"] == "user" and calls[0]["caller"] is None
    assert (await _call("pane.set_model", pane_id="p1", model=""))["payload"]["error_code"] == "model-required"
    assert (await _call("pane.set_model", pane_id="gone", model="opus"))["error"]["code"] == "NOT_FOUND"
    pane.agent_key = "terminal"
    assert (await _call("pane.set_model", pane_id="p1", model="opus"))["payload"]["error_code"] == "not-agent-pane"
    assert len(calls) == 1


def test_audit_names_the_user(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend.guard import runtime as guard_runtime

    rows: list[dict[str, Any]] = []
    monkeypatch.setattr(guard_runtime, "store", lambda: SimpleNamespace(audit_add=rows.append))
    pane_model_tool._audit(SimpleNamespace(pane_id="p1", agent_key="claude"), "user", "opus", "", "picker", source="user")
    assert rows[0]["source"] == "user"
    assert "by the user in the window" in rows[0]["excerpt"]
