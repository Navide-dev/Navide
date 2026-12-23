"""cli_reclaim_agent: ui.pane.reclaim with cli_close_agent's addressing.

Reclaiming was reachable only through ui_invoke, by pane id, and only in the
caller's own window. This tool resolves a target exactly as cli_close_agent
does and asks the window holding that pane. What these pin is what it must not
become: a reclaim reported as done when the window refused it, a refusal whose
reason is buried in a batch-shaped answer, and an older window's "unknown
command" passed through as if the caller had made a mistake.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app
from agent_team_backend.mcp_server import server as plan_mcp, wiring as plan_mcp_wiring


@pytest.fixture(autouse=True)
def _clean_registry() -> Any:
    agent_messaging._reset_for_test()
    yield
    agent_messaging._reset_for_test()


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": plan_mcp_wiring.caller_token(pane_id)}
    return SimpleNamespace(
        request_context=SimpleNamespace(request=SimpleNamespace(query_params=params))
    )


def _seed() -> None:
    agent_messaging.register("pa", "caller", "/ws/alpha")
    agent_messaging.register("pw", "worker", "/ws/beta", agent_key="codex")


def _fake_ui(monkeypatch: pytest.MonkeyPatch, reply: dict[str, Any]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake(workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        calls.append({"workspace_path": workspace_path, "op": op, **kwargs})
        return reply

    monkeypatch.setattr(plan_mcp, "_ui_request", fake)
    return calls


@pytest.mark.asyncio
async def test_reclaim_asks_the_window_holding_the_target_pane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Routed like cli_close_agent: to the window that has the pane, even in
    another workspace — not to the caller's own window, where the id would
    come back as not-found."""
    _seed()
    calls = _fake_ui(monkeypatch, {"ok": True, "result": {"reclaimed": ["pw"], "refused": []}})

    result = await plan_mcp.cli_reclaim_agent("beta/worker", _ctx())

    assert result == {"ok": True, "target": "beta/worker", "name": "worker", "reclaimed": True}
    assert len(calls) == 1
    assert calls[0]["workspace_path"] == "/ws/beta"
    assert calls[0]["op"] == "invoke"
    assert calls[0]["action"] == "ui.pane.reclaim"
    assert calls[0]["args"] == {"paneId": "pw"}
    # Routed by the target, but the caller stays who is asking: the window's
    # self guard reads caller_pane_id.
    assert calls[0]["route_pane_id"] == "pw"
    assert calls[0]["caller"].pane_id == "pa"


@pytest.mark.asyncio
async def test_a_refusal_is_flattened_into_the_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """The window answers ok with a refused list; for one target that is a
    reclaim that did not happen, and the caller needs the reason up front."""
    _seed()
    _fake_ui(
        monkeypatch,
        {
            "ok": True,
            "result": {
                "reclaimed": [],
                "refused": [
                    {"paneId": "pw", "reason": "focused", "detail": "the user has it focused"}
                ],
            },
        },
    )

    result = await plan_mcp.cli_reclaim_agent("", _ctx(), pane_id="pw")

    assert result["ok"] is False
    assert result["reclaimed"] is False
    assert result["reason"] == "focused"
    assert result["error"] == "the user has it focused"
    assert result["error_code"] == "reclaim-refused"
    assert result["target"] == "beta/worker"


@pytest.mark.asyncio
async def test_a_not_idle_refusal_carries_the_output_timing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Busy, or the finished turn's output still arriving? The window's two
    timings ride along on a not-idle refusal (0.2.55 B5); other refusals have
    none and get none."""
    _seed()
    _fake_ui(
        monkeypatch,
        {
            "ok": True,
            "result": {
                "reclaimed": [],
                "refused": [{
                    "paneId": "pw", "reason": "not-idle", "detail": "busy",
                    "output_after_turn_end_ms": 8500, "last_clean_age_ms": 1200,
                    "last_output_spinner": True,
                }],
            },
        },
    )
    result = await plan_mcp.cli_reclaim_agent("", _ctx(), pane_id="pw")
    assert result["reason"] == "not-idle"
    assert result["output_after_turn_end_ms"] == 8500
    assert result["last_clean_age_ms"] == 1200
    # 0.2.57: whether that latest output was only the CLI's working spinner.
    assert result["last_output_spinner"] is True


@pytest.mark.asyncio
async def test_an_older_window_says_reclaim_is_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A window before v0.2.16 has no ui.pane.reclaim. Its "unknown command"
    reads like a typo; the caller must learn it is the app's version, and must
    not be sent to cli_close_agent as a stand-in, which ends the session."""
    _seed()
    _fake_ui(
        monkeypatch,
        {"ok": False, "result": None, "error": "unknown command: ui.pane.reclaim"},
    )

    result = await plan_mcp.cli_reclaim_agent("beta/worker", _ctx())

    assert result["ok"] is False
    assert result["error_code"] == "reclaim-unsupported"
    assert "v0.2.16" in result["error"]
    assert "reclaimed" not in result


