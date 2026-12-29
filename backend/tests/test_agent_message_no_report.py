"""A message nobody has reported on for ten minutes: the sending window asks
(agent_msg.delivered with ``sent_at``) and settle_no_report decides."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, server_link, window_queue
from agent_team_backend.agent_message_log import AgentMessageLog
from agent_team_backend.agent_message_status import AgentMessageStatus
from agent_team_backend.db import Database
from agent_team_backend.db_executor import run_in_db_thread
from agent_team_backend.mcp_server import server as mcp
from tests.test_pane_message_replay import rig  # noqa: F401

SENT_AT = int(time.time() * 1000) - 11 * 60_000
HOURS_AGO = SENT_AT - 2 * 3_600_000


class _Socket:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_json(self, frame: dict[str, Any]) -> None:
        self.frames.append(frame)


@pytest.fixture()
def stores(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    db = Database(tmp_path / "navide.db")
    monkeypatch.setattr(app, "agent_message_status", AgentMessageStatus(db=db))
    monkeypatch.setattr(app, "agent_message_log", AgentMessageLog(db=db))
    monkeypatch.setattr(mcp, "_mcp_message_status", {})
    monkeypatch.setattr(mcp, "message_holders", {})
    monkeypatch.setattr(server_link, "_link", None)
    monkeypatch.setattr(mcp, "_ticked_at", time.time())
    monkeypatch.setattr(mcp, "_resumed_at", time.time() - 601)
    agent_messaging._reset_for_test()


@pytest.fixture()
def told(stores: None, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every delivery result broadcast."""
    results: list[dict[str, Any]] = []

    async def record(event: dict[str, Any], **_: Any) -> None:
        results.append(event["payload"])

    monkeypatch.setattr(app, "broadcast", record)
    return results


def _sent(key: str) -> None:
    app.agent_message_status.record_sent(
        key, created_at=SENT_AT, target="beta/reviewer", origin="pa", excerpt="step 1")


def _taken(key: str, status: str, *, at: int = SENT_AT + 5, flags: str = "routed", uid: str = "b:1") -> None:
    app.agent_message_log.append([{
        "uid": uid, "created_at": at, "status": status, "sender": "alpha/sender", "recipient": "reviewer",
        "content": "step 1", "correlation_id": key, "envelope_flags": flags,
    }])


async def _ask(key: str, sent_at: int = SENT_AT) -> dict[str, Any]:
    socket = _Socket()
    await app.handle_message(app.Session(socket), {  # type: ignore[arg-type]
        "id": "ask", "type": "agent_msg.delivered",
        "payload": {"msg_key": key, "ok": False, "sent_at": sent_at},
    })
    await run_in_db_thread(lambda: None)
    return next(f for f in socket.frames if f.get("id") == "ask")["payload"]


@pytest.mark.parametrize("status", ["queued", "delivering"])
async def test_a_message_a_window_still_holds_is_left_waiting(told: list, status: str) -> None:
    _sent("pa:mcp:1")
    _taken("pa:mcp:1", status)
    assert (await _ask("pa:mcp:1"))["waiting"] is True
    assert told == []
    assert app.agent_message_status.get("pa:mcp:1")["status"] == "queued"


@pytest.fixture()
async def receiver() -> Any:
    """The window with the pane the message waits for."""
    agent_messaging._reset_for_test()
    window = app.Session(_Socket())  # type: ignore[arg-type]
    agent_messaging.register("pb", "reviewer", "/ws/beta", "claude", window)
    yield window
    agent_messaging._reset_for_test()


