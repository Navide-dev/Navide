"""`pane_id` alone addresses a pane: the name argument is optional in the schema.

The descriptions say `pane_id` makes `to` / `target` unnecessary, but the
schema used to list the name as required, so an MCP client that sent only
`pane_id` was refused by argument validation ("to Field required") before the
tool ever ran. Naming neither gets a clear error instead.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app
from agent_team_backend.mcp_server import server as plan_mcp, wiring as plan_mcp_wiring

#: Every tool that takes `pane_id` as an alternative to a name, with that name
#: argument and the other arguments a call needs.
ADDRESSED_TOOLS: dict[str, tuple[str, dict[str, Any]]] = {
    "cli_send": ("to", {"text": "hi"}),
    "cli_send_and_wait": ("to", {"text": "hi"}),
    "cli_read_log": ("target", {}),
    "cli_get_status": ("target", {}),
    "cli_wait_idle": ("target", {}),
    "cli_interrupt": ("target", {}),
    "cli_answer_prompt": ("target", {"answer": "1", "prompt_fingerprint": "f"}),
    "cli_place_pane": ("target", {}),
    "cli_close_agent": ("target", {}),
    "cli_reclaim_agent": ("target", {}),
    "cli_set_model": ("target", {"model": "m"}),
    "cli_rename_pane": ("target", {"new_name": "n"}),
}


@pytest.fixture(autouse=True)
def _clean_registry() -> Any:
    agent_messaging._reset_for_test()
    plan_mcp._mcp_message_status.clear()
    yield
    agent_messaging._reset_for_test()
    plan_mcp._mcp_message_status.clear()


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []

    async def fake_broadcast(event: dict[str, Any], **_kwargs: Any) -> None:
        events.append(event)

    monkeypatch.setattr(app, "broadcast", fake_broadcast)
    return events


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": plan_mcp_wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


def _seed() -> None:
    agent_messaging.register("pa", "sender", "/ws/alpha", agent_key="claude")
    agent_messaging.register("pb", "reviewer", "/ws/beta", agent_key="codex")


def _tool(name: str) -> Any:
    return plan_mcp.server._tool_manager.get_tool(name)  # noqa: SLF001


@pytest.mark.parametrize("name", sorted(ADDRESSED_TOOLS))
def test_the_name_argument_is_optional_in_the_schema(name: str) -> None:
    arg, _extra = ADDRESSED_TOOLS[name]
    schema = _tool(name).parameters
    assert arg not in schema.get("required", []), name
    assert schema["properties"][arg]["default"] == ""
    assert "pane_id" in schema["properties"]


@pytest.mark.parametrize("name", sorted(ADDRESSED_TOOLS))
def test_pane_id_alone_passes_argument_validation(name: str) -> None:
    arg, extra = ADDRESSED_TOOLS[name]
    model = _tool(name).fn_metadata.arg_model.model_validate({**extra, "pane_id": "pb"})
    assert getattr(model, arg) == ""


@pytest.mark.asyncio
async def test_cli_send_by_pane_id_alone_goes_through_the_mcp_call(
    captured: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed()
    monkeypatch.setattr(plan_mcp, "_resolve_caller", lambda _ctx: plan_mcp._Caller(kind="pane", pane_id="pa"))
    content, _structured = await plan_mcp.server.call_tool("cli_send", {"text": "hi", "pane_id": "pb"})
    result = json.loads(content[0].text)
    assert result["ok"] is True, result
    assert captured[0]["payload"]["target_pane_id"] == "pb"


@pytest.mark.asyncio
async def test_cli_send_with_neither_name_nor_pane_id_says_what_is_missing(
    captured: list[dict[str, Any]],
) -> None:
    _seed()
    result = await plan_mcp.cli_send("", "hi", _ctx())
    assert result["ok"] is False
    assert result["error_code"] == "target-required"
    assert "pane_id" in result["error"]
    assert captured == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call",
    [
        lambda ctx: plan_mcp.cli_send_and_wait("  ", "hi", ctx),
        lambda ctx: plan_mcp.cli_read_log("", ctx),
        lambda ctx: plan_mcp.cli_get_status("", ctx),
        lambda ctx: plan_mcp.cli_wait_idle("", ctx),
        lambda ctx: plan_mcp.cli_interrupt("", ctx),
        lambda ctx: plan_mcp.cli_close_agent("", ctx),
        lambda ctx: plan_mcp.cli_reclaim_agent("", ctx),
    ],
)
async def test_the_other_tools_with_neither_name_nor_pane_id_say_what_is_missing(
    call: Any, captured: list[dict[str, Any]]
) -> None:
    _seed()
    result = await call(_ctx())
    assert result["ok"] is False
    assert result["error_code"] == "target-required"
    assert "pane_id" in result["error"]
