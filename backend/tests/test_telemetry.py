"""Anonymous usage statistics and crash reports (plan q27-b-c_7fb455)."""

from __future__ import annotations

import asyncio
import json
import socket
from datetime import date
from typing import Any

import pytest

from agent_team_backend import error_ledger, settings_registry as reg, telemetry
from agent_team_backend.db import Database
from agent_team_backend.error_ledger import ErrorLedger

TODAY = date(2026, 12, 23)  # a Wednesday; the last completed week starts 2026-12-14
WEEK = date(2026, 12, 14)
USAGE_KEYS = {"schema", "install_id", "week", "app", "features", "cli", "panes", "errors"}
CRASH_KEYS = {"schema", "install_id", "day", "app", "kind", "reason", "exit_code", "code", "count"}


class FakeTransport:
    def __init__(self, status: int = 202) -> None:
        self.status = status
        self.posts: list[tuple[str, bytes]] = []
        self.deletes: list[str] = []
        self.fail = False

    async def post(self, path: str, body: bytes) -> int:
        self.posts.append((path, body))
        return self.status

    async def delete(self, path: str) -> int:
        self.deletes.append(path)
        if self.fail:
            raise OSError("offline")
        return 204


class FakeSources:
    def __init__(self) -> None:
        self.codes: list[str] = []

    def features(self, first: date, last: date) -> dict[str, int]:
        return {"pane_opened": 12, "message_sent": 0}

    def cli(self, start: float, end: float) -> dict[str, int]:
        return {"claude": 250, "codex": 3}

    def panes(self, start: float, end: float) -> int:
        return 4

    def error_codes(self, start: float, end: float) -> list[str]:
        return self.codes

    def error_group(self, code: str) -> str:
        return telemetry._fallback_error_group(code)


@pytest.fixture
def made(tmp_path, monkeypatch):
    # These are about what happens once the service exists; section f is about before.
    monkeypatch.setattr(telemetry, "SERVICE_READY", True, raising=False)
    calls: list[FakeTransport] = []
    transport = FakeTransport()

    def factory() -> FakeTransport:
        calls.append(transport)
        return transport

    db = Database(tmp_path / "navide.db")
    service = telemetry.Telemetry(db, transport_factory=factory, sources=FakeSources(), today=lambda: TODAY)
    # The 6 h loop's task is created as usual but never ticks by itself: each test ticks.
    service._loop = lambda: asyncio.sleep(3600)
    yield service, transport, calls
    service._loop_task and service._loop_task.cancel()
    service._crash_task and service._crash_task.cancel()


@pytest.fixture
def no_sockets(monkeypatch):
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a network connection was attempted")

    def loopback_only(original):
        # On Windows socket.socketpair connects over 127.0.0.1, and the event loop
        # makes one for its self-pipe: that is not the network.
        def connect(sock: socket.socket, address: Any) -> Any:
            if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
                return original(sock, address)
            refuse()

        return connect

    monkeypatch.setattr(socket.socket, "connect", loopback_only(socket.socket.connect))
    monkeypatch.setattr(socket.socket, "connect_ex", loopback_only(socket.socket.connect_ex))
    monkeypatch.setattr(socket, "create_connection", refuse)


# ── a. nothing without consent ────────────────────────────────────────────


async def test_with_both_switches_off_nothing_connects_or_runs(made, no_sockets, monkeypatch) -> None:
    service, transport, calls = made
    monkeypatch.setattr(telemetry, "HttpTransport", lambda *a, **k: pytest.fail("client constructed"))
    service.start()
    assert service._loop_task is None and service._crash_task is None
    await service.tick()
    # Across a week boundary as well.
    service._today = lambda: date(2026, 12, 28)
    await service.tick()
    await service.send_usage()
    await service.send_crashes()
    assert service.record_crash({"kind": "renderer_gone", "reason": "crashed", "exit_code": 1,
                                 "code": "main.uncaught"}) is False
    assert service._crash_task is None
    assert calls == [] and transport.posts == [] and transport.deletes == []
    assert service.state()["outbox"] is None
    assert service._db.kv_get(telemetry.CRASH_KEY) is None


# ── b. preview is what is sent ────────────────────────────────────────────


