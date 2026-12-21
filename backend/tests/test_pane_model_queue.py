"""A model switch asked for while its pane is busy waits for the turn to end
(pane_model_queue): cli_set_model(when_idle=True) and the window's model chip
(pane.set_model when_idle, pane.cancel_model_switch).

What these pin: a busy pane is queued instead of refused only when asked to;
the switch is made once the pane is idle, then persisted and audited like any
other; one waits per pane, the newer replacing (and telling) the older; a wait
is dropped when its pane goes away, changes CLI or stops; a cancel ends it; and
every window hears each change."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, pane_model_queue as pmq, pane_model_ws
from agent_team_backend.mcp_server import pane_model_tool, server as core, wiring


@pytest.fixture(autouse=True)
def _clean_registry() -> Any:
    agent_messaging._reset_for_test()
    agent_messaging.register("pa", "commander", "/ws/alpha", agent_key="claude")
    agent_messaging.register("pc", "child", "/ws/alpha", agent_key="claude")
    yield
    agent_messaging._reset_for_test()


@pytest.fixture(autouse=True)
def events(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(pmq, "POLL_S", 0.01)
    seen: list[dict[str, Any]] = []

    async def record(payload: dict[str, Any]) -> None:
        seen.append(payload)

    monkeypatch.setattr(pmq, "broadcast", record)
    yield seen
    for entry in list(pmq._pending.values()):
        if entry.task is not None:
            entry.task.cancel()
    pmq._pending.clear()


@pytest.fixture(autouse=True)
def recorded(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {"saved": [], "audited": []}

    def set_pane_model(workspace_path: str, **kwargs: Any) -> None:
        out["saved"].append({"workspace_path": workspace_path, **kwargs})

    monkeypatch.setattr(app, "project_store", SimpleNamespace(set_pane_model=set_pane_model), raising=False)
    monkeypatch.setattr(pane_model_tool, "_audit", lambda *a, **k: out["audited"].append(a))
    return out


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


def _window(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The pane's window: refuses a pane the registry calls busy, switches an idle one."""
    calls: list[dict[str, Any]] = []

    async def fake(workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        pane = agent_messaging.current(kwargs["route_pane_id"])
        if pane is not None and pane.busy:
            return {"ok": True, "result": {"ok": False, "error_code": "pane-busy", "error": "busy", "hold": "mid-turn"}}
        return {"ok": True, "result": {"ok": True, "method": "picker", "paneId": kwargs["route_pane_id"]}}

    monkeypatch.setattr(core, "_ui_request", fake)
    return calls


async def _until(check: Any) -> None:
    for _ in range(300):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out")


@pytest.mark.asyncio
async def test_a_busy_pane_is_still_refused_without_when_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    _window(monkeypatch)
    agent_messaging.set_busy("pc", True, "running")
    result = await pane_model_tool.cli_set_model("child", "opus", _ctx())
    assert result["error_code"] == "pane-busy"
    assert pmq._pending == {}


@pytest.mark.asyncio
async def test_when_idle_waits_for_the_turn_then_switches_persists_and_audits(
    monkeypatch: pytest.MonkeyPatch, recorded: dict[str, list[Any]], events: list[dict[str, Any]],
) -> None:
    calls = _window(monkeypatch)
    agent_messaging.set_busy("pc", True, "running")
    result = await pane_model_tool.cli_set_model("child", "opus", _ctx(), when_idle=True)
    assert result == {"ok": True, "queued": True, "target": "alpha/child", "pane_id": "pc", "model": "opus"}
    await asyncio.sleep(0.1)
    assert len(calls) == 1 and recorded["saved"] == []  # no time limit, no switch while busy
    assert events[-1]["state"] == "queued" and events[-1]["origin"] == "agent"
    assert events[-1]["pane_name"] == "child" and events[-1]["label"]
    agent_messaging.set_busy("pc", False, "idle")
    await _until(lambda: pmq._pending == {})
    assert len(calls) == 2
    assert recorded["saved"] == [{"workspace_path": "/ws/alpha", "pane_id": "pc", "model": "opus", "effort": ""}]
    assert len(recorded["audited"]) == 1
    assert [e["state"] for e in events] == ["queued", "switched"]


@pytest.mark.asyncio
async def test_a_restart_refused_while_the_badge_still_says_running_keeps_waiting(
    monkeypatch: pytest.MonkeyPatch, events: list[dict[str, Any]],
) -> None:
    """The messaging gate can read the pane idle a moment before its badge drops
    RUNNING; the restart refuses that (restart-busy), and the wait goes on."""
    answers = [{"ok": False, "error_code": "pane-busy", "error": "busy", "hold": "mid-turn"},
               {"ok": False, "error_code": "restart-busy", "error": "busy"},
               {"ok": True, "method": "restart", "paneId": "pc"}]

    async def fake(workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        return {"ok": True, "result": answers.pop(0)}

    monkeypatch.setattr(core, "_ui_request", fake)
    agent_messaging.set_busy("pc", True, "running")
    await pane_model_tool.cli_set_model("child", "opus", _ctx(), when_idle=True)
    agent_messaging.set_busy("pc", False, "idle")
    await _until(lambda: pmq._pending == {})
    assert answers == [] and [e["state"] for e in events] == ["queued", "switched"]


@pytest.mark.asyncio
async def test_when_idle_lets_an_agent_queue_its_own_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _window(monkeypatch)
    agent_messaging.set_busy("pa", True, "running")
    result = await pane_model_tool.cli_set_model("commander", "sonnet", _ctx("pa"), when_idle=True)
    assert result["queued"] is True and calls == []
    agent_messaging.set_busy("pa", False, "idle")
    await _until(lambda: pmq._pending == {})
    assert calls[0]["args"]["model"] == "sonnet"


@pytest.mark.asyncio
async def test_a_model_the_cli_cannot_take_is_refused_before_the_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    _window(monkeypatch)
    agent_messaging.set_busy("pc", True, "running")
    result = await pane_model_tool.cli_set_model("child", "opus --dangerous", _ctx(), when_idle=True)
    assert result["error_code"] == "model-unsupported" and pmq._pending == {}


@pytest.mark.asyncio
async def test_a_newer_request_replaces_the_older_and_tells_it(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _window(monkeypatch)
    agent_messaging.set_busy("pc", True, "running")
    told: list[str] = []

    async def notify(outcome: str, detail: dict[str, Any]) -> None:
        told.append(outcome)

    pane = agent_messaging.current("pc")
    await pane_model_tool.queue_pane_model(pane, "opus", "", caller=None, who="telegram:a", source="channel",
                                           origin="chat", notify=notify)
    await pane_model_tool.cli_set_model("child", "sonnet", _ctx(), when_idle=True)
    assert told == ["replaced"]
    assert pmq.get("pc").model == "sonnet"
    agent_messaging.set_busy("pc", False, "idle")
    await _until(lambda: pmq._pending == {})
    assert [c["args"]["model"] for c in calls[1:]] == ["sonnet"]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["closed", "cli", "stopped"])
async def test_a_wait_is_dropped_when_its_pane_changes(
    monkeypatch: pytest.MonkeyPatch, events: list[dict[str, Any]], change: str,
) -> None:
    calls = _window(monkeypatch)
    agent_messaging.set_busy("pc", True, "running")
    await pane_model_tool.cli_set_model("child", "opus", _ctx(), when_idle=True)
    if change == "closed":
        agent_messaging.unregister("pc")
    elif change == "cli":
        agent_messaging.current("pc").agent_key = "codex"
    else:
        agent_messaging.set_busy("pc", False, "exited")
    await _until(lambda: pmq._pending == {})
    assert len(calls) == 1
    assert events[-1]["state"] == "cleared"
    assert events[-1]["reason"] == {"closed": "gone", "cli": "cli-changed", "stopped": "ended"}[change]


class Session:
    navide_window = True
    ui_bus_ready = True

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def _ws(message: str, **payload: Any) -> dict[str, Any]:
    session = Session()
    await pane_model_ws.HANDLERS[message](session, "id", message, payload)
    return session.sent[-1]["payload"]


@pytest.mark.asyncio
async def test_the_chip_queues_on_a_busy_pane_and_cancels(
    monkeypatch: pytest.MonkeyPatch, events: list[dict[str, Any]],
) -> None:
    calls = _window(monkeypatch)
    monkeypatch.setattr(pane_model_tool, "pane_model_info", lambda pid: {"agent_key": "claude", "model": "sonnet"})
    agent_messaging.set_busy("pc", True, "running")
    assert (await _ws("pane.set_model", pane_id="pc", model="opus"))["error_code"] == "pane-busy"
    answer = await _ws("pane.set_model", pane_id="pc", model="opus", when_idle=True)
    assert answer["ok"] is True and answer["queued"] is True
    assert events[-1]["origin"] == "window" and events[-1]["who"] == "user"
    assert (await _ws("pane.model_options", pane_id="pc"))["queued"]["model"] == "opus"
    assert (await _ws("pane.cancel_model_switch", pane_id="pc")) == {"ok": True, "cancelled": True}
    assert events[-1]["state"] == "cancelled" and events[-1]["by"] == "window"
    assert (await _ws("pane.model_options", pane_id="pc"))["queued"] is None
    assert (await _ws("pane.cancel_model_switch", pane_id="pc")) == {"ok": True, "cancelled": False}
    agent_messaging.set_busy("pc", False, "idle")
    await asyncio.sleep(0.05)
    assert len(calls) == 2  # the two refused asks; nothing after the cancel


@pytest.mark.asyncio
async def test_an_idle_pane_switches_at_once_even_with_when_idle(
    monkeypatch: pytest.MonkeyPatch, events: list[dict[str, Any]],
) -> None:
    _window(monkeypatch)
    answer = await _ws("pane.set_model", pane_id="pc", model="opus", when_idle=True)
    assert answer["ok"] is True and "queued" not in answer and events == []