@pytest.mark.asyncio
async def test_a_window_that_does_not_answer_is_not_reported_as_reclaimed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed()
    _fake_ui(
        monkeypatch,
        {"ok": False, "result": None, "error": "timed out", "error_code": "ui_action_timeout"},
    )

    result = await plan_mcp.cli_reclaim_agent("beta/worker", _ctx())

    assert result["ok"] is False
    assert result["error_code"] == "ui_action_timeout"
    assert "reclaimed" not in result


@pytest.mark.asyncio
async def test_a_pane_cannot_reclaim_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed()
    calls = _fake_ui(monkeypatch, {"ok": True, "result": {"reclaimed": ["pa"], "refused": []}})

    result = await plan_mcp.cli_reclaim_agent("caller", _ctx())

    assert result["ok"] is False
    assert result["error_code"] == "self-reclaim"
    assert calls == []


_DEVICE_UUID = "3f2a1b4c-5d6e-7f80-9a1b-2c3d4e5f6071"


@pytest.mark.asyncio
async def test_a_pane_on_another_device_is_local_only(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed()
    calls = _fake_ui(monkeypatch, {"ok": True, "result": {"reclaimed": [], "refused": []}})

    result = await plan_mcp.cli_reclaim_agent(f"{_DEVICE_UUID}/beta/worker", _ctx())

    assert result["ok"] is False
    assert result["error_code"] == "reclaim-local-only"
    assert calls == []


@pytest.mark.asyncio
async def test_an_unknown_target_never_reaches_a_window(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed()
    calls = _fake_ui(monkeypatch, {"ok": True, "result": {"reclaimed": [], "refused": []}})

    by_id = await plan_mcp.cli_reclaim_agent("", _ctx(), pane_id="nope")
    by_name = await plan_mcp.cli_reclaim_agent("nobody", _ctx())

    assert by_id["error_code"] == "unknown-pane-id"
    assert by_name["ok"] is False
    assert calls == []


@pytest.mark.asyncio
async def test_reclaim_is_registered_with_the_same_arguments_as_close() -> None:
    tools = {tool.name: tool for tool in await plan_mcp.server.list_tools()}
    assert set(tools["cli_reclaim_agent"].inputSchema.get("properties") or {}) == {
        "target",
        "pane_id",
    }
    text = tools["cli_reclaim_agent"].description or ""
    assert "click-to-resume" in text
    assert "reclaim-unsupported" in text
    assert "cli_close_agent" in text


class _Window:
    """Stands in for a renderer window's WS session (what owner() hands back)."""

    dead = False


@pytest.mark.asyncio
async def test_the_window_is_told_the_real_caller_not_the_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The window refuses ui.pane.reclaim with reason "self" when
    caller_pane_id is among the ids asked for. Sending the target as the
    caller made every cli_reclaim_agent come back "self" for every target,
    from every caller (0.2.28, release checklist §10)."""
    caller_window, target_window = _Window(), _Window()
    agent_messaging.register("pa", "caller", "/ws/alpha", owner=caller_window)
    agent_messaging.register("pw", "worker", "/ws/beta", agent_key="codex", owner=target_window)
    sent: list[tuple[Any, dict[str, Any]]] = []

    async def fake_unicast_to(session: Any, event: dict[str, Any]) -> bool:
        sent.append((session, event))
        plan_mcp.resolve_ui_invoke(
            event["payload"]["request_id"],
            {"ok": True, "result": {"reclaimed": ["pw"], "refused": []}, "error": None},
        )
        return True

    monkeypatch.setattr(app, "unicast_to", fake_unicast_to)

    result = await plan_mcp.cli_reclaim_agent("beta/worker", _ctx())

    assert result["ok"] is True
    assert len(sent) == 1
    session, event = sent[0]
    assert session is target_window
    assert event["payload"]["caller_pane_id"] == "pa"
    assert event["payload"]["args"] == {"paneId": "pw"}


@pytest.mark.asyncio
async def test_an_ended_refusal_points_at_rebuild(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pane whose CLI never started (or exited) is refused as "ended"; the
    answer names cli_rebuild_pane, the tool that brings it back (12-18: it
    was refused as "preparing" — "still starting up" — for nine hours)."""
    _seed()
    agent_messaging.set_busy("pw", False, "error")
    _fake_ui(
        monkeypatch,
        {
            "ok": True,
            "result": {
                "reclaimed": [],
                "refused": [
                    {"paneId": "pw", "reason": "ended", "detail": "its CLI failed to start or has exited; rebuild it with cli_rebuild_pane"}
                ],
            },
        },
    )

    result = await plan_mcp.cli_reclaim_agent("", _ctx(), pane_id="pw")

    assert result["error_code"] == "reclaim-refused"
    assert result["reason"] == "ended"
    assert result["status"] == "error"
    assert result["hint"].endswith("cli_rebuild_pane")