def _add_calls(service: telemetry.Telemetry, vendor: str, n: int) -> None:
    ts = int(telemetry._local_ts(WEEK)) + 60
    with service._db.transaction() as cur:
        cur.execute("CREATE TABLE IF NOT EXISTS usage_calls (vendor TEXT, ts INTEGER)")
        cur.executemany("INSERT INTO usage_calls VALUES (?, ?)", [(vendor, ts)] * n)


@pytest.mark.parametrize("consent_first", [False, True], ids=["switch-on", "consent-dialog"])
async def test_usage_preview_is_the_bytes_sent_even_if_the_data_changes(made, consent_first: bool) -> None:
    service, transport, _ = made
    service.sources = telemetry.Sources(service._db)
    _add_calls(service, "claude", 3)
    if not consent_first:
        await service.set(usage_enabled=True)
    # With usage off this is the consent dialog's preview, before switching on.
    preview = service.preview("usage")
    assert preview["frozen"] is (not consent_first)
    _add_calls(service, "claude", 300)
    _add_calls(service, "codex", 5)
    if consent_first:
        await service.set(usage_enabled=True)
    assert service.preview("usage")["body"] == preview["body"]
    await service.send_usage()
    [(path, body)] = transport.posts
    assert path == "/usage" and body == preview["body"].encode("utf-8")
    assert json.loads(body)["cli"] == {"claude": "1-9"}
    assert service.last_sent_body() == preview["body"]
    # Sent once a week only.
    await service.send_usage()
    assert len(transport.posts) == 1


async def test_a_frozen_outbox_is_previewed_and_sent_unchanged(made) -> None:
    service, transport, _ = made
    await service.set(usage_enabled=True)
    transport.status = 503
    await service.send_usage()
    frozen = service.preview("usage")
    assert frozen["frozen"] is True
    service.sources.codes = ["changed.after_freeze"]
    transport.status = 202
    await service.send_usage()
    assert transport.posts[-1][1] == frozen["body"].encode("utf-8")


async def test_crash_preview_is_the_bytes_sent(made) -> None:
    service, transport, _ = made
    await service.set(crash_enabled=True)
    assert service.preview("crash")["frozen"] is False
    event = {"kind": "child_process_gone", "reason": "oom", "exit_code": 9, "code": "gpu-crash"}
    service.record_crash(event)
    first = service.preview("crash")
    assert first["frozen"] is True and json.loads(first["body"])["count"] == 1
    await service.send_crashes()
    [(path, body)] = transport.posts
    assert path == "/crash" and body == first["body"].encode("utf-8")
    assert json.loads(body)["code"] == "gpu_crash"
    # A later event is a new body, which the next preview shows and the send posts.
    service.record_crash(event)
    second = service.preview("crash")
    assert json.loads(second["body"])["count"] == 2
    await service.send_crashes()
    assert transport.posts[-1][1] == second["body"].encode("utf-8")


async def test_crash_counts_are_cumulative_per_day(made) -> None:
    service, transport, _ = made
    await service.set(crash_enabled=True)
    event = {"kind": "renderer_gone", "reason": "weird", "exit_code": 2**40, "code": "Bad Code!"}
    service.record_crash(event)
    await service.send_crashes()
    service.record_crash(event)
    service.record_crash(event)
    await service.send_crashes()
    counts = [json.loads(b)["count"] for _, b in transport.posts]
    assert counts == [1, 3]
    last = json.loads(transport.posts[-1][1])
    assert last["reason"] == "other" and last["code"] == "other" and last["exit_code"] == 2**31 - 1


# ── c. only the allowed fields leave ──────────────────────────────────────


