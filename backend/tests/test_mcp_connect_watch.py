"""A pane whose CLI never reached /plan-mcp is noticed (mcp_connect_watch).

2026-11-12: thirteen claude panes gave up their navide MCP connection during
a mass restore and nothing in Navide knew — the backend kept no record of
whether a pane's CLI had ever connected.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, mcp_connect_watch as watch
from agent_team_backend.mcp_server import server as plan_mcp, wiring as plan_mcp_wiring


@pytest.fixture(autouse=True)
def _clean() -> Any:
    agent_messaging._reset_for_test()
    watch._reset_for_test()
    yield
    agent_messaging._reset_for_test()
    watch._reset_for_test()


def _pane(pane_id: str = "p1", agent: str = "claude", *, realized: bool = True, wired: bool = True,
          status: str = "idle") -> None:
    agent_messaging.register(pane_id, f"name-{pane_id}", "/ws", agent, realized=realized)
    if wired:
        plan_mcp_wiring.caller_token(pane_id)
    agent_messaging.set_busy(pane_id, False, status)


def _connect(pane_id: str) -> None:
    """A /plan-mcp request carrying the pane's credential."""
    params = {"pane": pane_id, "t": plan_mcp_wiring.caller_token(pane_id)}
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))
    plan_mcp._resolve_caller(ctx)


def test_an_accepted_credential_records_the_connection() -> None:
    _pane()
    assert watch.last_connect("p1") is None

    _connect("p1")

    assert watch.last_connect("p1") is not None


def test_a_pane_up_three_minutes_without_a_connection_is_reported_once() -> None:
    _pane()
    assert watch.sweep(now=1000.0) == []
    assert watch.sweep(now=1000.0 + 179) == []
    assert watch.state("p1", now=1000.0 + 179) == ""

    newly = watch.sweep(now=1000.0 + 181)

    assert [e.pane_id for e in newly] == ["p1"]
    assert watch.state("p1", now=1000.0 + 181) == watch.STATE_NEVER_CONNECTED
    assert watch.sweep(now=1000.0 + 300) == []


def test_a_late_connection_clears_the_state() -> None:
    _pane()
    watch.sweep(now=0.0)
    watch.sweep(now=200.0)
    assert watch.state("p1", now=200.0) == watch.STATE_NEVER_CONNECTED

    _connect("p1")

    assert watch.state("p1", now=200.0) == ""


def test_the_clock_starts_when_the_cli_is_up_not_at_spawn() -> None:
    _pane(status="starting")
    watch.sweep(now=0.0)
    agent_messaging.set_busy("p1", False, "idle")
    watch.sweep(now=500.0)

    assert watch.state("p1", now=600.0) == ""
    assert watch.state("p1", now=681.0) == watch.STATE_NEVER_CONNECTED


def test_a_connection_under_a_former_id_counts() -> None:
    _pane("old")
    _connect("old")
    agent_messaging.unregister("old")
    _pane("new")
    agent_messaging.add_aliases("new", ["old"], "/ws")
    watch.sweep(now=0.0)

    assert watch.sweep(now=500.0) == []


@pytest.mark.parametrize("pane_id, kwargs", [
    ("q-aider", {"agent": "aider"}),        # not a vendor that dials at startup
    ("q-placeholder", {"realized": False}),  # a restore placeholder runs nothing
    ("q-unwired", {"wired": False}),         # no navide wiring to connect with
])
def test_panes_that_are_not_judged(pane_id: str, kwargs: dict[str, Any]) -> None:
    # Own ids: wiring tokens are process-wide, and one minted for "p1" by
    # another test would make an "unwired" p1 look wired.
    _pane(pane_id, **kwargs)
    watch.sweep(now=0.0)

    assert watch.sweep(now=500.0) == []
    assert watch.state(pane_id, now=500.0) == ""


