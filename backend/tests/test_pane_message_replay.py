"""A message to a pane whose window stops reading, or goes away and comes back.

This half runs cli_send, the real sessions and the queue per window, and pins
what each connection of the receiving window is sent. The other half feeds those
same connections to the window's own code and pins what is typed into the pane
(useAgentMessagingReplay.test.ts). tests/fixtures/pane-message-replay.json joins
the two: `sent` is one list per connection, and of what the first one was sent
the page never got what is in `lost`.

The clock is moved, never waited for.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, window_queue
from agent_team_backend.db_executor import run_in_db_thread
from agent_team_backend.mcp_server import server as mcp, wiring

SHARED = json.loads(
    (Path(__file__).resolve().parents[2] / "tests/fixtures/pane-message-replay.json").read_text(encoding="utf-8")
)


async def _settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


class _Clock:
    """time.monotonic and time.time, moved ahead: the event loop's timers, the
    queues and the send status all read these."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ahead = 0.0
        monotonic, wall = time.monotonic, time.time
        monkeypatch.setattr(time, "monotonic", lambda: monotonic() + self.ahead)
        self.asleep = 0.0  # only the wall clock runs on while the machine sleeps
        monkeypatch.setattr(time, "time", lambda: wall() + self.ahead + self.asleep)

    async def advance(self, seconds: int) -> None:
        for _ in range(seconds):
            self.ahead += 1
            await _settle()


class _Socket:
    """Takes nothing while `reading` is clear; closed, it fails as starlette does."""

    def __init__(self) -> None:
        self.reading = asyncio.Event()
        self.reading.set()
        self.closed = False
        self.frames: list[dict[str, Any]] = []

    async def send_json(self, frame: dict[str, Any]) -> None:
        await self.reading.wait()
        if self.closed:
            raise RuntimeError('Cannot call "send" once a close message has been sent.')
        self.frames.append(frame)


def _ctx() -> Any:
    params = {"pane": "pa", "t": wiring.caller_token("pa")}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


async def _register(session: app.Session, pane_id: str, name: str, workspace: str) -> None:
    await app.handle_message(session, {
        "id": f"reg-{pane_id}", "type": "agent_msg.register",
        "payload": {"pane_id": pane_id, "name": name, "workspace_path": workspace, "agent_key": "claude"},
    })


class _Rig:
    """The sending pane's window, and the receiving one over its connections."""

    def __init__(self, clock: _Clock) -> None:
        self.clock = clock
        self.sends: list[asyncio.Task[Any]] = []
        self.keys: dict[str, str] = {}

    def connect(self) -> app.Session:
        """What ws() does with a new connection."""
        session = app.Session(_Socket())  # type: ignore[arg-type]
        session.navide_window = True
        app._SESSIONS.add(session)
        window_queue.opened(session)
        return session

    async def name(self, session: app.Session, window_id: str = "window-b") -> None:
        await app.handle_message(session, {
            "id": "ready", "type": "ui.invoke.ready", "payload": {"window_id": window_id},
        })
        await _settle()

    async def open(self, window_id: str = "window-b") -> app.Session:
        session = self.connect()
        await _register(session, "pb", "reviewer", "/ws/beta")
        await self.name(session, window_id)
        return session

    async def close(self, session: app.Session, *, ended: bool = True) -> None:
        """The peer is gone: the send under way fails, or else the next one.
        Its panes go offline only once ws() has ended."""
        socket: Any = session.websocket
        socket.closed = True
        socket.reading.set()
        await _settle()
        await session.send_json({"type": "ws.ping", "payload": {}})
        assert session.dead
        if ended:
            agent_messaging.drop_owner(session)

    async def send(self, label: str) -> None:
        """cli_send up to its broadcast; it may still be waiting for the window."""
        before = set(mcp._mcp_message_status)
        self.sends.append(asyncio.create_task(mcp.cli_send("beta/reviewer", f"step {label}", _ctx())))
        for _ in range(1000):
            if new := set(mcp._mcp_message_status) - before:
                break
            assert not self.sends[-1].done(), self.sends[-1].result()
            await asyncio.sleep(0.005)
        else:
            raise AssertionError("cli_send did not get to its broadcast")
        self.keys[new.pop()] = label
        await _settle()

    def got(self, session: app.Session) -> list[str]:
        """The labels of the messages one connection was sent, in order."""
        frames = self.frames(session)
        for frame in frames:
            assert SHARED["message"].items() <= frame["payload"].items()
        return [self.keys[frame["payload"]["msg_key"]] for frame in frames]

    def frames(self, session: app.Session) -> list[dict[str, Any]]:
        socket: Any = session.websocket
        return [f for f in socket.frames if f.get("type") == "agent_msg.deliver"]

    async def status(self, label: str) -> dict[str, Any]:
        key = next(k for k, v in self.keys.items() if v == label)
        return await mcp.cli_check_message(key, _ctx())

    async def take_back(self, label: str) -> str:
        key = next(k for k, v in self.keys.items() if v == label)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(mcp, "_CANCEL_VERDICT_TIMEOUT_S", 0.01)
            return (await mcp.cli_cancel_message(key, _ctx()))["status"]

    async def typed(self, session: app.Session, label: str) -> None:
        """What the receiving window reports once the pane has the message."""
        key = next(k for k, v in self.keys.items() if v == label)
        await app.handle_message(session, {
            "id": f"done-{label}", "type": "agent_msg.delivered",
            "payload": {"msg_key": key, "ok": True, "reason": ""},
        })
        assert (await self.status(label))["status"] == "delivered"