async def test_payloads_carry_only_whitelisted_fields(made, tmp_path, monkeypatch) -> None:
    service, transport, _ = made
    ledger = ErrorLedger(tmp_path / "logs" / "errors.jsonl")
    monkeypatch.setattr(error_ledger, "_ledger", ledger)
    secrets = ["/Users/x/secret-repo", "someone@example.com", "secret-workspace-name"]
    ledger.record("backend", "error", "login.expired /Users/x/secret-repo",
                  "someone@example.com failed in secret-workspace-name", workspace="/Users/x/secret-repo")
    ledger.record("backend", "error", "someone@example.com", "x")
    service.sources = telemetry.Sources(service._db)
    with service._db.transaction() as cur:
        cur.execute("CREATE TABLE usage_calls (vendor TEXT, ts INTEGER, cwd TEXT, model TEXT)")
        cur.execute("INSERT INTO usage_calls VALUES ('claude', ?, '/Users/x/secret-repo', 'm')",
                    (int(telemetry._local_ts(WEEK)) + 60,))
        cur.execute("INSERT INTO usage_calls VALUES ('Bad/Vendor', ?, '', 'm')",
                    (int(telemetry._local_ts(WEEK)) + 60,))
    monkeypatch.setattr(telemetry.Sources, "error_codes",
                        lambda self, start, end: [str(e["code"]) for e in ledger.read(limit=100)])
    await service.set(usage_enabled=True, crash_enabled=True)
    service.record_crash({"kind": "main_uncaught", "reason": "crashed", "exit_code": 1,
                          "code": "/Users/x/secret-repo"})
    await service.send_usage()
    await service.send_crashes()
    usage, crash = (json.loads(b) for _, b in transport.posts)
    for _, body in transport.posts:
        text = body.decode("utf-8")
        assert not any(s in text for s in secrets), text
    assert set(usage) == USAGE_KEYS and set(crash) == CRASH_KEYS
    assert set(usage["app"]) == {"version", "channel", "os", "arch"}
    assert set(crash["app"]) == {"version", "os", "arch"}
    assert usage["cli"] == {"claude": "1-9"}
    assert usage["errors"] == {"timeout": "0", "quota": "0", "login": "1-9", "other": "1-9"}
    assert usage["week"] == "2026-12-14" and crash["code"] == "other"
    assert all(v in telemetry.BUCKETS for v in usage["errors"].values())


# ── d. switching off, deleting, https ─────────────────────────────────────


async def test_switching_off_stops_sending(made) -> None:
    service, transport, _ = made
    await service.set(usage_enabled=True, crash_enabled=True)
    assert service._loop_task is not None
    await service.set(usage_enabled=False, crash_enabled=False)
    assert service._loop_task is None
    service._today = lambda: date(2026, 12, 30)
    assert service.record_crash({"kind": "backend_exit", "reason": "killed", "exit_code": 1, "code": "x"}) is False
    await service.send_usage()
    await service.send_crashes()
    assert transport.posts == []


async def test_a_failed_delete_is_retried_until_it_succeeds(made) -> None:
    service, transport, _ = made
    await service.set(usage_enabled=True)
    await service.send_usage()
    old_id = service.settings()["install_id"]
    transport.fail = True
    assert await service.set(usage_enabled=False, delete_sent=True) and service.status()["delete_pending"]
    assert service._loop_task is not None  # kept alive for the retry only
    await service.tick()
    assert service.status()["delete_pending"] is True
    transport.fail = False
    await service.tick()
    assert transport.deletes == [f"/installs/{old_id}"] * 3
    assert service.status()["delete_pending"] is False and service.status()["last_sent"] is None
    await service.set(usage_enabled=True)
    assert service.settings()["install_id"] not in (None, old_id)


async def test_a_refused_body_is_dropped_not_retried(made) -> None:
    service, transport, _ = made
    transport.status = 400
    await service.set(usage_enabled=True)
    await service.send_usage()
    await service.send_usage()
    assert len(transport.posts) == 1 and service.state()["outbox"] is None


def test_a_non_https_base_is_refused() -> None:
    with pytest.raises(ValueError):
        telemetry.HttpTransport("http://server.navide.dev/telemetry/v1")
    telemetry.HttpTransport()  # constructing does not connect


# ── e. registry ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("key", ["telemetry.usage_enabled", "telemetry.crash_enabled"])
def test_the_switches_are_registered_off_and_need_confirmation_to_turn_on(key: str) -> None:
    spec = reg.lookup(key)
    assert spec is not None and spec.default is False and spec.type == "bool" and spec.safer is False
    assert reg.tier_for(spec, False, True) == "b"
    assert reg.tier_for(spec, True, False) == "a"
    assert key in reg.NAMES