@pytest.mark.asyncio
async def test_status_and_targets_report_it(monkeypatch: pytest.MonkeyPatch) -> None:
    _pane()
    monkeypatch.setattr(watch, "state", lambda pane_id, now=None: watch.STATE_NEVER_CONNECTED)
    entry = agent_messaging.current("p1")

    view = plan_mcp._target_view(entry, True)

    assert view["mcp"] == watch.STATE_NEVER_CONNECTED


def test_a_connected_target_carries_no_mcp_key() -> None:
    _pane()
    _connect("p1")

    assert "mcp" not in plan_mcp._target_view(agent_messaging.current("p1"), True)


@pytest.mark.asyncio
async def test_run_hands_each_new_pane_to_the_notifier(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    told: list[str] = []
    entry = agent_messaging.RegisteredPane(pane_id="p9", name="n9", workspace_path="/ws", agent_key="claude")
    sweeps = iter([[entry], []])
    monkeypatch.setattr(watch, "SWEEP_INTERVAL_S", 0)
    monkeypatch.setattr(watch, "sweep", lambda: next(sweeps, []))

    async def notify(e: agent_messaging.RegisteredPane) -> None:
        told.append(e.name)

    task = asyncio.create_task(watch.run(notify))
    for _ in range(5):
        await asyncio.sleep(0)
    task.cancel()

    assert told == ["n9"]


@pytest.mark.parametrize("lang", ["zh-TW", "en-US", "ja-JP", "zh-CN", "ko-KR", "es-ES",
                                  "fr-FR", "de-DE", "pt-BR", "ru-RU", "vi-VN"])
def test_the_chat_notice_exists_in_every_language(lang: str) -> None:
    from agent_team_backend.channels import quick_menu

    text = quick_menu.text(lang, "mcp_never_connected", pane="開發-甲")
    assert "開發-甲" in text and "/mcp" in text


@pytest.mark.asyncio
async def test_the_notifier_tells_the_windows_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend import app
    from agent_team_backend import channels

    events: list[dict[str, Any]] = []
    chats: list[str] = []
    scopes: list[tuple[str, str, str]] = []

    async def broadcast(event: dict[str, Any]) -> None:
        events.append(event)

    class Manager:
        async def notify_mcp_never_connected(self, pane: str, pane_id: str, workspace_path: str,
                                             parent_pane_id: str) -> None:
            chats.append(pane)
            scopes.append((pane_id, workspace_path, parent_pane_id))

    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    entry = agent_messaging.RegisteredPane(pane_id="p9", name="n9", workspace_path="/ws", agent_key="claude")

    await app._notify_mcp_never_connected(entry)

    assert events[0]["type"] == "mcp.never_connected"
    assert events[0]["payload"] == {"pane_id": "p9", "name": "n9", "workspace_path": "/ws", "agent_key": "claude"}
    # The chats wait until Navide's automatic reconnects have all failed.
    assert chats == []

    await app._notify_mcp_gave_up(entry, watch.STATE_NEVER_CONNECTED)

    assert chats == ["n9"]
    assert scopes == [("p9", "/ws", "")]


def test_a_reported_pane_that_connects_is_cleared_once() -> None:
    _pane()
    watch.sweep(now=0.0)
    assert [e.pane_id for e in watch.sweep(now=200.0)] == ["p1"]
    _connect("p1")

    watch.sweep(now=230.0)

    assert watch.take_cleared() == ["p1"]
    assert watch.take_cleared() == []


# ── connected, then dropped (2026-11-15) ─────────────────────────────────────
# The loop stalled 360 s and 188 s; Claude Code's GET stream to /plan-mcp
# broke, its five reconnect attempts failed and it gave up. 65 of 66 panes sat
# without Navide tools and the watch, which knew only that they had connected
# once, said nothing.


def _connected_with_stream(pane_id: str = "p1") -> None:
    _pane(pane_id)
    _connect(pane_id)
    watch.stream_opened(pane_id)


def test_a_pane_whose_stream_closed_and_never_came_back_is_disconnected_once() -> None:
    _connected_with_stream()
    watch.stream_closed("p1", now=1000.0)
    assert watch.sweep_dropped(now=1000.0 + 89) == []
    assert watch.state("p1", now=1000.0 + 89) == ""

    newly = watch.sweep_dropped(now=1000.0 + 91)

    assert [e.pane_id for e in newly] == ["p1"]
    assert watch.state("p1", now=1000.0 + 91) == watch.STATE_DISCONNECTED
    assert watch.sweep_dropped(now=1000.0 + 300) == []
    # Not mistaken for never-connected: that sweep stays silent.
    assert watch.sweep(now=1000.0 + 300) == []


def test_an_open_stream_is_connected_however_long_it_lasts() -> None:
    _connected_with_stream()

    assert watch.sweep_dropped(now=10_000.0) == []
    assert watch.state("p1", now=10_000.0) == ""


def test_a_reconnected_stream_or_any_request_clears_it() -> None:
    _connected_with_stream()
    watch.stream_closed("p1", now=0.0)
    assert watch.sweep_dropped(now=100.0) != []

    watch.stream_opened("p1")
    watch.sweep_dropped(now=130.0)

    assert watch.state("p1", now=130.0) == ""
    assert watch.take_cleared() == ["p1"]

    watch.stream_closed("p1", now=200.0)
    _connect("p1")  # a tool call: the CLI is still talking to us
    assert watch.state("p1", now=400.0) == ""


def test_one_of_two_streams_closing_is_not_a_drop() -> None:
    _connected_with_stream()
    watch.stream_opened("p1")
    watch.stream_closed("p1", now=0.0)

    assert watch.state("p1", now=500.0) == ""


def test_a_stream_closed_in_a_long_stall_is_judged_after_the_short_grace() -> None:
    _connected_with_stream("p1")
    _connected_with_stream("p2")
    # A 360 s stall ending at t=1360; p1's stream is torn down when it ends.
    watch.note_stall(360.0, now=1360.0)
    watch.stream_closed("p1", now=1361.0)
    watch.stream_closed("p2", now=5000.0)  # long after: the ordinary grace

    assert watch.state("p1", now=1361.0 + watch.DROPPED_AFTER_STALL_S + 1) == watch.STATE_DISCONNECTED
    assert watch.state("p2", now=5000.0 + watch.DROPPED_AFTER_STALL_S + 1) == ""


def test_a_short_stall_changes_nothing() -> None:
    _connected_with_stream()
    watch.note_stall(watch.STALL_RECHECK_S - 1, now=100.0)
    watch.stream_closed("p1", now=100.0)

    assert watch.state("p1", now=100.0 + watch.DROPPED_AFTER_STALL_S + 1) == ""


def test_a_drop_under_a_former_id_counts() -> None:
    _connected_with_stream("old")
    watch.stream_closed("old", now=0.0)
    agent_messaging.unregister("old")
    _pane("new")
    agent_messaging.add_aliases("new", ["old"], "/ws")

    assert [e.pane_id for e in watch.sweep_dropped(now=500.0)] == ["new"]


@pytest.mark.asyncio
async def test_the_endpoint_counts_a_pane_get_as_its_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    _pane()
    seen: list[int] = []

    class Manager:
        async def handle_request(self, scope: Any, receive: Any, send: Any) -> None:
            seen.append(watch._open_streams.get("p1", 0))

    import asyncio

    runner = plan_mcp._Runner(Manager(), asyncio.get_running_loop().create_future(), asyncio.Event(), asyncio.Event())
    runner.ready.set()
    monkeypatch.setattr(plan_mcp, "_runner", runner)
    monkeypatch.setattr(plan_mcp, "_runner_stopped", lambda r: False)
    query = f"pane=p1&t={plan_mcp_wiring.caller_token('p1')}".encode()
    closed_after: list[bool] = []
    for method in ("GET", "POST"):
        scope = {"type": "http", "method": method, "path": "/plan-mcp", "query_string": query, "headers": []}
        await plan_mcp.asgi_app(scope, None, None)
        closed_after.append("p1" in watch._closed_at)

    assert seen == [1, 0]
    # The GET ending is its stream closing; the POST after it is the CLI
    # still talking, which clears that.
    assert closed_after == [True, False]
    runner.task.cancel()


@pytest.mark.asyncio
async def test_the_disconnect_notifier_tells_the_windows_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend import app
    from agent_team_backend import channels

    events: list[dict[str, Any]] = []
    chats: list[str] = []
    scopes: list[tuple[str, str, str]] = []

    async def broadcast(event: dict[str, Any]) -> None:
        events.append(event)

    class Manager:
        async def notify_mcp_disconnected(self, pane: str, pane_id: str, workspace_path: str,
                                          parent_pane_id: str) -> None:
            chats.append(pane)
            scopes.append((pane_id, workspace_path, parent_pane_id))

    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    entry = agent_messaging.RegisteredPane(pane_id="p9", name="n9", workspace_path="/ws", agent_key="claude")

    await app._notify_mcp_disconnected(entry)

    assert events[0]["type"] == "mcp.disconnected"
    assert events[0]["payload"]["pane_id"] == "p9"
    assert chats == []

    await app._notify_mcp_gave_up(entry, watch.STATE_DISCONNECTED)

    assert chats == ["n9"]
    assert scopes == [("p9", "/ws", "")]


@pytest.mark.asyncio
async def test_run_hands_a_dropped_pane_to_its_notifier(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    told: list[str] = []
    entry = agent_messaging.RegisteredPane(pane_id="p9", name="n9", workspace_path="/ws", agent_key="claude")
    drops = iter([[entry], []])
    monkeypatch.setattr(watch, "SWEEP_INTERVAL_S", 0)
    monkeypatch.setattr(watch, "sweep", lambda: [])
    monkeypatch.setattr(watch, "sweep_dropped", lambda: next(drops, []))

    async def ignore(e: Any) -> None:
        pass

    async def dropped(e: agent_messaging.RegisteredPane) -> None:
        told.append(e.name)

    task = asyncio.create_task(watch.run(ignore, None, dropped))
    for _ in range(10):
        await asyncio.sleep(0)
    task.cancel()

    assert told == ["n9"]


@pytest.mark.parametrize("lang", ["zh-TW", "en-US", "ja-JP", "zh-CN", "ko-KR", "es-ES",
                                  "fr-FR", "de-DE", "pt-BR", "ru-RU", "vi-VN"])
def test_the_disconnect_chat_notice_exists_in_every_language(lang: str) -> None:
    from agent_team_backend.channels import quick_menu

    text = quick_menu.text(lang, "mcp_disconnected", pane="開發-甲")
    assert "開發-甲" in text and "/mcp reconnect navide" in text


# ---- reconnecting without the user (2026-11-22) -----------------------------
# A pane's navide MCP dropped; neither the pane nor its commander could run
# /mcp reconnect navide, and only the user's Reconnect click brought it back.


def _dropped_pane(pane_id: str = "p1", status: str = "idle") -> None:
    _connected_with_stream(pane_id)
    agent_messaging.set_busy(pane_id, status == "running", status)
    watch.stream_closed(pane_id, now=1000.0)


def test_a_dropped_idle_pane_is_due_an_automatic_reconnect() -> None:
    _dropped_pane()
    assert watch.due_reconnects(now=1000.0 + 89) == []

    due = watch.due_reconnects(now=1000.0 + 91)

    assert [e.pane_id for e in due] == ["p1"]


def test_a_never_connected_pane_is_due_too() -> None:
    _pane()
    watch.sweep(now=0.0)
    assert [e.pane_id for e in watch.due_reconnects(now=200.0)] == ["p1"]


def test_a_busy_pane_waits_for_its_turn_to_end() -> None:
    _dropped_pane(status="running")
    assert watch.due_reconnects(now=1000.0 + 91) == []

    agent_messaging.set_busy("p1", False, "idle")

    assert [e.pane_id for e in watch.due_reconnects(now=1000.0 + 92)] == ["p1"]


def test_a_pane_whose_window_is_offline_is_not_due() -> None:
    _dropped_pane()
    agent_messaging.current("p1").offline_since = 1.0
    assert watch.due_reconnects(now=1000.0 + 91) == []


def test_tries_are_spaced_and_capped() -> None:
    _dropped_pane()
    t = 1000.0 + 91
    for _ in range(watch.AUTO_RECONNECT_MAX_TRIES):
        assert [e.pane_id for e in watch.due_reconnects(now=t)] == ["p1"]
        watch.note_reconnect_sent("p1", now=t)
        assert watch.due_reconnects(now=t + watch.AUTO_RECONNECT_RETRY_S - 1) == []
        t += watch.AUTO_RECONNECT_RETRY_S

    # Out of tries: left to the user's Reconnect, never typed in forever.
    assert watch.due_reconnects(now=t + 10_000) == []


def test_a_try_the_window_did_not_type_in_is_not_counted() -> None:
    _dropped_pane()
    t = 1000.0 + 91
    for _ in range(watch.AUTO_RECONNECT_MAX_TRIES + 2):
        assert [e.pane_id for e in watch.due_reconnects(now=t)] == ["p1"]
        t += 1


def test_the_budget_is_fresh_for_the_next_drop() -> None:
    _dropped_pane()
    t = 1000.0 + 91
    for _ in range(watch.AUTO_RECONNECT_MAX_TRIES):
        watch.note_reconnect_sent("p1", now=t)
        t += watch.AUTO_RECONNECT_RETRY_S
    watch.stream_opened("p1")
    assert watch.due_reconnects(now=t) == []  # connected again: budget dropped

    watch.stream_closed("p1", now=t)

    assert [e.pane_id for e in watch.due_reconnects(now=t + 91)] == ["p1"]


@pytest.mark.asyncio
async def test_run_asks_for_each_due_reconnect_and_counts_only_what_went_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    entry = agent_messaging.RegisteredPane(pane_id="p9", name="n9", workspace_path="/ws", agent_key="claude")
    other = agent_messaging.RegisteredPane(pane_id="p8", name="n8", workspace_path="/ws", agent_key="claude")
    rounds = iter([[entry, other], []])
    asked: list[str] = []
    sent: list[str] = []
    monkeypatch.setattr(watch, "SWEEP_INTERVAL_S", 0)
    monkeypatch.setattr(watch, "sweep", lambda: [])
    monkeypatch.setattr(watch, "sweep_dropped", lambda: [])
    monkeypatch.setattr(watch, "due_reconnects", lambda: next(rounds, []))
    monkeypatch.setattr(watch, "note_reconnect_sent", lambda pane_id: sent.append(pane_id))

    async def ignore(e: Any) -> None:
        pass

    async def reconnect(e: agent_messaging.RegisteredPane) -> bool:
        asked.append(e.pane_id)
        return e.pane_id == "p9"

    task = asyncio.create_task(watch.run(ignore, None, ignore, reconnect))
    for _ in range(10):
        await asyncio.sleep(0)
    task.cancel()

    assert asked == ["p9", "p8"]
    assert sent == ["p9"]


@pytest.mark.asyncio
async def test_the_reconnect_request_goes_to_the_panes_own_window(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend import app

    calls: list[dict[str, Any]] = []

    async def fake_ui_request(workspace_path: str, op: str, **kw: Any) -> dict[str, Any]:
        calls.append({"workspace_path": workspace_path, "op": op, **kw})
        return {"ok": True, "result": {"sent": True}}

    monkeypatch.setattr(plan_mcp, "_ui_request", fake_ui_request)
    entry = agent_messaging.RegisteredPane(pane_id="p9", name="n9", workspace_path="/ws", agent_key="claude")

    assert await app._auto_reconnect_mcp(entry) is True
    (call,) = calls
    assert call["action"] == "ui.pane.reconnectMcp"
    assert call["args"] == {"paneId": "p9", "auto": True}
    assert call["route_pane_id"] == "p9"
    assert call["workspace_path"] == "/ws"


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [
    {"ok": True, "result": {"sent": False, "reason": "busy"}},
    {"ok": False, "error": "no window", "error_code": "ui_timeout"},
])
async def test_a_reconnect_the_window_did_not_type_is_not_counted(
    monkeypatch: pytest.MonkeyPatch, reply: dict[str, Any]
) -> None:
    from agent_team_backend import app

    async def fake_ui_request(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return reply

    monkeypatch.setattr(plan_mcp, "_ui_request", fake_ui_request)
    entry = agent_messaging.RegisteredPane(pane_id="p9", name="n9", workspace_path="/ws", agent_key="claude")

    assert await app._auto_reconnect_mcp(entry) is False


# ---- telling the pane's own MCP from its window (2026-11-22) ----------------
# Two reports from one pane contradicted each other ("reconnecting", then
# "the connection is fine"): nothing said which connection either meant.


def test_a_flagged_pane_says_which_link_is_down() -> None:
    import time as _time

    _dropped_pane()
    # state() reads the real clock: drop the stream far enough in the past.
    watch._closed_at["p1"] = _time.monotonic() - 1000
    view = plan_mcp._target_view(agent_messaging.current("p1"), True)

    assert view["mcp"] == watch.STATE_DISCONNECTED
    assert view["offline"] is False
    detail = view["mcp_detail"]
    assert "tool server" in detail and "window" in detail
    assert "ui.pane.reconnectMcp" in detail


def test_a_connected_pane_carries_no_mcp_detail() -> None:
    _connected_with_stream()
    view = plan_mcp._target_view(agent_messaging.current("p1"), True)
    assert "mcp" not in view and "mcp_detail" not in view


def test_the_server_instructions_tell_the_two_disconnections_apart() -> None:
    """Read at session start, so the pane still has it after its tools vanish."""
    text = " ".join((plan_mcp.server.instructions or "").split())
    assert "Your own Navide connection" in text
    assert "target-offline" in text
    assert "/mcp reconnect navide" in text
    assert "ui.pane.reconnectMcp" in text


# ── 2026-11-26: retry only once the backend recovered; log and announce ─────
# IDA, load 88, 85 panes: a pane dropped its navide MCP after the loop stalled,
# backend.log said nothing, and nothing told anyone it came back.


def test_no_try_is_spent_while_the_endpoint_is_reported_down(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend.mcp_server import health

    health._reset_for_tests()
    monkeypatch.setattr(health, "_probe_state", "down")
    _dropped_pane()
    assert watch.due_reconnects(now=1000.0 + 91) == []
    assert watch.auto_tries("p1") == 0
    monkeypatch.setattr(health, "_probe_state", "ok")
    assert [e.pane_id for e in watch.due_reconnects(now=1000.0 + 92)] == ["p1"]


def test_no_try_right_after_a_long_stall() -> None:
    _dropped_pane()
    watch.note_stall(20.0, now=1080.0)
    assert watch.due_reconnects(now=1080.0 + watch.RECOVERY_SETTLE_S - 1) == []
    assert [e.pane_id for e in watch.due_reconnects(now=1080.0 + watch.RECOVERY_SETTLE_S + 1)] == ["p1"]


def test_a_disconnect_is_written_to_the_backend_log(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    _dropped_pane()
    with caplog.at_level(logging.WARNING, logger="agent_team_backend.mcp_connect_watch"):
        watch.sweep_dropped(now=1000.0 + 91)
    assert "event=pane_disconnected pane=p1" in caplog.text
    assert "stream_closed_s_ago=91" in caplog.text


@pytest.mark.asyncio
async def test_a_pane_back_after_an_automatic_try_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    import asyncio
    import logging

    watch.note_reconnect_sent("p9")
    rounds = iter([["p9"], []])
    monkeypatch.setattr(watch, "SWEEP_INTERVAL_S", 0)
    monkeypatch.setattr(watch, "sweep", lambda: [])
    monkeypatch.setattr(watch, "sweep_dropped", lambda: [])
    monkeypatch.setattr(watch, "due_reconnects", lambda: [])
    monkeypatch.setattr(watch, "take_cleared", lambda: next(rounds, []))
    cleared: list[str] = []

    async def ignore(*_a: Any) -> None:
        pass

    async def on_cleared(pane_id: str) -> None:
        cleared.append(pane_id)

    with caplog.at_level(logging.INFO, logger="agent_team_backend.mcp_connect_watch"):
        task = asyncio.create_task(watch.run(ignore, on_cleared, ignore, None, ignore))
        for _ in range(10):
            await asyncio.sleep(0)
        task.cancel()
    assert cleared == ["p9"]
    assert "event=pane_auto_reconnected pane=p9 tries=1" in caplog.text


@pytest.mark.parametrize("lang", ["zh-TW", "en-US", "ja-JP", "zh-CN", "ko-KR", "es-ES", "fr-FR", "de-DE",
                                  "pt-BR", "ru-RU", "vi-VN"])
def test_the_give_up_notices_say_the_automatic_tries_failed(lang: str) -> None:
    from agent_team_backend.channels import quick_menu

    for key in ("mcp_never_connected", "mcp_disconnected"):
        text = quick_menu.text(lang, key, pane="Pane-X")
        assert "Pane-X" in text and str(watch.AUTO_RECONNECT_MAX_TRIES) in text
    assert quick_menu.text(lang, "mcp_endpoint_down")


# ── 2026-12-01: restarts were reported as drops; chats only when the user must act ──
# Five chat notices in two days ("lost its connection ... the backend was
# stalled"), each 3-25 s after a pane's CLI was respawned, none after a stall:
# the new CLI was judged by the stream its predecessor had closed long before.


def test_a_restarted_cli_is_not_judged_by_its_predecessors_stream() -> None:
    _connected_with_stream()
    watch.stream_closed("p1", now=0.0)
    # 1132 s later the pane's CLI is respawned (claude --resume) ...
    watch.cli_started("p1")

    # ... and 25 s after that it has not connected yet: that is starting, not a drop.
    assert watch.sweep_dropped(now=1157.0) == []
    assert watch.state("p1", now=1157.0) == ""
    # It is judged like any new CLI: flagged only after the never-connected grace.
    watch.sweep(now=1132.0)
    assert watch.state("p1", now=1132.0 + watch.NEVER_CONNECTED_AFTER_S - 1) == ""
    assert watch.state("p1", now=1132.0 + watch.NEVER_CONNECTED_AFTER_S + 1) == watch.STATE_NEVER_CONNECTED


def test_a_restart_under_a_new_id_forgets_the_former_ids_stream_too() -> None:
    _connected_with_stream("old")
    watch.stream_closed("old", now=0.0)
    agent_messaging.unregister("old")
    _pane("new")
    agent_messaging.add_aliases("new", ["old"], "/ws")

    watch.cli_started("new")

    assert watch.sweep_dropped(now=5432.0) == []


def test_a_pane_flagged_before_its_restart_loses_its_badge() -> None:
    _dropped_pane()
    assert watch.sweep_dropped(now=1000.0 + 91) != []

    watch.cli_started("p1")

    assert watch.take_cleared() == ["p1"]


def test_the_chats_hear_only_once_every_automatic_try_failed() -> None:
    _dropped_pane()
    t = 1000.0 + 91
    for _ in range(watch.AUTO_RECONNECT_MAX_TRIES):
        assert watch.sweep_given_up(now=t) == []
        assert [e.pane_id for e in watch.due_reconnects(now=t)] == ["p1"]
        watch.note_reconnect_sent("p1", now=t)
        t += watch.AUTO_RECONNECT_RETRY_S
    # The last try gets its full interval to work before the user is told.
    assert watch.sweep_given_up(now=t - 1) == []

    gave_up = watch.sweep_given_up(now=t)

    assert [(e.pane_id, s) for e, s in gave_up] == [("p1", watch.STATE_DISCONNECTED)]
    assert watch.sweep_given_up(now=t + 600) == []  # once per episode


@pytest.mark.asyncio
async def test_run_tells_the_chats_after_failed_tries_and_never_after_a_working_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import time as _time

    from agent_team_backend.mcp_server import health

    health._reset_for_tests()
    monkeypatch.setattr(watch, "SWEEP_INTERVAL_S", 0)
    monkeypatch.setattr(watch, "AUTO_RECONNECT_RETRY_S", 0.0)
    _dropped_pane("fails")
    _dropped_pane("works")
    for pane_id in ("fails", "works"):
        watch._closed_at[pane_id] = _time.monotonic() - 1000  # state() reads the real clock
    given_up: list[tuple[str, str]] = []
    window: list[str] = []

    async def on_window(e: Any) -> None:
        window.append(e.pane_id)

    async def on_cleared(pane_id: str) -> None:
        pass

    async def reconnect(e: agent_messaging.RegisteredPane) -> bool:
        if e.pane_id == "works":
            watch.stream_opened("works")  # the typed /mcp reconnect navide brought it back
        return True

    async def on_given_up(e: agent_messaging.RegisteredPane, state: str) -> None:
        given_up.append((e.pane_id, state))

    task = asyncio.create_task(watch.run(on_window, on_cleared, on_window, reconnect, on_given_up))
    for _ in range(200):
        await asyncio.sleep(0)
        if given_up:
            break
    task.cancel()

    assert sorted(window) == ["fails", "works"]  # the window hears at once
    assert watch.auto_tries("fails") == watch.AUTO_RECONNECT_MAX_TRIES
    assert given_up == [("fails", watch.STATE_DISCONNECTED)]  # the chats only for the one that failed


@pytest.mark.parametrize("status", ["exited", "error"])
def test_a_pane_whose_cli_ended_is_not_flagged_or_reconnected(
    status: str, caplog: pytest.LogCaptureFixture,
) -> None:
    # 2026-12-06 (0.2.54 G): four panes whose CLI had ended were logged as
    # "MCP disconnected" 90 s after the process took its stream with it, which
    # sent the investigation after the MCP link instead of the exit.
    import logging

    _dropped_pane(status=status)
    with caplog.at_level(logging.INFO, logger="agent_team_backend.mcp_connect_watch"):
        assert watch.sweep_dropped(now=1000.0 + 91) == []
        assert watch.sweep_dropped(now=1000.0 + 200) == []
    assert watch.state("p1", now=1000.0 + 91) == ""
    assert watch.due_reconnects(now=1000.0 + 91) == []
    assert watch.sweep_given_up(now=1000.0 + 1000) == []
    assert caplog.text.count("cli_exited=true") == 1
    assert "event=pane_disconnected pane=p1" in caplog.text


def test_a_flagged_pane_whose_cli_then_ends_loses_its_badge() -> None:
    _dropped_pane()
    assert [e.pane_id for e in watch.sweep_dropped(now=1000.0 + 91)] == ["p1"]
    agent_messaging.set_busy("p1", False, "exited")

    assert watch.sweep_dropped(now=1000.0 + 120) == []
    assert watch.take_cleared() == ["p1"]


def test_a_live_pane_disconnect_says_its_cli_is_running(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    _dropped_pane()
    with caplog.at_level(logging.WARNING, logger="agent_team_backend.mcp_connect_watch"):
        watch.sweep_dropped(now=1000.0 + 91)
    assert "cli_exited=false" in caplog.text