@pytest.fixture()
async def rig(monkeypatch: pytest.MonkeyPatch) -> Any:
    def reset() -> None:
        agent_messaging._reset_for_test()
        app._SESSIONS.clear()
        mcp._mcp_message_status.clear()

    reset()
    rig = _Rig(_Clock(monkeypatch))
    sender = app.Session(_Socket())  # type: ignore[arg-type]
    sender.window_id = "window-a"
    app._SESSIONS.add(sender)
    await _register(sender, "pa", "sender", "/ws/alpha")
    yield rig
    for task in rig.sends:
        task.cancel()
    await asyncio.gather(*rig.sends, return_exceptions=True)
    reset()


async def test_a_window_that_reads_nothing_for_30s_still_gets_the_message(rig: _Rig) -> None:
    case = SHARED["cases"]["stopped-reading-30s"]
    window = await rig.open()
    window.websocket.reading.clear()  # type: ignore[attr-defined]
    await rig.send("m0")
    await rig.clock.advance(case["away_s"])
    assert rig.got(window) == [] and (await rig.status("m0"))["status"] == "queued"
    window.websocket.reading.set()  # type: ignore[attr-defined]
    await _settle()
    assert [rig.got(window)] == case["sent"]
    await rig.typed(window, "m0")


async def test_a_window_back_within_five_minutes_gets_the_message(rig: _Rig) -> None:
    case = SHARED["cases"]["back-within-5min"]
    old = await rig.open()
    old.websocket.reading.clear()  # type: ignore[attr-defined]
    await rig.send("m0")
    await rig.close(old)
    await rig.clock.advance(case["away_s"])
    new = await rig.open()
    assert [rig.got(old), rig.got(new)] == case["sent"]
    await rig.typed(new, "m0")


async def test_a_message_not_taken_is_lost_after_five_minutes_and_stays_queued(rig: _Rig) -> None:
    """As it is now: nobody sends it again and nobody tells the sender. Only
    asking shows it, by `stale`."""
    case = SHARED["cases"]["back-after-5min"]
    old = await rig.open()
    old.websocket.reading.clear()  # type: ignore[attr-defined]
    await rig.send("m0")
    await rig.close(old)
    await rig.clock.advance(case["away_s"])
    new = await rig.open()
    assert [rig.got(old), rig.got(new)] == case["sent"]
    status = await rig.status("m0")
    assert (status["status"], status["stale"]) == ("queued", True)


