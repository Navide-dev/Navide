"""Waking a cold-restore placeholder from MCP.

A pane the window restored but never opened is registered (so it stays
addressable) with ``realized=False``: no PTY, busy forever, and a message for
it parks until someone clicks it. These tests pin the three MCP faces of that:
cli_list_targets says so, cli_send can open it first (``open_target``) or warn
that it did not, and cli_open_agent(pane_id=...) reopens it without spawning a
``<name>-2``. The renderer answers ``ui.pane.open`` over the ui.invoke pair,
which the tests stand in for.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app
from agent_team_backend.mcp_server import (
    server as plan_mcp,
    wiring as plan_mcp_wiring,
)

REMOTE_DEVICE = "11111111-2222-3333-4444-555555555555"


@pytest.fixture(autouse=True)
def _clean_registry() -> Any:
    agent_messaging._reset_for_test()
    plan_mcp._ui_invoke_pending.pending.clear()
    plan_mcp._mcp_message_status.clear()
    yield
    agent_messaging._reset_for_test()
    plan_mcp._ui_invoke_pending.pending.clear()
    plan_mcp._mcp_message_status.clear()


class _Window:
    def __init__(self) -> None:
        self.dead = False


def _pane_ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": plan_mcp_wiring.caller_token(pane_id)}
    return SimpleNamespace(
        request_context=SimpleNamespace(request=SimpleNamespace(query_params=params))
    )


#: The one window every seeded pane is mirrored by.
_window = _Window()


def _seed() -> _Window:
    """A sender, a live pane and a placeholder, all in one window."""
    window = _window
    agent_messaging.register("pa", "sender", "/ws/alpha", agent_key="claude", owner=window)
    agent_messaging.register("pb", "live", "/ws/alpha", agent_key="codex", owner=window)
    agent_messaging.register(
        "pc", "sleeper", "/ws/alpha", agent_key="claude", owner=window, realized=False
    )
    return window


#: ui.invoke.request events addressed at a window.
asked: list[dict[str, Any]] = []


@pytest.fixture
def delivered(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []

    async def fake_broadcast(event: dict[str, Any], **_kwargs: Any) -> None:
        if event.get("type") == "agent_msg.deliver":
            events.append(event)
        elif event.get("type") == "ui.invoke.request":
            asked.append(event)

    async def fake_unicast_to(session: Any, event: dict[str, Any]) -> bool:
        if session is None or getattr(session, "dead", False):
            return False
        asked.append(event)
        return True

    monkeypatch.setattr(app, "broadcast", fake_broadcast)
    monkeypatch.setattr(app, "unicast_to", fake_unicast_to)
    return events


@pytest.fixture(autouse=True)
def _clear_asked() -> Any:
    asked.clear()
    yield
    asked.clear()


async def _answer_open(result: dict[str, Any], *, register_as: str = "") -> None:
    """Stand in for the window replying to ui.pane.open.

    ``register_as`` mimics what the renderer does on a successful restore
    before it answers: the pane is rebuilt under a fresh id and mirrored back
    with the old id as a former id.
    """
    for _ in range(400):
        keys = list(plan_mcp._ui_invoke_pending.pending)
        if keys:
            if register_as:
                agent_messaging.register(
                    register_as, "sleeper", "/ws/alpha", agent_key="claude", owner=_window
                )
                agent_messaging.add_aliases(register_as, ["pc"], "/ws/alpha")
            plan_mcp.resolve_ui_invoke(keys[0], {"ok": True, "result": result, "error": None})
            return
        await asyncio.sleep(0.005)
    raise AssertionError("no pending ui.pane.open request appeared")


def _open_requests() -> list[dict[str, Any]]:
    return [e["payload"] for e in asked if e["payload"].get("action") == "ui.pane.open"]


# ── cli_list_targets ───────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_list_targets_reports_whether_a_pane_is_opened() -> None:
    _seed()
    result = await plan_mcp.cli_list_targets(_pane_ctx())
    by_name = {t["name"]: t for t in result["targets"]}
    assert by_name["live"]["realized"] is True
    assert by_name["sleeper"]["realized"] is False


# ── cli_send ───────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_send_to_a_placeholder_warns_but_still_parks_the_message(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx(), open_target=False)

    assert result["ok"] is True
    assert result["target_state"] == "not-opened"
    assert "opens it" in result["warning"]
    assert _open_requests() == []
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pc"]


@pytest.mark.asyncio
async def test_send_to_a_placeholder_says_it_was_not_delivered(
    delivered: list[dict[str, Any]],
) -> None:
    """A sender that reads only `ok` took a parked message for a delivered one
    (2026-11-12): the answer now says so in the fields it reads first."""
    _seed()
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx(), open_target=False)

    assert result["delivered"] is False
    assert result["parked"] == "placeholder"
    status = await plan_mcp.cli_check_message(result["msg_key"], _pane_ctx())
    assert status["status"] == "queued"
    assert status["hold"] == {"key": "not-opened"}


@pytest.mark.asyncio
async def test_a_live_target_answer_is_unchanged(delivered: list[dict[str, Any]]) -> None:
    _seed()
    result = await plan_mcp.cli_send("live", "hi", _pane_ctx())

    assert "delivered" not in result and "parked" not in result


@pytest.mark.asyncio
async def test_a_message_parked_ten_minutes_is_reported_once(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx(), open_target=False)
    sent_at = plan_mcp._mcp_message_status[result["msg_key"]]["created_at"]

    assert plan_mcp.take_overdue_parked(sent_at + 599) == []
    overdue = plan_mcp.take_overdue_parked(sent_at + 601)
    assert [o["msg_key"] for o in overdue] == [result["msg_key"]]
    assert overdue[0]["target"].endswith("sleeper")
    assert overdue[0]["origin"] == "pa"
    assert plan_mcp.take_overdue_parked(sent_at + 900) == []


@pytest.mark.asyncio
async def test_a_parked_message_that_went_in_is_not_reported(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx(), open_target=False)
    entry = plan_mcp._mcp_message_status[result["msg_key"]]
    entry["status"] = "delivered"

    assert plan_mcp.take_overdue_parked(entry["created_at"] + 700) == []


@pytest.mark.asyncio
async def test_open_target_opens_the_placeholder_before_delivering(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    task = asyncio.create_task(
        _answer_open({"realized": True, "reason": "opened", "paneId": "pc2"}, register_as="pc2")
    )
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx(), open_target=True)
    await task

    assert result["ok"] is True
    assert result["opened"] == {"realized": True, "reason": "opened"}
    assert "target_state" not in result
    assert "warning" not in result
    # A message's open queues behind the window's cold-restore starting limit.
    (request,) = _open_requests()
    assert request["args"] == {"paneId": "pc", "throttle": True}
    # Delivered to the pane the restore rebuilt, not to the id it replaced —
    # the receiving window no longer has a handle under that one.
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pc2"]


@pytest.mark.asyncio
async def test_open_target_reports_a_fresh_session(
    delivered: list[dict[str, Any]],
) -> None:
    """resumeBehavior=never opens a new session; the sender must learn that the
    agent does not remember anything."""
    _seed()
    task = asyncio.create_task(
        _answer_open({"realized": True, "reason": "fresh", "paneId": "pc2"}, register_as="pc2")
    )
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx(), open_target=True)
    await task

    assert result["ok"] is True
    assert result["opened"] == {"realized": True, "reason": "fresh"}
    assert len(delivered) == 1


@pytest.mark.asyncio
async def test_a_failed_open_parks_the_message_on_the_placeholder(
    delivered: list[dict[str, Any]],
) -> None:
    """A sender that does not check the answer must not lose the message: it
    parks on the placeholder, as a send without open_target does."""
    _seed()
    task = asyncio.create_task(_answer_open({"realized": False, "reason": "cancelled"}))
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx(), open_target=True)
    await task

    assert result["ok"] is True
    assert result["parked"] == "placeholder"
    assert result["target_state"] == "not-opened"
    assert result["open"] == {"realized": False, "reason": "cancelled"}
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pc"]


@pytest.mark.asyncio
async def test_a_send_waits_for_an_answer_and_one_that_did_not_open_is_noted_for_the_reopen(
    monkeypatch: pytest.MonkeyPatch, delivered: list[dict[str, Any]],
) -> None:
    """0.2.59: the sender waits on the target (reply_wait, Q37) and a message
    whose open did not take is noted for auto_reclaim's reopen (Q36). 0.2.60:
    one that said not to open the pane is not."""
    from agent_team_backend import auto_reclaim, reply_wait

    monkeypatch.setattr(reply_wait, "_WAITING", {})
    monkeypatch.setattr(auto_reclaim, "_PARKED", {})
    _seed()
    result = await plan_mcp.cli_send("sleeper", "when you are back", _pane_ctx(), open_target=False)
    assert result["parked"] == "placeholder"
    assert auto_reclaim._PARKED == {}
    # It is on the pane's queue all the same, for when it is opened.
    assert [e["payload"]["content"] for e in delivered] == ["when you are back"]
    assert reply_wait.waiting_pane_ids() == {"pa"}
    task = asyncio.create_task(_answer_open({"realized": False, "reason": "cancelled"}))
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx())
    await task
    assert result["parked"] == "placeholder"
    assert set(auto_reclaim._PARKED) == {"pc"}
    # An ack asks for nothing.
    monkeypatch.setattr(reply_wait, "_WAITING", {})
    await plan_mcp.cli_send("live", "got it", _pane_ctx(), kind="ack")
    assert reply_wait.waiting_pane_ids() == set()


@pytest.mark.asyncio
async def test_a_sender_sees_that_the_pane_was_closed_after_it_sent(
    delivered: list[dict[str, Any]],
) -> None:
    """The pane was open at the send and is a card now: whatever the window
    calls the wait, the message is not delivered and nothing runs there."""
    _seed()
    first = await plan_mcp.cli_send("live", "one", _pane_ctx())
    second = await plan_mcp.cli_send("live", "two", _pane_ctx())
    plan_mcp.record_message_hold(first["msg_key"], {"key": "not-ready"})
    plan_mcp.record_message_hold(second["msg_key"], {"key": "behind", "n": 1})

    async def holds() -> list[Any]:
        found = [await plan_mcp.cli_check_message(s["msg_key"], _pane_ctx()) for s in (first, second)]
        assert [f["status"] for f in found] == ["queued", "queued"]
        return [f["hold"] for f in found]

    assert await holds() == [{"key": "not-ready"}, {"key": "behind", "n": 1}]
    agent_messaging.register("pb", "live", "/ws/alpha", agent_key="codex", owner=_window, realized=False)
    assert await holds() == [{"key": "not-opened"}, {"key": "not-opened"}]
    # The pane's own row (cli_list_targets, cli_get_status) says the same.
    assert plan_mcp._hold_reason_for(first["target"]) == "not-opened"


@pytest.mark.asyncio
async def test_an_ack_does_not_open_the_pane(
    monkeypatch: pytest.MonkeyPatch, delivered: list[dict[str, Any]],
) -> None:
    """It goes to the window's message log and wakes nobody: a reclaimed pane
    stays as it is, now and later, and nothing is said to wait on it."""
    from agent_team_backend import auto_reclaim

    monkeypatch.setattr(auto_reclaim, "_PARKED", {})
    _seed()
    result = await asyncio.wait_for(
        plan_mcp.cli_send("sleeper", "got it", _pane_ctx(), kind="ack"), timeout=2
    )
    assert result["ok"] is True
    assert not {"opened", "open", "parked", "target_state", "warning"} & result.keys()
    assert _open_requests() == []
    assert auto_reclaim._PARKED == {}
    [sent] = delivered
    assert sent["payload"]["kind"] == "ack" and sent["payload"]["content"] == "got it"


@pytest.mark.asyncio
async def test_a_window_that_does_not_answer_the_open_parks_the_message(
    monkeypatch: pytest.MonkeyPatch, delivered: list[dict[str, Any]]
) -> None:
    """ui_action_timeout on a loaded host: the open is still running in the
    window, so the message waits there for the pane instead of being dropped."""
    _seed()

    async def fake_ui_request(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "error": "did not answer within 60s", "error_code": "ui_action_timeout"}

    monkeypatch.setattr(plan_mcp, "_ui_request", fake_ui_request)
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx(), open_target=True)

    assert result["ok"] is True
    assert result["parked"] == "placeholder"
    assert result["delivered"] is False
    assert result["open"] == {"realized": False, "reason": "ui_action_timeout"}
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pc"]


@pytest.mark.asyncio
async def test_open_target_is_a_no_op_for_a_pane_that_is_open(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    plain = await plan_mcp.cli_send("live", "hi", _pane_ctx())
    flagged = await plan_mcp.cli_send("live", "hi", _pane_ctx(), open_target=True)

    assert _open_requests() == []
    assert flagged["ok"] is True
    # Same answer shape as a send without the flag — nothing extra to read.
    assert set(flagged) == set(plain)
    assert "opened" not in flagged
    assert "target_state" not in flagged
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pb", "pb"]


@pytest.mark.asyncio
async def test_open_target_never_reaches_a_group_broadcast(
    delivered: list[dict[str, Any]],
) -> None:
    """One broadcast must not be able to pull a batch of reclaimed panes up."""
    _seed()

    async def answer_peers() -> None:
        for _ in range(400):
            keys = list(plan_mcp._ui_invoke_pending.pending)
            if keys:
                plan_mcp.resolve_ui_invoke(
                    keys[0],
                    {
                        "ok": True,
                        "result": {
                            "group_id": "rg-1",
                            "peers": [
                                {"pane_id": "pb", "name": "live"},
                                {"pane_id": "pc", "name": "sleeper"},
                            ],
                        },
                        "error": None,
                    },
                )
                return
            await asyncio.sleep(0.005)
        raise AssertionError("no pending ui.groupPeers request appeared")

    task = asyncio.create_task(answer_peers())
    result = await plan_mcp.cli_send("group", "stand up", _pane_ctx(), open_target=True)
    await task

    assert result["ok"] is True
    assert result["delivered_to"] == 2
    assert _open_requests() == []
    assert [p["action"] for p in (e["payload"] for e in asked)] == ["ui.groupPeers"]
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pb", "pc"]


@pytest.mark.asyncio
async def test_open_target_never_crosses_devices(
    monkeypatch: pytest.MonkeyPatch, delivered: list[dict[str, Any]]
) -> None:
    """Another machine's placeholders are that machine's to open."""
    from agent_team_backend import server_link

    sent: list[dict[str, Any]] = []

    async def fake_send_message(**kwargs: Any) -> dict[str, Any]:
        sent.append(kwargs)
        return {"ok": True, "payload": {"msgKey": kwargs["msg_key"], "state": "pending"}}

    monkeypatch.setattr(server_link, "send_message", fake_send_message)
    _seed()

    result = await plan_mcp.cli_send(
        f"{REMOTE_DEVICE}/beta/reviewer", "hi", _pane_ctx(), open_target=True
    )

    assert result["ok"] is True
    assert result["cross_workspace"] is True
    assert "opened" not in result
    assert _open_requests() == []
    assert sent[0]["text"] == "hi"
    assert delivered == []


# ── opening a placeholder is the default (0.2.57) ──────────────────────────
@pytest.mark.asyncio
async def test_a_plain_send_opens_the_placeholder_and_delivers(
    delivered: list[dict[str, Any]],
) -> None:
    """A pane the memory reclaim put away is woken by a message to it by name."""
    _seed()
    task = asyncio.create_task(
        _answer_open({"realized": True, "reason": "opened", "paneId": "pc2"}, register_as="pc2")
    )
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx())
    await task

    assert result["ok"] is True
    assert result["opened"] == {"realized": True, "reason": "opened"}
    assert "parked" not in result and "target_state" not in result
    (request,) = _open_requests()
    assert request["args"] == {"paneId": "pc", "throttle": True}
    # Exactly one delivery, to the pane the restore rebuilt.
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pc2"]


@pytest.mark.asyncio
async def test_open_target_false_only_parks(delivered: list[dict[str, Any]]) -> None:
    _seed()
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx(), open_target=False)

    assert result["parked"] == "placeholder"
    assert _open_requests() == []
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pc"]


@pytest.mark.asyncio
async def test_a_plain_broadcast_still_opens_nothing(delivered: list[dict[str, Any]]) -> None:
    _seed()

    async def answer_peers() -> None:
        for _ in range(400):
            keys = list(plan_mcp._ui_invoke_pending.pending)
            if keys:
                plan_mcp.resolve_ui_invoke(keys[0], {"ok": True, "error": None, "result": {
                    "group_id": "rg-1",
                    "peers": [{"pane_id": "pb", "name": "live"}, {"pane_id": "pc", "name": "sleeper"}],
                }})
                return
            await asyncio.sleep(0.005)
        raise AssertionError("no pending ui.groupPeers request appeared")

    task = asyncio.create_task(answer_peers())
    result = await plan_mcp.cli_send("group", "stand up", _pane_ctx())
    await task

    assert result["delivered_to"] == 2
    assert _open_requests() == []


@pytest.mark.asyncio
async def test_a_failed_default_open_parks_and_says_why(delivered: list[dict[str, Any]]) -> None:
    """The transcript is gone: the sender reads why, and the message waits."""
    _seed()
    task = asyncio.create_task(_answer_open({"realized": False, "reason": "session-unavailable"}))
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx())
    await task

    assert result["ok"] is True
    assert result["delivered"] is False
    assert result["parked"] == "placeholder"
    assert result["open"] == {"realized": False, "reason": "session-unavailable"}
    status = await plan_mcp.cli_check_message(result["msg_key"], _pane_ctx())
    assert status["status"] == "queued"
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pc"]


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.asyncio
async def test_a_message_the_user_sent_themselves_says_so_to_the_window(delivered: list[dict[str, Any]], own) -> None:
    from agent_team_backend import ws_handlers

    _seed()
    task = asyncio.create_task(
        _answer_open({"realized": True, "reason": "opened", "paneId": "pc2"}, register_as="pc2")
    )
    await ws_handlers._deliver_then_open({}, agent_messaging.current("pc"), even_if_running=own)
    await task

    (request,) = _open_requests()
    assert request["args"] == {"paneId": "pc", "throttle": True, **({"evenIfRunning": True} if own else {})}


@pytest.mark.asyncio
async def test_send_and_wait_opens_the_placeholder(delivered: list[dict[str, Any]]) -> None:
    _seed()
    task = asyncio.create_task(
        _answer_open({"realized": True, "reason": "opened", "paneId": "pc2"}, register_as="pc2")
    )
    # No delivery budget: the open and the send are under test, not the wait.
    await plan_mcp.cli_send_and_wait("sleeper", "wake up", _pane_ctx(), timeout_s=0)
    await task

    (request,) = _open_requests()
    assert request["args"] == {"paneId": "pc", "throttle": True}
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pc2"]


@pytest.mark.asyncio
@pytest.mark.parametrize("own", [False, True])
async def test_a_send_opens_a_pane_whose_conversation_runs_elsewhere_only_when_asked(
    delivered: list[dict[str, Any]], own: bool
) -> None:
    """The scheduler asks for a job the user made; every other send leaves it to the window."""
    _seed()
    task = asyncio.create_task(
        _answer_open({"realized": True, "reason": "opened", "paneId": "pc2"}, register_as="pc2")
    )
    await plan_mcp._send(
        plan_mcp._Caller(kind="host"), "", "go", pane_id="pc", open_target=True,
        **({"even_if_running": True} if own else {}),
    )
    await task

    (request,) = _open_requests()
    assert request["args"] == {"paneId": "pc", "throttle": True, **({"evenIfRunning": True} if own else {})}


@pytest.mark.asyncio
async def test_cli_open_agent_by_id_is_not_throttled(delivered: list[dict[str, Any]]) -> None:
    """Naming one pane to open is the caller's own click; only a message's open queues."""
    _seed()
    task = asyncio.create_task(
        _answer_open({"realized": True, "reason": "opened", "paneId": "pc2"}, register_as="pc2")
    )
    await plan_mcp.cli_open_agent("", "", "", _pane_ctx(), pane_id="pc")
    await task

    (request,) = _open_requests()
    assert request["args"] == {"paneId": "pc"}


# ── cli_open_agent(pane_id=...) ────────────────────────────────────────────
@pytest.mark.asyncio
async def test_open_agent_by_pane_id_reopens_a_placeholder(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    task = asyncio.create_task(
        _answer_open({"realized": True, "reason": "opened", "paneId": "pc2"}, register_as="pc2")
    )
    result = await plan_mcp.cli_open_agent("", "", "", _pane_ctx(), pane_id="pc")
    await task

    assert result == {
        "ok": True,
        "pane_id": "pc2",
        "name": "sleeper",
        "address": "alpha/sleeper",
        "realized": True,
        "reason": "opened",
        "reopened": True,
    }
    (request,) = _open_requests()
    assert request["args"] == {"paneId": "pc"}
    # No spawn request went out: the placeholder was opened, not duplicated.
    assert all(e["type"] != "agent_spawn.request" for e in asked)
    assert delivered == []


@pytest.mark.asyncio
async def test_open_agent_by_pane_id_leaves_an_open_pane_alone(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    result = await plan_mcp.cli_open_agent("", "", "", _pane_ctx(), pane_id="pb")

    assert result["ok"] is True
    assert result["reopened"] is False
    assert result["reason"] == "already-open"
    assert result["pane_id"] == "pb"
    assert _open_requests() == []


@pytest.mark.asyncio
async def test_open_agent_by_pane_id_reports_a_failed_open(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    task = asyncio.create_task(_answer_open({"realized": False, "reason": "session-unavailable"}))
    result = await plan_mcp.cli_open_agent("", "", "", _pane_ctx(), pane_id="pc")
    await task

    assert result["ok"] is False
    assert result["error_code"] == "open-failed"
    assert result["reason"] == "session-unavailable"


@pytest.mark.asyncio
async def test_open_agent_by_unknown_pane_id_is_refused(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    result = await plan_mcp.cli_open_agent("", "", "", _pane_ctx(), pane_id="nope")

    assert result["ok"] is False
    assert result["error_code"] == "unknown-pane-id"
    assert _open_requests() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("db_fails", [False, True])
async def test_the_watch_tells_the_windows_about_an_overdue_parked_message(
    monkeypatch: pytest.MonkeyPatch, db_fails: bool,
) -> None:
    """Also when the check for undelivered messages, which comes first, cannot read the database."""
    events: list[dict[str, Any]] = []
    told = asyncio.Event()
    asked: list[bool] = []
    item = {"msg_key": "k1", "target": "alpha/sleeper", "origin": "pa", "excerpt": "wake up"}
    batches = iter([[item]])

    async def broadcast(event: dict[str, Any]) -> None:
        events.append(event)
        told.set()

    def queued_between(*_args: Any) -> list[dict[str, Any]]:
        asked.append(True)
        if db_fails:
            raise RuntimeError("database is locked")
        return []

    monkeypatch.setattr(app.agent_message_status, "queued_between", queued_between)
    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(app, "_PARKED_MESSAGE_SWEEP_S", 0)
    monkeypatch.setattr(plan_mcp, "take_overdue_parked", lambda: next(batches, []))
    task = asyncio.create_task(app._parked_message_watch())
    try:
        await asyncio.wait_for(told.wait(), 5)
    finally:
        task.cancel()

    assert asked
    assert [(e["type"], e["payload"]) for e in events] == [("agent_msg.parked_overdue", item)]


# ── the window rebuilt the pane before its mirror arrived ─────────────────
#: What the window answers ui.pane.open for an id it has no pane under.
_UNKNOWN_PC = {
    "ok": False,
    "error": 'ui.pane.open: this window has no pane "pc" — take a current id from cli_list_targets or ui_snapshot',
    "error_code": "unknown-pane-id",
}


def _late_rebind_window(monkeypatch: pytest.MonkeyPatch, delay_s: float) -> list[str]:
    """A window whose restore already rebuilt "pc" as "pc2": asked to open "pc" it
    refuses it as unknown-pane-id (App.vue ui.pane.open), and its register of "pc2"
    with "pc" as a former id reaches the backend ``delay_s`` later. Returns the ids
    ui.pane.open was asked for."""
    opened: list[str] = []

    async def rebind_later() -> None:
        await asyncio.sleep(delay_s)
        agent_messaging.register("pc2", "sleeper", "/ws/alpha", agent_key="claude", owner=_window)
        agent_messaging.add_aliases("pc2", ["pc"], "/ws/alpha")

    async def fake_ui_request(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        pane_id = kwargs["args"]["paneId"]
        opened.append(pane_id)
        if pane_id == "pc":
            asyncio.get_running_loop().create_task(rebind_later())
            return _UNKNOWN_PC
        return {"ok": True, "result": {"realized": True, "reason": "already-open",
                                       "paneId": pane_id, "launchedSessionId": "s1"}}

    monkeypatch.setattr(plan_mcp, "_ui_request", fake_ui_request)
    return opened


@pytest.mark.asyncio
async def test_open_target_follows_a_rebind_that_lands_after_the_refusal(
    monkeypatch: pytest.MonkeyPatch, delivered: list[dict[str, Any]]
) -> None:
    """VM 0.2.52 (Windows x64, 2/2): the open was refused for the old id and the
    message dropped, 60ms before the rebind that would have named the pane."""
    _seed()
    opened = _late_rebind_window(monkeypatch, 0.1)

    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx(), open_target=True)

    assert result["ok"] is True
    assert result["opened"] == {"realized": True, "reason": "already-open"}
    assert opened == ["pc", "pc2"]
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pc2"]


@pytest.mark.asyncio
async def test_a_wake_open_reads_the_session_of_the_rebuilt_pane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The chat's (and a schedule's) wake requires the resumed session: it comes
    from the window's answer for the new id."""
    _seed()
    _late_rebind_window(monkeypatch, 0.1)

    opened = await plan_mcp._open_placeholder(agent_messaging.current("pc"), require_resume=True)

    assert opened["ok"] is True
    assert opened["pane"].pane_id == "pc2"
    assert opened["launched_session_id"] == "s1"