# ── f. before the service exists ──────────────────────────────────────────


class RedirectingTransport(FakeTransport):
    """Answers every request with a redirect, which the app does not follow."""

    def __init__(self) -> None:
        super().__init__(status=301)

    async def delete(self, path: str) -> int:
        self.deletes.append(path)
        return self.status


OLD_ID = "00000000-0000-4000-8000-000000000001"
NEW_ID = "00000000-0000-4000-8000-000000000002"


@pytest.fixture
async def waiting(tmp_path, monkeypatch, no_sockets):
    """A maker of instances over one database, each a start of the app, with
    the real loop and no waiting between its ticks."""
    monkeypatch.setattr(telemetry, "TICK_S", 0.005)
    monkeypatch.setattr(telemetry, "CRASH_DELAY_S", 0.005)
    db = Database(tmp_path / "navide.db")
    transport = RedirectingTransport()
    made: list[telemetry.Telemetry] = []

    def start() -> telemetry.Telemetry:
        service = telemetry.Telemetry(db, transport_factory=lambda: transport, sources=FakeSources(),
                                      today=lambda: TODAY)
        made.append(service)
        service.start()
        return service

    yield start, transport, db
    for service in made:
        await service.stop()


async def _connections(transport: FakeTransport) -> int:
    await asyncio.sleep(0.1)  # some twenty ticks
    return len(transport.posts) + len(transport.deletes)


CRASH = {"kind": "renderer_gone", "reason": "crashed", "exit_code": 1, "code": "main.uncaught"}


def test_the_service_does_not_exist_yet() -> None:
    assert telemetry.SERVICE_READY is False


@pytest.mark.parametrize("ready", [False, True])
def test_the_window_is_told_whether_anything_is_sent(tmp_path, monkeypatch, ready: bool) -> None:
    monkeypatch.setattr(telemetry, "SERVICE_READY", ready)
    service = telemetry.Telemetry(Database(tmp_path / "navide.db"), sources=FakeSources(), today=lambda: TODAY)
    assert service.status()["service_ready"] is ready


async def test_turned_on_nothing_connects_and_the_choice_is_kept(waiting) -> None:
    start, transport, _ = waiting
    service = start()
    status = await service.set(usage_enabled=True, crash_enabled=True)
    service.record_crash(CRASH)
    assert await _connections(transport) == 0
    await service.tick()
    await service.send_crashes()
    assert await _connections(transport) == 0
    assert status["usage_enabled"] is True and status["crash_enabled"] is True


async def test_turned_off_nothing_connects(waiting) -> None:
    start, transport, _ = waiting
    service = start()
    await service.set(usage_enabled=True, crash_enabled=True)
    status = await service.set(usage_enabled=False, crash_enabled=False, delete_sent=True)
    assert await _connections(transport) == 0
    assert status["usage_enabled"] is False and status["crash_enabled"] is False


async def test_deleting_clears_this_computer_and_keeps_only_the_id(waiting) -> None:
    start, transport, db = waiting
    db.kv_set(telemetry.SETTINGS_KEY, {"usage_enabled": True, "crash_enabled": True, "install_id": OLD_ID}, now=0)
    db.kv_set(telemetry.STATE_KEY, {"last_sent": {"kind": "usage", "at": 1, "body": "{}"}}, now=0)
    service = start()
    service.record_crash(CRASH)
    service.preview("usage")
    assert await service.delete_sent() is False
    assert await _connections(transport) == 0
    assert service._crash_queue() == [] and service.state()["outbox"] is None
    assert service.settings() == {"usage_enabled": True, "crash_enabled": True, "install_id": None}
    status = service.status()
    assert status["last_sent"] is None and status["delete_pending"] is True
    assert db.kv_get(telemetry.DELETES_KEY) == [OLD_ID]
    assert OLD_ID not in json.dumps([db.kv_get(k) for k in (telemetry.SETTINGS_KEY, telemetry.STATE_KEY, telemetry.CRASH_KEY)])