async def test_a_message_already_taken_is_not_sent_again_after_five_minutes(rig: _Rig) -> None:
    """The window still has it, waiting for the pane to be free."""
    case = SHARED["cases"]["back-after-5min-already-taken"]
    old = await rig.open()
    await rig.send("m0")
    await rig.close(old)
    await rig.clock.advance(case["away_s"])
    new = await rig.open()
    assert [rig.got(old), rig.got(new)] == case["sent"]
    await rig.typed(new, "m0")


async def test_what_may_have_been_lost_is_sent_again_under_the_same_ids(rig: _Rig) -> None:
    """The backend cannot tell what the page got; the window goes by the id."""
    case = SHARED["cases"]["sent-again"]
    old = await rig.open()
    await rig.send("m0")
    await rig.send("m1")
    await rig.close(old)
    await rig.clock.advance(case["away_s"])
    new = await rig.open()
    assert [rig.got(old), rig.got(new)] == case["sent"]
    assert [f["id"] for f in rig.frames(old)] == [f["id"] for f in rig.frames(new)]


async def test_several_messages_to_one_pane_keep_their_order(rig: _Rig) -> None:
    case = SHARED["cases"]["several-in-order"]
    old = await rig.open()
    old.websocket.reading.clear()  # type: ignore[attr-defined]
    for label in ("m0", "m1", "m2"):  # the first in flight, the others queued
        await rig.send(label)
    await rig.close(old)
    await rig.clock.advance(case["away_s"])
    new = rig.connect()
    await _register(new, "pb", "reviewer", "/ws/beta")
    await rig.send("m3")  # connected, but not known to be that window yet
    await rig.name(new)
    await rig.send("m4")
    assert [rig.got(old), rig.got(new)] == case["sent"]


async def test_a_message_taken_back_while_the_window_reads_nothing_never_arrives(rig: _Rig) -> None:
    window = await rig.open()
    window.websocket.reading.clear()  # type: ignore[attr-defined]
    await rig.send("m0")  # in flight
    await rig.send("m1")
    await rig.clock.advance(5)
    assert await rig.take_back("m1") == "cancelled"
    window.websocket.reading.set()  # type: ignore[attr-defined]
    await _settle()
    assert rig.got(window) == ["m0"]


async def test_a_message_taken_back_while_the_window_is_away_never_arrives(rig: _Rig) -> None:
    old = await rig.open()
    old.websocket.reading.clear()  # type: ignore[attr-defined]
    await rig.send("m0")
    await rig.send("m1")
    await rig.clock.advance(5)
    await rig.close(old)
    assert await rig.take_back("m1") == "cancelled"
    # In flight when the connection went: the page may have it, so only the
    # window can say. It is not sent again either way.
    assert await rig.take_back("m0") == "queued"
    new = await rig.open()
    assert [rig.got(old), rig.got(new)] == [[], []]
    assert "agent_msg.cancel" in [f["type"] for f in new.websocket.frames]  # type: ignore[attr-defined]


async def test_a_message_its_window_has_is_not_called_cancelled_for_another_window(rig: _Rig) -> None:
    """A second window is away and is kept its copy; the pane's own took it."""
    other = rig.connect()
    await rig.name(other, "window-c")
    await rig.close(other)
    window = await rig.open()
    await rig.send("m0")
    assert await rig.take_back("m0") == "queued"
    assert rig.got(window) == ["m0"]
    assert "agent_msg.cancel" in [f["type"] for f in window.websocket.frames]  # type: ignore[attr-defined]


async def test_a_message_sent_to_a_window_not_proven_yet_is_not_called_cancelled(rig: _Rig) -> None:
    """The window is back and named, its proof is late: its place still keeps a copy."""
    await rig.close(await rig.open())
    new = rig.connect()
    new.navide_window = False
    await _register(new, "pb", "reviewer", "/ws/beta")
    await rig.name(new)
    await rig.clock.advance(6)
    await rig.send("m0")
    assert rig.got(new) == ["m0"]
    assert await rig.take_back("m0") == "queued"