@pytest.mark.asyncio
async def test_an_unknown_id_with_no_rebind_still_fails_after_the_wait(
    monkeypatch: pytest.MonkeyPatch, delivered: list[dict[str, Any]]
) -> None:
    _seed()
    monkeypatch.setattr(plan_mcp, "_OPEN_SUCCESSOR_WAIT_S", 0.2)

    async def fake_ui_request(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return _UNKNOWN_PC

    monkeypatch.setattr(plan_mcp, "_ui_request", fake_ui_request)
    result = await plan_mcp.cli_send("sleeper", "wake up", _pane_ctx(), open_target=True)

    assert result["ok"] is False
    assert result["error_code"] == "open-failed"
    assert result["open"] == {"realized": False, "reason": "unknown-pane-id"}
    assert delivered == []


# ── an MSG block for a pane in another window (agent_msg.route) ────────────
class _Socket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, data: dict[str, Any]) -> None:
        self.sent.append(data)


async def _route(open_target: bool | None, to: str = "alpha/sleeper") -> list[dict[str, Any]]:
    payload: dict[str, Any] = {"from_pane_id": "pa", "to": to, "content": "report", "msg_key": "k1"}
    if open_target is not None:
        payload["open_target"] = open_target
    socket = _Socket()
    await app.handle_message(
        app.Session(socket),  # type: ignore[arg-type]
        {"id": "r1", "type": "agent_msg.route", "payload": payload},
    )
    return socket.sent


@pytest.mark.asyncio
async def test_a_routed_msg_block_opens_a_placeholder_after_delivering(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    answered = await _route(True)
    await _answer_open({"realized": True, "reason": "opened", "paneId": "pc2"}, register_as="pc2")
    for _ in range(5):
        await asyncio.sleep(0)

    assert answered[0]["payload"]["ok"] is True
    # The message is on the placeholder's queue first; the open then moves it.
    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pc"]
    (request,) = _open_requests()
    assert request["args"] == {"paneId": "pc", "throttle": True}


@pytest.mark.asyncio
async def test_a_routed_message_without_open_target_opens_nothing(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    await _route(None)
    for _ in range(5):
        await asyncio.sleep(0)

    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pc"]
    assert _open_requests() == []


@pytest.mark.asyncio
async def test_a_routed_msg_block_leaves_an_open_pane_alone(
    delivered: list[dict[str, Any]],
) -> None:
    _seed()
    await _route(True, to="alpha/live")
    for _ in range(5):
        await asyncio.sleep(0)

    assert [e["payload"]["target_pane_id"] for e in delivered] == ["pb"]
    assert _open_requests() == []