@pytest.fixture()
def load(told: list, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Opens one load of the receiving window's page, its pane registered."""
    monkeypatch.setattr(app, "_SESSIONS", set())
    monkeypatch.setattr(window_queue, "_PARKS", {})

    def opened(window_id: str, name: str = "reviewer", agent: str = "claude") -> app.Session:
        session = app.Session(_Socket())  # type: ignore[arg-type]
        session.navide_window = session.ui_bus_ready = True
        session.window_id = window_id
        app._SESSIONS.add(session)
        agent_messaging.register("pb", name, "/ws/beta", agent, session)
        return session

    yield opened
    agent_messaging._reset_for_test()


async def _says_it_waits(window: app.Session, key: str = "pa:7") -> None:
    await app.handle_message(window, {
        "id": "hold", "type": "agent_msg.hold_update", "payload": {"msg_key": key, "hold": {"key": "busy"}},
    })


@pytest.mark.parametrize("opened", [True, False])
async def test_a_pane_busy_or_unopened_for_hours_is_waited_for(told: list, load: Any, opened: bool) -> None:
    _taken("pa:mcp:1", "queued", at=HOURS_AGO)
    window = load("load-one")
    agent_messaging.register("pb", "reviewer", "/ws/beta", "claude", window, realized=opened)
    await _says_it_waits(window, "pa:mcp:1")
    assert await mcp.settle_no_report("pa:mcp:1") == "waiting"


@pytest.mark.parametrize("said_again", [True, False])
async def test_after_a_backend_restart_only_what_a_window_says_again_is_waited_for(
    told: list, load: Any, monkeypatch: pytest.MonkeyPatch, said_again: bool
) -> None:
    """The restart forgot who holds it. A pane of that name being there proves
    nothing: its window may have reloaded without putting the message back."""
    _taken("pa:7", "queued", at=HOURS_AGO)
    window = load("load-one")
    monkeypatch.setattr(mcp, "_resumed_at", time.time())
    assert (await _ask("pa:7", HOURS_AGO))["waiting"] is True  # windows are still coming back
    if said_again:
        await _says_it_waits(window)
    monkeypatch.setattr(mcp, "_resumed_at", time.time() - 601)
    assert bool((await _ask("pa:7", HOURS_AGO)).get("waiting")) is said_again
    assert [json.loads(e["reason"]) for e in told] == ([] if said_again else [{"key": "no-report"}])


async def test_a_hold_said_again_does_not_start_its_time_over(told: list) -> None:
    mcp._record_message_sent("pa:mcp:1", "beta/reviewer", "pa", "hi")
    entry = mcp._mcp_message_status["pa:mcp:1"]
    mcp.record_message_hold("pa:mcp:1", {"key": "busy"})
    entry["hold_since"] -= 90
    since = entry["hold_since"]
    assert mcp.record_message_hold("pa:mcp:1", {"key": "busy"}) is True
    assert entry["hold_since"] == since
    mcp.record_message_hold("pa:mcp:1", {"key": "typing"})
    assert entry["hold_since"] > since


@pytest.mark.parametrize(("name", "agent"), [
    pytest.param("reviewer", "terminal", id="a plain terminal"),
    pytest.param("renamed", "claude", id="renamed since"),
    pytest.param("reviewer", "claude", id="registered too late, or the message too old"),
])
async def test_a_message_a_reloaded_window_did_not_put_back_fails(
    told: list, load: Any, name: str, agent: str
) -> None:
    """The pane is there, and yet nothing will ever type the message in."""
    _taken("pa:7", "queued", at=HOURS_AGO)
    first = load("load-one")
    await _says_it_waits(first)
    assert (await _ask("pa:7", HOURS_AGO))["waiting"] is True
    app.drop_session(first)
    load("load-two", name, agent)
    # For a moment it may be the same load, back after a dropped connection.
    assert (await _ask("pa:7", HOURS_AGO))["waiting"] is True
    window_queue._PARKS["load-one"].until -= agent_messaging.OFFLINE_GRACE_S + 1
    await _ask("pa:7", HOURS_AGO)
    assert [json.loads(e["reason"]) for e in told] == [{"key": "no-report"}]


async def test_a_message_a_reloaded_window_put_back_is_waited_for(told: list, load: Any) -> None:
    _taken("pa:7", "queued", at=HOURS_AGO)
    first = load("load-one")
    await _says_it_waits(first)
    app.drop_session(first)
    await _says_it_waits(load("load-two"))
    window_queue._PARKS["load-one"].until -= agent_messaging.OFFLINE_GRACE_S + 1
    assert (await _ask("pa:7", HOURS_AGO))["waiting"] is True


async def _says_it_may_come_back(window: app.Session, for_s: float = 600.0) -> None:
    await app.handle_message(window, {
        "id": "restored", "type": "agent_msg.hold_update", "payload": {"restored": ["pa:7"], "for_s": for_s},
    })


def _reloaded(load: Any, first: app.Session) -> app.Session:
    """The page loads again, and the load before it is past its grace."""
    app.drop_session(first)
    window_queue._PARKS["load-one"].until -= agent_messaging.OFFLINE_GRACE_S + 1
    return load("load-two", "another pane")


async def test_a_message_whose_pane_is_not_back_after_a_reload_is_waited_for(told: list, load: Any) -> None:
    """It still goes in once the pane is back: a sender told it failed sends it twice."""
    _taken("pa:7", "queued", at=HOURS_AGO)
    first = load("load-one")
    await _says_it_waits(first)
    second = _reloaded(load, first)
    await _says_it_may_come_back(second)
    assert (await _ask("pa:7", HOURS_AGO))["waiting"] is True
    await _says_it_waits(second)  # the pane is back
    assert (await _ask("pa:7", HOURS_AGO))["waiting"] is True
    await app.handle_message(second, {
        "id": "in", "type": "agent_msg.delivered", "payload": {"msg_key": "pa:7", "ok": True},
    })
    await run_in_db_thread(lambda: None)
    assert [e["ok"] for e in told] == [True]


async def test_a_message_whose_pane_did_not_come_back_in_time_fails(
    told: list, load: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _taken("pa:7", "queued", at=HOURS_AGO)
    first = load("load-one")
    await _says_it_waits(first)
    await _says_it_may_come_back(_reloaded(load, first), for_s=600)
    now = time.monotonic()
    monkeypatch.setattr(mcp.time, "monotonic", lambda: now + 601)
    await _ask("pa:7", HOURS_AGO)
    assert [json.loads(e["reason"]) for e in told] == [{"key": "no-report"}]


async def test_a_window_that_closed_no_longer_waits_for_the_pane(told: list, load: Any) -> None:
    _taken("pa:7", "queued", at=HOURS_AGO)
    first = load("load-one")
    await _says_it_waits(first)
    second = _reloaded(load, first)
    await _says_it_may_come_back(second)
    app.drop_session(second)
    window_queue._PARKS["load-two"].until -= agent_messaging.OFFLINE_GRACE_S + 1
    await _ask("pa:7", HOURS_AGO)
    assert [json.loads(e["reason"]) for e in told] == [{"key": "no-report"}]


@pytest.mark.parametrize("says", [_says_it_waits, _says_it_may_come_back])
async def test_a_late_word_from_the_load_before_does_not_replace_the_new_one(
    told: list, load: Any, says: Any
) -> None:
    _taken("pa:7", "queued", at=HOURS_AGO)
    first = load("load-one")
    second = load("load-two")
    await _says_it_waits(second)
    await says(first)
    app.drop_session(first)
    window_queue._PARKS["load-one"].until -= agent_messaging.OFFLINE_GRACE_S + 1
    assert (await _ask("pa:7", HOURS_AGO))["waiting"] is True


async def test_a_window_back_on_a_new_connection_still_has_the_message(told: list, load: Any) -> None:
    """Same load, so the same queue; it does not say so again."""
    _taken("pa:7", "queued", at=HOURS_AGO)
    first = load("load-one")
    await _says_it_waits(first)
    app.drop_session(first)
    window_queue._PARKS["load-one"].until -= agent_messaging.OFFLINE_GRACE_S + 1
    load("load-one", "renamed")  # a rename moves nothing off the queue
    assert (await _ask("pa:7", HOURS_AGO))["waiting"] is True


async def test_who_holds_a_message_is_forgotten_once_it_is_settled(told: list, load: Any) -> None:
    window = load("load-one")
    await _says_it_waits(window)
    assert list(mcp.message_holders["pa:7"]) == ["load-one"]
    await app.handle_message(window, {
        "id": "done", "type": "agent_msg.delivered", "payload": {"msg_key": "pa:7", "ok": True},
    })
    assert mcp.message_holders == {}


@pytest.mark.parametrize("status", ["queued", "delivering"])
async def test_a_window_that_closed_with_the_message_does_not_keep_the_sender_waiting(
    told: list, receiver: Any, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    _sent("pa:mcp:1")
    _taken("pa:mcp:1", status, at=HOURS_AGO)
    monkeypatch.setattr(agent_messaging, "OFFLINE_GRACE_S", 0.0)
    agent_messaging.drop_owner(receiver)
    await _ask("pa:mcp:1", HOURS_AGO)
    assert [(e["ok"], json.loads(e["reason"])) for e in told] == [(False, {"key": "no-report"})]


async def test_a_delivery_cut_off_long_ago_is_not_waited_for(told: list, receiver: Any) -> None:
    """The window reloaded while typing it in: it never goes in again."""
    _taken("pa:mcp:1", "delivering", at=HOURS_AGO)
    assert await mcp.settle_no_report("pa:mcp:1") == "failed"


async def test_a_lost_report_ends_as_delivered(told: list) -> None:
    _sent("pa:mcp:1")
    _taken("pa:mcp:1", "delivered", flags="routed external")
    await _ask("pa:mcp:1")
    assert told == [{"msg_key": "pa:mcp:1", "ok": True, "reason": ""}]
    assert app.agent_message_status.get("pa:mcp:1")["status"] == "delivered"


async def test_a_message_no_window_took_fails_once(told: list) -> None:
    _sent("pa:mcp:1")
    # The sender's own row has the same key and says nothing about receipt.
    _taken("pa:mcp:1", "queued", flags="", uid="a:1")
    await _ask("pa:mcp:1")
    assert [(e["ok"], json.loads(e["reason"])) for e in told] == [(False, {"key": "no-report"})]
    row = app.agent_message_status.get("pa:mcp:1")
    assert (row["status"], row["reason"]) == ("failed", "no-report")
    assert await mcp.settle_no_report("pa:mcp:1") == "settled"


async def test_a_message_that_goes_in_after_all_ends_as_delivered(told: list) -> None:
    _sent("pa:mcp:1")
    assert await mcp.settle_no_report("pa:mcp:1") == "failed"
    mcp.record_delivery_result("pa:mcp:1", True, "")
    await run_in_db_thread(lambda: None)
    assert app.agent_message_status.get("pa:mcp:1")["status"] == "delivered"


@pytest.mark.parametrize("settled", ["delivered", "unconfirmed", "cancelled", "rejected"])
async def test_what_settled_already_is_not_overwritten(told: list, settled: str) -> None:
    _sent("pa:mcp:1")
    app.agent_message_status.settle("pa:mcp:1", status=settled, reason=None, settled_at=SENT_AT + 9)
    assert await mcp.settle_no_report("pa:mcp:1") == settled
    assert app.agent_message_status.get("pa:mcp:1")["status"] == settled


async def test_a_window_key_used_again_after_a_reload_is_not_the_old_message(told: list) -> None:
    """A window numbers its own messages from 1 again when it reloads."""
    _taken("pa:7", "delivered", at=SENT_AT - 60_000)
    await _ask("pa:7")
    assert [e["ok"] for e in told] == [False]
    _taken("pa:7", "queued", uid="b:2")
    assert (await _ask("pa:7"))["waiting"] is True


async def test_a_message_kept_for_a_window_that_is_away_is_left_waiting(told: list, monkeypatch) -> None:
    park = window_queue._Park()
    park.until = time.monotonic() + 60
    park.items.append(window_queue.Item({"type": "agent_msg.deliver", "payload": {"msg_key": "pa:mcp:1"}}))
    monkeypatch.setattr(window_queue, "_PARKS", {"window-b": park})
    _sent("pa:mcp:1")
    assert await mcp.settle_no_report("pa:mcp:1") == "waiting"
    park.until = time.monotonic() - 1
    assert await mcp.settle_no_report("pa:mcp:1") == "failed"


@pytest.mark.parametrize("where", ["held", "sending", "items"])
async def test_a_window_that_stays_stuck_delays_the_notice_half_an_hour_at_most(
    told: list, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """Its connection is up, so its queue is neither sent nor parked."""
    item = window_queue.Item({"type": "agent_msg.deliver", "payload": {"msg_key": "pa:7"}})
    line = window_queue._Line()
    setattr(line, where, {"held": [item], "sending": item, "items": window_queue.deque([(item, None)])}[where])
    monkeypatch.setattr(window_queue, "_LINES", {"window-b": line})
    now = int(time.time() * 1000)
    item.made = now / 1000 - 28 * 60
    assert (await _ask("pa:7", now - 28 * 60_000))["waiting"] is True
    assert told == []
    # The event is made a moment after the send, and still counts as half an hour old.
    item.made = now / 1000 - 30 * 60 + 20
    await _ask("pa:7", now - 30 * 60_000)
    assert [json.loads(e["reason"]) for e in told] == [{"key": "no-report"}]


async def test_after_a_sleep_a_window_not_back_yet_still_gets_its_message(stores: None, rig: Any) -> None:  # noqa: F811
    """The sending window's ten minutes run on while the Mac sleeps; the time a
    message is kept for the other window does not."""
    old = await rig.open()
    old.websocket.reading.clear()
    await rig.send("m0")
    await rig.close(old)
    key = next(iter(rig.keys))
    assert await mcp.settle_no_report(key) == "waiting"
    assert (await rig.status("m0"))["status"] == "queued"
    new = await rig.open()
    assert rig.got(new) == ["m0"]
    await rig.typed(new, "m0")


@pytest.mark.parametrize("status", ["queued", "delivering"])
async def test_a_window_that_got_it_late_and_closed_does_not_delay_the_notice(told: list, status: str) -> None:
    """Taken five minutes after the send, the longest it is kept for a window
    that is away: the question half an hour after the send still fails it."""
    now = int(time.time() * 1000)
    _taken("pa:7", status, at=now - 24 * 60_000)
    assert (await _ask("pa:7", now - 29 * 60_000))["waiting"] is True
    _taken("pa:8", status, at=now - 25 * 60_000, uid="b:2")
    await _ask("pa:8", now - 30 * 60_000)
    assert [(e["msg_key"], json.loads(e["reason"])) for e in told] == [("pa:8", {"key": "no-report"})]


@pytest.mark.parametrize("taken", ["", "queued", "delivering"])
@pytest.mark.parametrize("why", ["slept", "started", "clock set back"])
async def test_windows_get_ten_minutes_to_come_back(
    told: list, monkeypatch: pytest.MonkeyPatch, why: str, taken: str
) -> None:
    now = [time.time()]
    monkeypatch.setattr(mcp.time, "time", lambda: now[0])
    if taken:
        _taken("pa:7", taken, at=HOURS_AGO)
    if why == "started":
        monkeypatch.setattr(mcp, "_resumed_at", now[0])
        monkeypatch.setattr(mcp, "_ticked_at", now[0])
    else:
        # The question itself notices, before the minute check has run again.
        now[0] += 3600 if why == "slept" else -3600
    for _ in range(10):
        assert (await _ask("pa:7", HOURS_AGO))["waiting"] is True
        now[0] += 60
    assert told == []
    await _ask("pa:7", HOURS_AGO)
    assert [e["ok"] for e in told] == [False]


async def test_a_lost_report_is_passed_on_while_windows_come_back(told: list, monkeypatch) -> None:
    monkeypatch.setattr(mcp, "_resumed_at", time.time())
    _taken("pa:7", "delivered")
    await _ask("pa:7")
    assert [e["ok"] for e in told] == [True]


async def test_the_minute_check_notices_a_sleep(stores: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "_PARKED_MESSAGE_SWEEP_S", 0)
    monkeypatch.setattr(mcp, "take_overdue_parked", lambda: [])
    monkeypatch.setattr(mcp, "_ticked_at", time.time() - 3600)
    task = asyncio.create_task(app._parked_message_watch())
    for _ in range(5):
        await asyncio.sleep(0)
    task.cancel()
    assert time.time() - mcp._resumed_at < 60


async def test_an_unreadable_log_fails_nothing(told: list, monkeypatch) -> None:
    _sent("pa:mcp:1")
    monkeypatch.setattr(app.agent_message_log, "receipts", lambda *_: None)
    assert await mcp.settle_no_report("pa:mcp:1") == "waiting"
    assert app.agent_message_status.get("pa:mcp:1")["status"] == "queued"