async def test_a_message_sent_to_a_window_not_named_yet_is_not_called_cancelled(rig: _Rig) -> None:
    """The window's new connection got it, while its old one still queues it."""
    old = await rig.open()
    old.websocket.reading.clear()  # type: ignore[attr-defined]
    await rig.send("m0")  # in flight on the old one
    new = rig.connect()
    await rig.clock.advance(10)
    await rig.send("m1")
    assert rig.got(new) == ["m1"]
    assert await rig.take_back("m1") == "unconfirmed"
    assert "agent_msg.cancel" in [f["type"] for f in new.websocket.frames]  # type: ignore[attr-defined]
    await rig.typed(new, "m1")  # and what the window says later stands


async def test_a_connection_that_closed_unnamed_with_the_message_leaves_a_withdrawal_open(rig: _Rig) -> None:
    """Its copy went with it; the one kept for the window was never sent."""
    old = await rig.open()
    new = rig.connect()
    await rig.close(old, ended=False)
    await rig.send("m0")
    assert rig.got(new) == ["m0"]
    await rig.close(new)
    assert await rig.take_back("m0") == "unconfirmed"


async def test_a_window_main_refused_that_names_itself_later_has_to_say(rig: _Rig) -> None:
    old = await rig.open()
    old.websocket.reading.clear()  # type: ignore[attr-defined]
    await rig.send("m0")  # in flight on the old one
    new = rig.connect()
    new.navide_window = False
    await app.handle_message(new, {"id": "p", "type": "window.prove", "payload": {"proof": None}})
    await rig.send("m1")
    assert rig.got(new) == ["m1"]
    await rig.name(new)
    assert await rig.take_back("m1") == "queued"


@pytest.mark.parametrize(("kind", "status"), [
    ("editor", "cancelled"), ("plugin host", "cancelled"), ("undeclared", "unconfirmed"),
])
async def test_only_a_connection_that_may_be_the_window_leaves_a_withdrawal_open(
    rig: _Rig, kind: str, status: str
) -> None:
    """Another client is connected for long and gets every message."""
    old = await rig.open()
    other = rig.connect()
    other.navide_window = False
    if kind == "editor":
        await app.handle_message(other, {"id": "p", "type": "window.prove", "payload": {"proof": None}})
    other.host_authenticated = kind == "plugin host"
    await rig.clock.advance(70)
    old.websocket.reading.clear()  # type: ignore[attr-defined]
    await rig.send("m0")  # in flight
    await rig.send("m1")
    assert rig.got(other) == ["m0", "m1"]
    assert await rig.take_back("m1") == status


async def test_a_reloaded_window_does_not_get_what_the_old_page_never_took(rig: _Rig) -> None:
    """As it is now: a reload is a new window id, even within five minutes."""
    old = await rig.open()
    old.websocket.reading.clear()  # type: ignore[attr-defined]
    await rig.send("m0")
    await rig.close(old)
    await rig.clock.advance(121)
    new = await rig.open("window-b-reloaded")
    assert rig.got(new) == []
    status = await rig.status("m0")
    assert (status["status"], status["stale"]) == ("queued", True)


async def test_a_backend_restart_loses_what_no_window_took(rig: _Rig, monkeypatch, tmp_path) -> None:
    """As it is now: the queues are gone and the stored row stays queued."""
    from agent_team_backend.agent_message_status import AgentMessageStatus
    from agent_team_backend.db import Database

    monkeypatch.setattr(app, "agent_message_status", AgentMessageStatus(db=Database(tmp_path / "navide.db")))
    old = await rig.open()
    old.websocket.reading.clear()  # type: ignore[attr-defined]
    await rig.send("m0")
    await rig.close(old)
    await run_in_db_thread(lambda: None)  # the row is written
    for table in (mcp._mcp_message_status, window_queue._LINES, window_queue._PARKS, window_queue._SENT):
        table.clear()  # what a restart leaves
    await rig.clock.advance(121)
    new = await rig.open()
    assert rig.got(new) == []
    status = await rig.status("m0")
    assert (status["status"], status["stale"]) == ("queued", True)