async def test_opened_again_nothing_connects(waiting) -> None:
    start, transport, _ = waiting
    first = start()
    await first.set(usage_enabled=True, crash_enabled=True)
    first.record_crash(CRASH)
    await first.stop()
    second = start()
    assert await _connections(transport) == 0
    assert second.settings()["usage_enabled"] is True and second.settings()["crash_enabled"] is True


@pytest.mark.parametrize("enabled", [False, True], ids=["switches-off", "switches-on"])
async def test_a_delete_left_by_an_earlier_version_is_not_sent(waiting, enabled: bool) -> None:
    start, transport, db = waiting
    db.kv_set(telemetry.SETTINGS_KEY, {"usage_enabled": enabled, "crash_enabled": enabled}, now=0)
    db.kv_set(telemetry.STATE_KEY, {"delete_pending": OLD_ID}, now=0)
    service = start()
    assert await _connections(transport) == 0
    assert service.status()["delete_pending"] is True


async def _asked_twice(start, db) -> None:
    """A delete left by an earlier version, and one more asked for before the service."""
    db.kv_set(telemetry.SETTINGS_KEY, {"usage_enabled": True, "crash_enabled": True, "install_id": NEW_ID}, now=0)
    db.kv_set(telemetry.STATE_KEY, {"delete_pending": OLD_ID}, now=0)
    service = start()
    await service.delete_sent()
    await service.stop()


async def test_one_more_delete_keeps_the_one_that_waits(waiting) -> None:
    start, transport, db = waiting
    await _asked_twice(start, db)
    again = start()
    assert again._deletes() == [OLD_ID, NEW_ID]
    await again.delete_sent()  # no id since: nothing to add
    assert again._deletes() == [OLD_ID, NEW_ID] and await _connections(transport) == 0


@pytest.mark.parametrize("enabled", [False, True], ids=["switches-off", "switches-on"])
@pytest.mark.parametrize("status", [204, 404], ids=["done", "not-there"])
async def test_the_deletes_that_waited_go_out_first_once_there_is_a_service(
        waiting, monkeypatch, enabled: bool, status: int) -> None:
    start, transport, db = waiting
    await _asked_twice(start, db)
    db.kv_set(telemetry.SETTINGS_KEY, {"usage_enabled": enabled, "crash_enabled": enabled}, now=0)
    order: list[str] = []
    monkeypatch.setattr(transport, "delete", lambda path: _answer(order, path, status))
    monkeypatch.setattr(transport, "post", lambda path, body: _answer(order, path, 202))
    monkeypatch.setattr(telemetry, "SERVICE_READY", True)
    service = start()
    service._today = lambda: date(2026, 12, 30)  # a full week later: a summary is due as well
    await _connections(transport)
    deletes = [f"/installs/{OLD_ID}", f"/installs/{NEW_ID}"]
    assert order == [*deletes, *(["/usage"] if enabled else [])]
    assert service._deletes() == [] and service.status()["delete_pending"] is False


async def _answer(order: list[str], path: str, status: int) -> int:
    order.append(path)
    return status


@pytest.mark.parametrize("left", ["a-preview", "a-delete-in-the-list"])
async def test_where_no_switch_was_ever_on_nothing_connects_even_for_a_delete(waiting, monkeypatch, left: str) -> None:
    start, transport, db = waiting
    if left == "a-delete-in-the-list":
        db.kv_set(telemetry.DELETES_KEY, [OLD_ID], now=0)
    before = start()
    if left == "a-preview":
        before.preview("usage")
        before.preview("crash")
        assert before.settings()["install_id"]
    await before.delete_sent()
    await before.set(usage_enabled=False, crash_enabled=False, delete_sent=True)
    monkeypatch.setattr(telemetry, "SERVICE_READY", True)
    after = start()
    await after.delete_sent()
    await after.tick()
    assert await _connections(transport) == 0
    assert after._loop_task is None and after.status()["delete_pending"] is False


async def test_the_delete_an_earlier_version_left_goes_out_once_and_alone(waiting, monkeypatch) -> None:
    start, transport, db = waiting
    db.kv_set(telemetry.STATE_KEY, {"delete_pending": OLD_ID}, now=0)
    transport.status = 204
    monkeypatch.setattr(telemetry, "SERVICE_READY", True)
    service = start()
    await _connections(transport)
    assert transport.deletes == [f"/installs/{OLD_ID}"] and transport.posts == []
    assert service._deletes() == [] and service.state()["delete_pending"] is None