# -- Telling the sender about a message nobody has (app.fail_undelivered) --


@pytest.fixture()
def stores(rig: _Rig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from agent_team_backend.agent_message_log import AgentMessageLog
    from agent_team_backend.agent_message_status import AgentMessageStatus
    from agent_team_backend.db import Database

    db = Database(tmp_path / "navide.db")
    monkeypatch.setattr(app, "agent_message_status", AgentMessageStatus(db=db))
    monkeypatch.setattr(app, "agent_message_log", AgentMessageLog(db=db))
    monkeypatch.setattr(mcp, "message_holders", {})
    # A backend that has been up for a while, on a machine that did not sleep.
    monkeypatch.setattr(mcp, "_ticked_at", time.time())
    monkeypatch.setattr(mcp, "_resumed_at", time.time() - 601)


class _Checks:
    """The check each minute, and the messages the senders were told about."""

    def __init__(self, rig: _Rig) -> None:
        self.rig, self.missing = rig, set()
        self.told: list[tuple[str, str]] = []
        self.target = "beta/reviewer"

    async def run(self, minutes: int = 1) -> list[tuple[str, str]]:
        async def record(event: dict[str, Any], **_: Any) -> None:
            if (payload := event["payload"]).get("from_pane_id"):
                assert payload["ok"] is False and payload["target"] == self.target
                self.told.append((payload["from_pane_id"], self.rig.keys[payload["msg_key"]]))

        start = len(self.told)
        for _ in range(minutes):
            await self.rig.clock.advance(60)
            await run_in_db_thread(lambda: None)
            mcp.windows_coming_back()
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(app, "broadcast", record)
                self.missing = await app.fail_undelivered(self.missing)
        return self.told[start:]


async def _lose(rig: _Rig, *labels: str) -> None:
    """Messages the receiving window never took, and it reloaded: gone."""
    old = await rig.open()
    old.websocket.reading.clear()  # type: ignore[attr-defined]
    for label in labels:
        await rig.send(label)
    await rig.close(old)
    await rig.open("window-b-reloaded")


def _take(rig: _Rig, label: str, status: str) -> None:
    """The row the receiving window writes when it takes a message."""
    key = next(k for k, v in rig.keys.items() if v == label)
    app.agent_message_log.append([{
        "uid": f"row-{label}", "created_at": int(time.time() * 1000), "status": status, "sender": "alpha/sender",
        "recipient": "reviewer", "recipient_workspace": "/ws/beta", "content": label, "correlation_id": key, "envelope_flags": "routed",
    }])


async def test_the_sender_is_told_once_about_a_lost_message(rig: _Rig, stores: None) -> None:
    await _lose(rig, "m0")
    checks = _Checks(rig)
    assert await checks.run(11) == []
    assert (await rig.status("m0"))["status"] == "queued"
    assert await checks.run(3) == [("pa", "m0")]
    status = await rig.status("m0")
    assert (status["status"], status["reason"]) == ("failed", "no-report")


async def test_a_lost_message_is_no_longer_owed_to_its_pane_for_ever(rig: _Rig, stores: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend import user_commands

    await _lose(rig, "m0")
    key = next(k for k, v in rig.keys.items() if v == "m0")
    monkeypatch.setattr(user_commands, "_owed", {"pb": {key: float("inf")}})
    await _Checks(rig).run(14)
    assert user_commands._owed["pb"][key] < float("inf")


async def test_a_backend_restart_tells_about_each_message_once(rig: _Rig, stores: None) -> None:
    await _lose(rig, "m0")
    for told in ([("pa", "m0")], []):  # the second restart has nothing left to tell
        for table in (mcp._mcp_message_status, mcp.message_holders, window_queue._LINES, window_queue._PARKS,
                      window_queue._SENT):
            table.clear()  # what a restart leaves
        mcp._resumed_at = mcp._ticked_at = time.time()
        assert await _Checks(rig).run(13) == told


async def test_one_sender_is_told_about_one_message_a_minute(rig: _Rig, stores: None) -> None:
    await _lose(rig, "m0", "m1", "m2")
    checks = _Checks(rig)
    told = [await checks.run() for _ in range(16)]
    first = told.index([("pa", "m0")])
    assert told[first:first + 3] == [[("pa", "m0")], [("pa", "m1")], [("pa", "m2")]]
    assert sum(map(len, told)) == 3


async def test_a_sender_that_is_away_is_told_when_it_is_back(rig: _Rig, stores: None) -> None:
    await _lose(rig, "m0")
    checks = _Checks(rig)
    sender = agent_messaging._OWNERS["pa"]
    agent_messaging.drop_owner(sender)
    assert await checks.run(15) == []
    await _register(sender, "pa", "sender", "/ws/alpha")
    assert (await rig.status("m0"))["status"] == "queued"
    assert await checks.run(2) == [("pa", "m0")]


@pytest.mark.parametrize(("status", "ends"), [("queued", "queued"), ("delivered", "delivered")])
async def test_a_message_the_window_took_does_not_fail(rig: _Rig, stores: None, status: str, ends: str) -> None:
    await _lose(rig, "m0")
    _take(rig, "m0", status)
    assert await _Checks(rig).run(15) == []
    assert (await rig.status("m0"))["status"] == ends


async def test_the_sender_is_told_when_the_window_that_took_it_closed_for_good(rig: _Rig, stores: None) -> None:
    window = await rig.open()
    await rig.send("m0")
    _take(rig, "m0", "queued")
    await app.handle_message(window, {
        "id": "hold", "type": "agent_msg.hold_update", "payload": {"msg_key": next(iter(rig.keys)), "hold": {"key": "busy"}},
    })
    checks = _Checks(rig)
    assert await checks.run(40) == []  # it is on that window's queue, however long it takes
    await rig.close(window)
    assert await checks.run(5) == [("pa", "m0")]


async def test_a_message_still_kept_for_a_window_does_not_fail(rig: _Rig, stores: None) -> None:
    """A Mac that slept: hours on the wall, seconds for the queues. The window
    is not back yet at the first checks, and then gets its message."""
    old = await rig.open()
    old.websocket.reading.clear()  # type: ignore[attr-defined]
    await rig.send("m0")
    await rig.close(old)
    rig.clock.asleep += 2 * 3600
    checks = _Checks(rig)
    assert await checks.run(3) == []
    new = await rig.open()
    assert rig.got(new) == ["m0"]
    _take(rig, "m0", "queued")
    assert await checks.run(3) == []


async def test_a_message_that_arrives_after_all_ends_delivered(rig: _Rig, stores: None) -> None:
    await _lose(rig, "m0")
    assert await _Checks(rig).run(13) == [("pa", "m0")]
    await rig.typed(await rig.open("window-b-reloaded"), "m0")


@pytest.mark.parametrize(("origin", "target", "age_min"), [
    ("host", "beta/reviewer", 20),
    ("channel", "beta/reviewer", 20),
    ("pa", "0b3f6c1e-2d4a-4f7b-9c58-1a2b3c4d5e6f/beta/reviewer", 20),
    ("pa", "beta/reviewer", 361),
])
async def test_other_senders_other_devices_and_old_messages_are_left_alone(
    rig: _Rig, stores: None, origin: str, target: str, age_min: int
) -> None:
    app.agent_message_status.record_sent(
        "k", created_at=int(time.time() * 1000) - age_min * 60_000, target=target, origin=origin, excerpt="step m0")
    rig.keys["k"] = "m0"
    assert await _Checks(rig).run(3) == []
    assert (await rig.status("m0"))["status"] == "queued"


async def test_a_slash_in_the_name_of_a_pane_here_is_not_another_device(rig: _Rig, stores: None) -> None:
    app.agent_message_status.record_sent(
        "k", created_at=int(time.time() * 1000) - 20 * 60_000, target="beta/fix/bug", origin="pa", excerpt="step m0")
    rig.keys["k"] = "m0"
    checks = _Checks(rig)
    checks.target = "beta/fix/bug"
    assert await checks.run(3) == [("pa", "m0")]