async def test_a_switch_an_earlier_version_had_on_counts_after_it_is_turned_off(waiting) -> None:
    start, transport, db = waiting
    db.kv_set(telemetry.SETTINGS_KEY, {"usage_enabled": True, "crash_enabled": False, "install_id": OLD_ID}, now=0)
    service = start()
    await service.set(usage_enabled=False)
    await service.delete_sent()  # the window asks for it only then
    assert service._deletes() == [OLD_ID] and await _connections(transport) == 0


async def test_a_delete_the_server_refuses_waits_and_the_others_go(waiting, monkeypatch) -> None:
    start, transport, db = waiting
    await _asked_twice(start, db)
    order: list[str] = []
    monkeypatch.setattr(transport, "delete", lambda path: _answer(order, path, 503 if path.endswith(OLD_ID) else 204))
    monkeypatch.setattr(telemetry, "TICK_S", 3600)
    monkeypatch.setattr(telemetry, "SERVICE_READY", True)
    service = start()
    await _connections(transport)
    assert order == [f"/installs/{OLD_ID}", f"/installs/{NEW_ID}"]
    assert service._deletes() == [OLD_ID] and service.status()["delete_pending"] is True


async def test_with_no_answer_every_delete_that_waits_is_kept(waiting, monkeypatch) -> None:
    start, transport, db = waiting
    await _asked_twice(start, db)
    asked: list[str] = []

    async def offline(path: str) -> int:
        asked.append(path)
        raise OSError("offline")

    monkeypatch.setattr(transport, "delete", offline)
    monkeypatch.setattr(telemetry, "SERVICE_READY", True)
    service = start()
    await _connections(transport)
    assert set(asked) == {f"/installs/{OLD_ID}"} and service._deletes() == [OLD_ID, NEW_ID]


@pytest.mark.parametrize("ready, day", [(False, None), (True, "2026-12-21")])
async def test_a_next_send_day_is_given_only_when_something_will_be_sent(
        waiting, monkeypatch, ready: bool, day: str | None) -> None:
    monkeypatch.setattr(telemetry, "SERVICE_READY", ready, raising=False)
    _, _, db = waiting
    db.kv_set(telemetry.SETTINGS_KEY, {"usage_enabled": True}, now=0)
    # Not started: only the answer to the window is asked for.
    service = telemetry.Telemetry(db, sources=FakeSources(), today=lambda: TODAY)
    assert service.status()["next_usage_send_day"] == day


async def test_what_piled_up_before_the_service_is_never_sent_later(waiting, monkeypatch) -> None:
    start, transport, db = waiting
    db.kv_set(telemetry.SETTINGS_KEY, {"usage_enabled": True, "crash_enabled": True, "install_id": OLD_ID}, now=0)
    db.kv_set(telemetry.STATE_KEY, {"delete_pending": OLD_ID}, now=0)
    before = start()
    before.record_crash(CRASH)
    before.preview("usage")
    await before.stop()

    transport.status = 202
    monkeypatch.setattr(telemetry, "SERVICE_READY", True, raising=False)
    after = start()
    await _connections(transport)
    assert transport.posts == [] and set(transport.deletes) == {f"/installs/{OLD_ID}"}
    assert after.settings()["usage_enabled"] is True and after.settings()["crash_enabled"] is True
    # The next full week is sent as usual, also after another start.
    await after.stop()
    again = start()
    again._today = lambda: date(2026, 12, 30)
    await again.send_usage()
    assert [json.loads(body)["week"] for path, body in transport.posts if path == "/usage"] == ["2026-12-21"]


async def test_a_redirect_is_neither_a_send_nor_a_refusal(made) -> None:
    service, transport, _ = made
    transport.status = 301
    await service.set(usage_enabled=True, crash_enabled=True)
    service.record_crash(CRASH)
    for _ in range(2):
        await service.send_usage()
        await service.send_crashes()
    assert [path for path, _ in transport.posts] == ["/usage", "/crash"] * 2
    assert service.status()["last_sent"] is None and service.status()["pending_crash_count"] == 1
