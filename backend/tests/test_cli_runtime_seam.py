"""The seam to the Rust CLI runtime when the process misbehaves.

``test_cli_runtime_parity.py`` shows that the runtime's answers are main's.
This file shows that a process which stalls, dies or is missing can never stop
a reader: the call times out or fails over to the Python reader, the switch
can always be turned off at once, a crash loop is given up on, and
``status()`` says who answered.

The misbehaving processes are small scripts started in place of the binary
(``NAVIDE_CLI_RUNTIME_BIN``).
"""

from __future__ import annotations

import base64
import collections
import dataclasses
import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from agent_team_backend import cli_runtime, osplat, rich_images
from agent_team_backend.cli_vendors.registry import vendor as cli_vendor
from tests import cli_runtime_build
from tests import test_cli_runtime_parity as parity

pytestmark = pytest.mark.skipif(osplat.platform_id == "win32", reason="the stand-in processes are #! scripts")

#: Answers the handshake (it observes qwen), then reads requests and never answers.
STALLS = """
seen = open(sys.argv[0] + ".log", "a")
for line in sys.stdin:
    request = json.loads(line)
    seen.write(request["op"] + "\\n")
    seen.flush()
    if request["op"] == "observes":
        print(json.dumps({"id": request["id"], "ok": True, "result": __OBSERVES__}), flush=True)
"""

#: Exits as soon as it starts.
DIES = """
with open(sys.argv[0] + ".log", "a") as seen:
    seen.write("start\\n")
sys.exit(3)
"""


def _observes(**runtime: str) -> dict:
    """The handshake answer of a process built from this checkout (it observes
    qwen); ``runtime`` overrides what it says its build is."""
    build = {"version": cli_runtime.RUNTIME_VERSION, **runtime}
    return {"qwen": {"cwd": "written"}, cli_runtime.RUNTIME_KEY: build}


def _stand_in(tmp_path: Path, body: str, observes: dict | None = None) -> Path:
    """A script that runs in place of the binary; ``__OBSERVES__`` in its body
    is its handshake answer (by default a process built from this checkout)."""
    script = tmp_path / "stand-in-runtime"
    body = body.replace("__OBSERVES__", repr(observes if observes is not None else _observes()))
    script.write_text(f"#!{sys.executable}\nimport json, sys\n{body}", encoding="utf-8")
    script.chmod(0o755)
    return script


def _seen(script: Path) -> list[str]:
    log_file = Path(str(script) + ".log")
    return log_file.read_text(encoding="utf-8").split() if log_file.exists() else []


@pytest.fixture
def routes(pytestconfig: pytest.Config) -> int:
    """How many routes one reader call passes through: `wrap` routes the
    instance, and under ``-p tests.cli_runtime_on`` the class is routed as
    well. A call the runtime declines is counted once by each."""
    return 2 if pytestconfig.pluginmanager.has_plugin("tests.cli_runtime_on") else 1


def _wait_for(done: Callable[[], bool], seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < deadline, "timed out waiting"
        time.sleep(0.02)


@pytest.fixture
def seam(monkeypatch: pytest.MonkeyPatch):
    """The switch off and the counters empty; both as they were afterwards."""
    before = cli_runtime.enabled()
    monkeypatch.setattr(cli_runtime, "_counts", {})
    cli_runtime.apply(False)
    yield cli_runtime
    cli_runtime.apply(False)
    cli_runtime.apply(before)


def _qwen(tmp_path: Path) -> tuple[Any, Path]:
    """A wrapped reader and an empty chat it can read."""
    chat = tmp_path / "chat.jsonl"
    chat.write_text("", encoding="utf-8")
    return cli_runtime.wrap(cli_vendor("qwen").make_log_reader()), chat


def test_a_stalled_process_times_out_and_python_answers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam,
                                                        routes: int) -> None:
    exe = _stand_in(tmp_path, STALLS)
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    monkeypatch.setattr(cli_runtime, "CALL_TIMEOUT_S", 0.4)
    monkeypatch.setattr(cli_runtime, "BACKOFF_BASE_S", 1000.0)
    scenario = parity._scenarios()["qwen_0_25"]
    expected = parity._run(scenario, tmp_path / "py", parity._python_reader("qwen"), monkeypatch)
    seam.apply(True)
    started = time.monotonic()
    wrapped = parity._run(scenario, tmp_path / "rt",
                          lambda: cli_runtime.wrap(cli_vendor("qwen").make_log_reader()), monkeypatch)
    assert time.monotonic() - started < 5.0, "one timeout, then no more waiting"
    assert parity._compared(wrapped).replace("/rt", "/py") == parity._compared(expected)
    # The stalled process got exactly one reader call, was killed, and is not
    # started again before its delay.
    assert _seen(exe) == ["observes", "usage"]
    counts = seam.status()["calls"]["qwen"]
    assert counts["rust"] == 0
    # Every routed call is one fallback: usage and activity for each step, the
    # turns call, and the `parse_activity` that Python's own turns read makes
    # through the reader (a routed method too), once per route.
    assert counts["fallback"] == (2 * len(scenario["steps"]) + 1 + 1) * routes
    assert seam.status()["state"] == "waiting-to-restart"


def test_switching_off_returns_at_once_and_frees_a_stalled_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                seam) -> None:
    exe = _stand_in(tmp_path, STALLS)
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    monkeypatch.setattr(cli_runtime, "CALL_TIMEOUT_S", 120.0)
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    results: list[Any] = []
    caller = threading.Thread(target=lambda: results.append(reader.parse_incremental(chat, {})), daemon=True)
    caller.start()
    _wait_for(lambda: "usage" in _seen(exe))
    assert caller.is_alive(), "the call is waiting on the stalled process"

    started = time.monotonic()
    seam.apply(False)
    assert time.monotonic() - started < 1.0, "the escape hatch does not wait for the call"

    caller.join(5.0)
    assert not caller.is_alive(), "killing the process woke the waiting call"
    assert results and results[0].events == []
    assert seam.status()["state"] == "off"


def test_a_process_that_keeps_dying_is_given_up_on_and_said_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                 seam, caplog: pytest.LogCaptureFixture) -> None:
    exe = _stand_in(tmp_path, DIES)
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    monkeypatch.setattr(cli_runtime, "BACKOFF_BASE_S", 0.0)
    monkeypatch.setattr(cli_runtime, "BREAKER_FAILURES", 3)
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    with caplog.at_level(logging.WARNING, logger=cli_runtime.log.name):
        for _ in range(8):
            assert reader.parse_incremental(chat, {}).events == []
    assert _seen(exe) == ["start"] * 3, "three starts, then none"
    assert seam.status()["state"] == "stopped-after-failures"
    assert len([r for r in caplog.records if "in a row" in r.getMessage()]) == 1

    # Flipping the switch is the way back: the process is started again.
    seam.apply(False)
    seam.apply(True)
    reader.parse_incremental(chat, {})
    assert len(_seen(exe)) > 3


def test_a_failed_process_is_not_restarted_before_its_delay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                            seam) -> None:
    exe = _stand_in(tmp_path, DIES)
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    monkeypatch.setattr(cli_runtime, "BACKOFF_BASE_S", 1000.0)
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    for _ in range(6):
        reader.parse_incremental(chat, {})
    assert _seen(exe) == ["start"]
    assert seam.status()["state"] == "waiting-to-restart"
    assert seam.status()["failures"] == 1


#: Answers the handshake, reads `sys.argv[0].count` usage requests without
#: answering any, then exits: every caller is waiting when it dies.
DIES_WITH_CALLERS_WAITING = """
waiting = 0
for line in sys.stdin:
    request = json.loads(line)
    if request["op"] == "observes":
        print(json.dumps({"id": request["id"], "ok": True, "result": __OBSERVES__}), flush=True)
        continue
    waiting += 1
    if waiting == int(open(sys.argv[0] + ".count").read()):
        sys.exit(3)
"""


def test_one_dead_process_is_one_failure_however_many_callers_waited(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                     seam, routes: int) -> None:
    callers = cli_runtime.BREAKER_FAILURES + 3
    exe = _stand_in(tmp_path, DIES_WITH_CALLERS_WAITING)
    Path(str(exe) + ".count").write_text(str(callers), encoding="utf-8")
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    monkeypatch.setattr(cli_runtime, "BACKOFF_BASE_S", 1000.0)
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    # One call first, so the process is up and has said what it observes:
    # every thread below then goes straight to its own request.
    assert cli_runtime._client_for_call() is not None and cli_runtime._observed(cli_runtime._client) == {
        "qwen": {"cwd": "written"}}, "the CLIs it observes, without the build's identity"

    start = threading.Barrier(callers)
    results: list[Any] = []

    def call() -> None:
        start.wait(10.0)
        results.append(reader.parse_incremental(chat, {}))

    threads = [threading.Thread(target=call, daemon=True) for _ in range(callers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15.0)
    assert not any(thread.is_alive() for thread in threads)
    assert len(results) == callers and all(result.events == [] for result in results), "Python answered every caller"

    status = seam.status()
    assert status["failures"] == 1, "the process died once"
    assert status["state"] == "waiting-to-restart", "one death does not trip the breaker"
    assert status["calls"]["qwen"]["fallback"] == callers * routes


def test_one_failed_start_is_one_attempt_and_one_failure_however_many_callers_wanted_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam) -> None:
    callers = cli_runtime.BREAKER_FAILURES + 3
    present = tmp_path / "navide-cli-runtime"
    present.write_text("", encoding="utf-8")
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(present))
    monkeypatch.setattr(cli_runtime, "BACKOFF_BASE_S", 1000.0)
    attempts: list[int] = []
    meet = threading.Barrier(callers)

    def popen_fails(_exe: Path) -> Any:
        attempts.append(1)
        try:
            meet.wait(1.0)  # every caller that tries to start is here together, if any but one does
        except threading.BrokenBarrierError:
            pass
        raise OSError("EAGAIN: the process limit")

    monkeypatch.setattr(cli_runtime, "_Client", popen_fails)
    reader, chat = _qwen(tmp_path)
    seam.apply(True)

    start = threading.Barrier(callers)
    results: list[Any] = []

    def call() -> None:
        start.wait(10.0)
        results.append(reader.parse_incremental(chat, {}))

    threads = [threading.Thread(target=call, daemon=True) for _ in range(callers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15.0)
    assert not any(thread.is_alive() for thread in threads)
    assert len(results) == callers and all(result.events == [] for result in results), "Python answered every caller"

    assert len(attempts) == 1, "one caller started the process; the rest used Python for that call"
    status = seam.status()
    assert status["failures"] == 1, "the start failed once"
    assert status["state"] == "waiting-to-restart", "one failed start does not trip the breaker"


def test_a_start_that_cannot_get_a_thread_falls_back_backs_off_and_kills_the_child(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam) -> None:
    exe = _stand_in(tmp_path, STALLS)
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    monkeypatch.setattr(cli_runtime, "BACKOFF_BASE_S", 1000.0)
    children: list[Any] = []
    real_popen = subprocess.Popen

    def popen(*args: Any, **kwargs: Any) -> Any:
        children.append(real_popen(*args, **kwargs))  # the start itself succeeds
        return children[-1]

    class OutOfThreads(threading.Thread):
        def start(self) -> None:
            if self.name == "cli-runtime-read":
                raise RuntimeError("can't start new thread")
            super().start()

    monkeypatch.setattr(cli_runtime.subprocess, "Popen", popen)
    monkeypatch.setattr(cli_runtime, "threading", SimpleNamespace(Thread=OutOfThreads, Lock=threading.Lock,
                                                                  Event=threading.Event, local=threading.local))
    reader, chat = _qwen(tmp_path)
    seam.apply(True)

    assert reader.parse_incremental(chat, {}).events == [], "Python answered"
    status = seam.status()
    assert status["failures"] == 1 and status["state"] == "waiting-to-restart"
    assert len(children) == 1 and children[0].poll() is not None, "the child was killed and reaped"


def test_calls_during_a_start_are_deferred_not_faults_and_the_state_says_starting(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, caplog: pytest.LogCaptureFixture) -> None:
    present = tmp_path / "navide-cli-runtime"
    present.write_text("", encoding="utf-8")
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(present))
    monkeypatch.setattr(cli_runtime, "BACKOFF_BASE_S", 1000.0)
    monkeypatch.setattr(cli_runtime, "SLOW_START_S", 0.05)
    entered, release = threading.Event(), threading.Event()

    def held_start(_exe: Path) -> Any:
        entered.set()
        release.wait(10.0)
        raise OSError("the start failed in the end")

    monkeypatch.setattr(cli_runtime, "_Client", held_start)
    seam.apply(True)
    starter = threading.Thread(target=lambda: cli_runtime._call("qwen", "usage"), daemon=True)
    starter.start()
    assert entered.wait(10.0)
    assert seam.status()["state"] == "starting"

    with caplog.at_level(logging.WARNING, logger=cli_runtime.log.name):
        time.sleep(0.1)
        for _ in range(3):
            assert cli_runtime._call("qwen", "usage") is None
    assert seam.status()["calls"] == {"qwen": {"rust": 0, "unsupported": 0, "unreadable": 0, "python": 0, "deferred": 3,
                                               "fallback": 0}}
    assert len([r for r in caplog.records if "has been starting" in r.getMessage()]) == 1, "said once"

    release.set()
    starter.join(10.0)
    assert not starter.is_alive()
    status = seam.status()
    assert status["state"] == "waiting-to-restart" and status["failures"] == 1


class _LateClient:
    """What a start returns after it was given up on: only ended, never used."""

    dead = False
    generation = 0

    def __init__(self) -> None:
        self.killed = threading.Event()

    def kill(self) -> None:
        self.killed.set()

    def close(self) -> None:
        pass


def _held_start(monkeypatch: pytest.MonkeyPatch, outcome: str = "comes up") -> tuple[threading.Event, threading.Event, _LateClient]:
    """Make `_Client(...)` block until released, then return a stand-in client
    (``outcome`` "comes up") or raise (``"fails"``)."""
    entered, release, late = threading.Event(), threading.Event(), _LateClient()

    def start(_exe: Path) -> Any:
        entered.set()
        release.wait(10.0)
        if outcome == "fails":
            raise OSError("the start failed in the end")
        return late

    monkeypatch.setattr(cli_runtime, "_Client", start)
    return entered, release, late


def _present_binary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    present = tmp_path / "navide-cli-runtime"
    present.write_text("", encoding="utf-8")
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(present))
    monkeypatch.setattr(cli_runtime, "BACKOFF_BASE_S", 1000.0)


def test_nothing_is_starting_while_the_binary_is_being_looked_for(monkeypatch: pytest.MonkeyPatch, seam) -> None:
    seam.apply(True)
    seen: list[tuple[str, dict]] = []
    looking = []

    def no_binary() -> None:
        # `status()` looks for the binary too: only the first look is the start's.
        if not looking:
            looking.append(True)
            state = seam.status()["state"]
            # A second caller arrives while the first is looking.
            assert cli_runtime._call("qwen", "usage") is None
            seen.append((state, seam.status()["calls"]))
        return None

    monkeypatch.setattr(cli_runtime, "binary", no_binary)
    assert cli_runtime._client_for_call() is None
    assert seen == [("idle", {})], "no start was in flight, and the second caller was not counted as stepping aside"
    assert seam.status()["state"] == "idle" and seam.status()["failures"] == 0


@pytest.mark.parametrize("late", ["comes up", "fails"])
def test_a_start_past_its_deadline_is_abandoned_and_what_it_returns_later_is_not_used(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, late: str) -> None:
    _present_binary(tmp_path, monkeypatch)
    monkeypatch.setattr(cli_runtime, "START_DEADLINE_S", 0.05)
    entered, release, client = _held_start(monkeypatch, late)
    seam.apply(True)
    results: list[Any] = []
    starter = threading.Thread(target=lambda: results.append(cli_runtime._client_for_call()), daemon=True)
    starter.start()
    assert entered.wait(10.0)
    assert seam.status()["state"] == "starting"
    time.sleep(0.1)

    assert cli_runtime._client_for_call() is None, "this caller found the start past its deadline"
    status = seam.status()
    assert status["state"] == "waiting-to-restart" and status["failures"] == 1, "abandoned: one failed start"

    release.set()
    starter.join(10.0)
    assert not starter.is_alive()
    assert results == [None] and cli_runtime._client is None, "the late result was not installed"
    if late == "comes up":
        assert client.killed.wait(5.0), "the late process was ended"
    assert seam.status()["failures"] == 1, "the late start did not count a second failure"


def test_a_start_that_began_before_the_switch_went_off_and_on_installs_nothing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam) -> None:
    _present_binary(tmp_path, monkeypatch)
    entered, release, client = _held_start(monkeypatch)
    seam.apply(True)
    results: list[Any] = []
    starter = threading.Thread(target=lambda: results.append(cli_runtime._client_for_call()), daemon=True)
    starter.start()
    assert entered.wait(10.0)

    seam.apply(False)
    seam.apply(True)
    assert seam.status()["state"] == "idle", "applying the switch ends the start in flight"
    release.set()
    starter.join(10.0)
    assert not starter.is_alive()
    assert results == [None] and cli_runtime._client is None, "the start from before the flip installed nothing"
    assert client.killed.wait(5.0), "its process was ended"


def test_wrapping_a_reader_twice_routes_it_once(seam) -> None:
    reader = cli_runtime.wrap(cli_vendor("qwen").make_log_reader())
    routed = {name: getattr(reader, name) for name, _ in cli_runtime.ROUTES}
    assert cli_runtime.wrap(reader) is reader
    assert {name: getattr(reader, name) for name in routed} == routed, "the second wrap replaced nothing"


def test_a_span_read_goes_to_the_python_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam,
                                               routes: int) -> None:
    """main's Claude reader takes ``span=`` (rich.history, app.scan_session_history);
    the runtime's activity call has no such field, so that call is Python's,
    with the switch on as with it off, and is counted ``python``."""
    first = ('{"type": "user", "message": {"role": "user", "content": "first"}, "cwd": "/w", '
             '"timestamp": "2026-01-01T00:00:00.000Z", "uuid": "u1"}\n')
    second = first.replace("first", "second").replace('"u1"', '"u2"')
    transcript = tmp_path / "s.jsonl"
    transcript.write_text(first + second, encoding="utf-8")
    span = (len(first.encode()), transcript.stat().st_size)  # the second prompt only
    expected = cli_vendor("claude").make_log_reader().parse_activity(transcript, set(), span=span)
    assert [e.text for e in expected] == ["second"], "the span read finds only the second prompt"
    exe = _stand_in(tmp_path, STALLS)
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    seam.apply(True)
    reader = cli_runtime.wrap(cli_vendor("claude").make_log_reader())
    got = reader.parse_activity(transcript, set(), span=span)
    assert [(e.event_type, e.detail, e.text) for e in got] == [(e.event_type, e.detail, e.text) for e in expected]
    assert seam.status()["calls"]["claude"] == {**dict.fromkeys(cli_runtime.OUTCOMES, 0), "python": routes}
    assert _seen(exe) == [], "nothing was asked of the process"


def test_a_cli_the_process_does_not_observe_is_read_by_python_and_counted(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, routes: int) -> None:
    """A CLI the process leaves out of ``observes`` (one not ported yet) is its
    reader's, counted ``python`` in ``status()``, and no request is sent for it."""
    transcript = tmp_path / "s.jsonl"
    transcript.write_text('{"type": "user", "message": {"role": "user", "content": "hello"}, "cwd": "/w", '
                          '"timestamp": "2026-01-01T00:00:00.000Z", "uuid": "u1"}\n', encoding="utf-8")
    expected = cli_vendor("claude").make_log_reader().parse_activity(transcript, set())
    assert [e.text for e in expected] == ["hello"]
    expected_checkpoint = cli_vendor("claude").make_log_reader().parse_incremental(transcript, {}).checkpoint
    exe = _stand_in(tmp_path, STALLS)  # observes qwen only, and never answers a reader call
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    monkeypatch.setattr(cli_runtime, "CALL_TIMEOUT_S", 30.0)  # a request that was sent would show
    seam.apply(True)
    reader = cli_runtime.wrap(cli_vendor("claude").make_log_reader())
    started = time.monotonic()
    got = reader.parse_activity(transcript, set())
    assert reader.parse_incremental(transcript, {}).checkpoint == expected_checkpoint
    assert time.monotonic() - started < 5.0, "nothing waited for an answer"
    assert [(e.event_type, e.detail, e.text) for e in got] == [(e.event_type, e.detail, e.text) for e in expected]
    status = seam.status()
    assert status["calls"] == {"claude": {**dict.fromkeys(cli_runtime.OUTCOMES, 0), "python": 2 * routes}}
    assert status["failures"] == 0 and status["state"] == "running"
    assert _seen(exe) == ["observes"], "it was asked what it observes, and nothing else"


def test_a_call_that_arrives_as_the_process_dies_does_not_wait_out_its_timeout(tmp_path: Path) -> None:
    client = cli_runtime._Client(_stand_in(tmp_path, STALLS))

    class DiesBeforeTheNextId:
        """Between a call's start and its registration, the process goes."""

        def __next__(self) -> int:
            client.kill()
            _wait_for(lambda: client.dead)
            return 1

    client._ids = DiesBeforeTheNextId()
    started = time.monotonic()
    with pytest.raises(OSError, match="exited"):
        client.call("usage", 30.0)
    assert time.monotonic() - started < 5.0
    client.close()


#: Answers every reader call with an error of kind __KIND__ and a long message.
ANSWERS_LONG_ERROR = """
for line in sys.stdin:
    request = json.loads(line)
    if request["op"] == "observes":
        print(json.dumps({"id": request["id"], "ok": True, "result": __OBSERVES__}), flush=True)
    else:
        print(json.dumps({"id": request["id"], "ok": False, "kind": "__KIND__", "error": "e" * 5000}), flush=True)
"""


@pytest.mark.parametrize("kind", ["panic", "request"])
def test_an_error_answered_on_every_poll_is_logged_once_and_counted_every_time(
        kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, caplog: pytest.LogCaptureFixture,
        routes: int) -> None:
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(_stand_in(tmp_path, ANSWERS_LONG_ERROR.replace("__KIND__", kind))))
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    with caplog.at_level(logging.WARNING, logger=cli_runtime.log.name):
        for _ in range(5):
            assert reader.parse_incremental(chat, {}).events == []
    said = [r.getMessage() for r in caplog.records if "could not answer" in r.getMessage()]
    assert len(said) == 1
    assert "e" * (cli_runtime.STDERR_LINE_CHARS + 1) not in said[0], "the error is cut"
    assert seam.status()["calls"]["qwen"]["fallback"] == 5 * routes  # every poll, once per route
    assert seam.status()["state"] == "running", "an error answer is not a dead process"


#: Answers every reader call as a panic whose message quotes a transcript, the
#: way a runtime from before the place-only answer did.
ANSWERS_PANIC_WITH_TEXT = """
for line in sys.stdin:
    request = json.loads(line)
    if request["op"] == "observes":
        print(json.dumps({"id": request["id"], "ok": True, "result": __OBSERVES__}), flush=True)
    else:
        print(json.dumps({"id": request["id"], "ok": False, "kind": "panic", "at": "src/observe/file.rs:42",
                          "error": "panic: byte index 3 is inside 'transcript-text-7f3a'"}), flush=True)
"""


def test_a_panic_is_logged_with_its_kind_and_place_and_none_of_its_text(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, caplog: pytest.LogCaptureFixture) -> None:
    """The author's point 4: a panic's message can quote a transcript. The log
    says the kind and the place, and nothing else from the answer."""
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(_stand_in(tmp_path, ANSWERS_PANIC_WITH_TEXT)))
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    with caplog.at_level(logging.DEBUG):
        assert reader.parse_incremental(chat, {}).events == []
    said = [r.getMessage() for r in caplog.records if "could not answer" in r.getMessage()]
    assert len(said) == 1
    assert "panic" in said[0] and "src/observe/file.rs:42" in said[0]
    assert not [r for r in caplog.records if "transcript-text-7f3a" in r.getMessage()], "no record carries the text"


#: Answers the handshake, then answers every reader call with a valid answer
#: padded past __LENGTH__ bytes.
ANSWERS_TOO_LONG = """
for line in sys.stdin:
    request = json.loads(line)
    if request["op"] == "observes":
        print(json.dumps({"id": request["id"], "ok": True, "result": __OBSERVES__}), flush=True)
    else:
        result = {"events": [], "checkpoint": {}, "pad": "x" * __LENGTH__}
        print(json.dumps({"id": request["id"], "ok": True, "result": result}), flush=True)
"""


def test_an_answer_line_past_the_cap_stops_the_process_and_python_answers(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, caplog: pytest.LogCaptureFixture, routes: int) -> None:
    """The author's point 5: an answer is read with a bounded read. A line past
    ``ANSWER_MAX_BYTES`` is never held whole: the process is stopped, the call
    falls back to the Python reader, and the counter says ``fallback``."""
    monkeypatch.setattr(cli_runtime, "ANSWER_MAX_BYTES", 4096)
    exe = _stand_in(tmp_path, ANSWERS_TOO_LONG.replace("__LENGTH__", "8192"))
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    monkeypatch.setattr(cli_runtime, "BACKOFF_BASE_S", 1000.0)
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    with caplog.at_level(logging.WARNING, logger=cli_runtime.log.name):
        assert reader.parse_incremental(chat, {}).events == []
    counts = seam.status()["calls"]["qwen"]
    assert counts["rust"] == 0 and counts["fallback"] == routes
    assert seam.status()["state"] == "waiting-to-restart", "the process was stopped"
    said = [r.getMessage() for r in caplog.records if "unavailable" in r.getMessage()]
    assert len(said) == 1 and "longer than 4096 bytes" in said[0]


def test_the_answer_cap_is_64_mib_on_both_sides() -> None:
    """The runtime declines an answer past its cap, and this seam stops a
    process past its own: one number, so the stop stays a backstop."""
    wire = (cli_runtime_build.CRATE / "src" / "wire.rs").read_text(encoding="utf-8")
    [factors] = re.findall(r"^pub const ANSWER_MAX_BYTES: usize = ([0-9 *]+);$", wire, re.MULTILINE)
    assert math.prod(int(factor) for factor in factors.split("*")) == cli_runtime.ANSWER_MAX_BYTES
    assert cli_runtime.ANSWER_MAX_BYTES == 64 * 1024 * 1024


def test_an_answer_past_the_runtimes_cap_is_declined_and_the_process_keeps_serving(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, routes: int) -> None:
    """The review's F1: a legitimate answer longer than the cap (a long
    session's many small entries) is declined by the runtime, not cut and not
    written: that call is the Python reader's and counted ``unsupported``, the
    process is not stopped or charged, and the next call is the runtime's.
    Both caps are lowered to one small number, as they are one number."""
    cli_runtime_build.binary()
    cap = 16 * 1024
    monkeypatch.setenv("NAVIDE_CLI_RUNTIME_ANSWER_MAX_BYTES", str(cap))
    monkeypatch.setattr(cli_runtime, "ANSWER_MAX_BYTES", cap)
    plain = cli_vendor("qwen").make_log_reader()
    reader, chat = _qwen(tmp_path)
    chat.write_text("".join(json.dumps(parity.qwen_t._prompt(f"u{n}", None, n, f"prompt {n}")) + "\n"
                            for n in range(200)), encoding="utf-8")
    short = tmp_path / "short.jsonl"
    short.write_text(json.dumps(parity.qwen_t._prompt("u1", None, 0, "hello")) + "\n", encoding="utf-8")

    def as_json(events: list) -> str:
        return json.dumps([dataclasses.asdict(event) for event in events], ensure_ascii=False)

    python_seen: set[str] = set()
    expected = as_json(plain.parse_activity(chat, python_seen))
    assert len(expected.encode("utf-8")) > cap, "the answer would be past the cap"
    expected_short = as_json(plain.parse_activity(short, set()))
    seam.apply(True)
    seen: set[str] = set()
    assert as_json(reader.parse_activity(chat, seen)) == expected
    assert seen == python_seen
    client = cli_runtime._client
    assert seam.status()["calls"]["qwen"] == {**dict.fromkeys(cli_runtime.OUTCOMES, 0), "unsupported": routes}

    assert as_json(reader.parse_activity(short, set())) == expected_short
    status = seam.status()
    assert status["calls"]["qwen"] == {**dict.fromkeys(cli_runtime.OUTCOMES, 0), "unsupported": routes, "rust": 1}
    assert status["state"] == "running" and status["failures"] == 0
    assert cli_runtime._client is client and not client.dead, "the same process served both calls"


def test_a_call_after_shutdown_does_not_start_the_process_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                seam) -> None:
    exe = _stand_in(tmp_path, STALLS)
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    monkeypatch.setattr(cli_runtime, "CALL_TIMEOUT_S", 0.3)
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    assert cli_runtime._client_for_call() is not None
    seam.shutdown()

    assert reader.parse_incremental(chat, {}).events == []
    assert cli_runtime._client is None and _seen(exe) == [], "no process was asked anything"
    # Applying the switch is what lets it start again.
    seam.apply(True)
    assert cli_runtime._client_for_call() is not None


def test_switched_on_without_a_binary_says_so_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam,
                                                   caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(tmp_path / "missing"))
    reader, chat = _qwen(tmp_path)
    with caplog.at_level(logging.WARNING, logger=cli_runtime.log.name):
        seam.apply(True)
        seam.apply(True)
        for _ in range(3):
            assert reader.parse_incremental(chat, {}).events == []
    assert len([r for r in caplog.records if "was not found" in r.getMessage()]) == 1
    status = seam.status()
    assert status["enabled"] is True and status["binary"] is False and status["calls"] == {}


def test_the_binary_is_looked_up_like_the_other_sidecars(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    name = osplat.paths.bundled_executable("navide-cli-runtime")
    packaged = tmp_path / "resources" / "bin"
    packaged.mkdir(parents=True)
    (packaged / name).write_text("", encoding="utf-8")
    monkeypatch.delenv(cli_runtime.BINARY_ENV, raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(cli_runtime.frozen_env, "packaged_bin_dir", lambda: str(packaged))
    assert cli_runtime.binary() == packaged / name

    override = tmp_path / "my-build"
    override.write_text("", encoding="utf-8")
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(override))
    assert cli_runtime.binary() == override
    # A named binary that is not there is not quietly replaced by another.
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(tmp_path / "gone"))
    assert cli_runtime.binary() is None


def test_the_repository_build_is_looked_for_only_outside_the_packaged_backend(tmp_path: Path,
                                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    built = cli_runtime_build.binary()  # the repository's release build exists now
    name = osplat.paths.bundled_executable("navide-cli-runtime")
    packaged = tmp_path / "resources" / "bin"
    packaged.mkdir(parents=True)
    monkeypatch.delenv(cli_runtime.BINARY_ENV, raising=False)
    monkeypatch.setattr(cli_runtime.frozen_env, "packaged_bin_dir", lambda: str(packaged))

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert cli_runtime.binary() is None, "packaged: no sidecar there means none, whatever a source tree holds"

    monkeypatch.delattr(sys, "frozen", raising=False)
    (packaged / name).write_text("", encoding="utf-8")
    assert cli_runtime.binary() == built, "from source: the repository's build, not a packaged folder"


def test_a_binary_that_cannot_even_be_looked_for_is_no_binary(monkeypatch: pytest.MonkeyPatch, seam) -> None:
    def refuses(_self: Path) -> bool:
        raise PermissionError("a volume that refuses the lookup")

    monkeypatch.delenv(cli_runtime.BINARY_ENV, raising=False)
    monkeypatch.setattr(Path, "is_file", refuses)
    assert cli_runtime.binary() is None
    seam.apply(True)  # never raises
    assert seam.status()["binary"] is False


def test_the_seams_runtime_version_is_the_crates() -> None:
    manifest = (Path(__file__).resolve().parents[2] / "native" / "navide-cli-runtime" / "Cargo.toml").read_text(encoding="utf-8")
    versions = [line.split("=", 1)[1].strip().strip('"') for line in manifest.splitlines() if line.startswith("version =")]
    assert versions == [cli_runtime.RUNTIME_VERSION], "bump RUNTIME_VERSION with the crate's version"


def test_a_request_python_cannot_send_as_utf8_is_python_reads_it_and_the_process_is_left_alone(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam) -> None:
    exe = _stand_in(tmp_path, STALLS)
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    monkeypatch.setattr(cli_runtime, "CALL_TIMEOUT_S", 30.0)  # a call that waited would show
    seam.apply(True)
    started = time.monotonic()
    undecodable = os.fsdecode(b"/chats/a\xffb.jsonl")  # surrogateescape: '\udcff'
    assert "\udcff" in undecodable
    assert cli_runtime._call("qwen", "usage", path=undecodable, checkpoint={}) is None
    assert cli_runtime._call("qwen", "usage", path="/chats/a.jsonl", checkpoint={"ratio": float("nan")}) is None
    assert time.monotonic() - started < 5.0, "nothing waited for an answer"
    status = seam.status()
    assert status["calls"]["qwen"]["python"] == 2 and status["calls"]["qwen"]["fallback"] == 0
    assert status["failures"] == 0 and status["state"] == "running", "the process was not killed or counted"
    assert _seen(exe) == ["observes"], "no request was sent"


#: Answers every reader call with the same error answer (`__ANSWER__`).
ANSWERS_ERROR = """
for line in sys.stdin:
    request = json.loads(line)
    if request["op"] == "observes":
        print(json.dumps({"id": request["id"], "ok": True, "result": __OBSERVES__}), flush=True)
    else:
        print(json.dumps({"id": request["id"], "ok": False, "kind": "request", "error": "bad request: a field"}), flush=True)
"""


def test_a_request_the_process_refuses_is_answered_at_once_and_does_not_count_against_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam) -> None:
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(_stand_in(tmp_path, ANSWERS_ERROR)))
    monkeypatch.setattr(cli_runtime, "CALL_TIMEOUT_S", 30.0)
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    started = time.monotonic()
    for _ in range(3):
        assert reader.parse_incremental(chat, {}).events == []
    assert time.monotonic() - started < 5.0
    assert seam.status()["failures"] == 0 and seam.status()["state"] == "running"


def test_the_binary_answers_a_request_it_cannot_parse_under_its_id() -> None:
    """The real binary, given what the backend no longer sends (a lone surrogate
    escape) and a field of the wrong type, answers each under its id at once."""
    done = subprocess.run([str(cli_runtime_build.binary()), "serve"], timeout=30, check=True, capture_output=True,
                          input=b'{"id":7,"op":"usage","path":"/a/\\udcff"}\n{"id":8,"op":"usage","bag":"x"}\n')
    answers = {answer["id"]: answer for answer in map(json.loads, done.stdout.splitlines())}
    assert (answers[7]["ok"], answers[7]["kind"]) == (False, "python")
    assert (answers[8]["ok"], answers[8]["kind"]) == (False, "request")


@pytest.mark.parametrize("runtime", [{"version": "9.9.9"}, None], ids=["other version", "says nothing"])
def test_a_build_that_is_not_this_backends_counts_as_no_binary(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, caplog: pytest.LogCaptureFixture, runtime: dict | None) -> None:
    observes = _observes(**(runtime or {}))
    if runtime is None:
        del observes[cli_runtime.RUNTIME_KEY]
    exe = _stand_in(tmp_path, STALLS, observes)
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(exe))
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    with caplog.at_level(logging.WARNING, logger=cli_runtime.log.name):
        for _ in range(4):
            assert reader.parse_incremental(chat, {}).events == []
    assert _seen(exe) == ["observes"], "it was asked what it is, then nothing, and not started again"
    status = seam.status()
    assert status["binary"] is False and status["runtime"]["unusable"]
    assert status["calls"].get("qwen", {}).get("fallback", 0) == 0, "not a fault"
    assert status["failures"] == 0
    assert len([r for r in caplog.records if "is not used" in r.getMessage()]) == 1, "said once"
    # Applying the switch asks again.
    seam.apply(True)
    assert seam.status()["runtime"]["unusable"] is None


#: Writes to stderr, then exits without answering.
DIES_LOUDLY = """
sys.stdin.readline()
sys.stderr.write("navide-cli-runtime: panic at src/observe/file.rs:99\\n" + "x" * 5000 + "\\n")
sys.stderr.flush()
sys.exit(3)
"""


class _LongestRead:
    """A pipe that remembers the longest piece read from it at once."""

    def __init__(self, pipe: Any) -> None:
        self._pipe, self.longest = pipe, 0

    def readline(self, size: int = -1) -> bytes:
        piece = self._pipe.readline(size)
        self.longest = max(self.longest, len(piece))
        return piece

    def __iter__(self) -> Any:
        return iter(self.readline, b"")

    def close(self) -> None:
        self._pipe.close()


def test_what_the_process_wrote_to_stderr_is_logged_once_bounded_when_it_dies(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(_stand_in(tmp_path, DIES_LOUDLY)))
    monkeypatch.setattr(cli_runtime, "BACKOFF_BASE_S", 1000.0)
    pipes: list[_LongestRead] = []
    real_popen = subprocess.Popen

    def popen(*args: Any, **kwargs: Any) -> Any:
        child = real_popen(*args, **kwargs)
        pipes.append(_LongestRead(child.stderr))
        child.stderr = pipes[-1]
        return child

    monkeypatch.setattr(cli_runtime.subprocess, "Popen", popen)
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    with caplog.at_level(logging.WARNING, logger=cli_runtime.log.name):
        for _ in range(3):
            assert reader.parse_incremental(chat, {}).events == []
    said = [r.getMessage() for r in caplog.records if "stderr:" in r.getMessage()]
    assert len(said) == 1, "once, with the failure that counted the process"
    assert "panic at src/observe/file.rs:99" in said[0]
    assert len(said[0]) < 600, "bounded"
    # The 5,000-byte line was read in pieces: no read held it whole.
    assert pipes and 0 < max(pipe.longest for pipe in pipes) <= cli_runtime.STDERR_LINE_CHARS * 4


def test_an_answer_that_cannot_be_read_falls_back_to_python_not_into_the_watcher(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, caplog: pytest.LogCaptureFixture) -> None:
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    # What the runtime answers: events with a field missing, a bag of the wrong type.
    answers = {"usage": {"events": [{"vendor": "qwen"}], "checkpoint": {}}, "activity": {"events": [], "bag": 5},
               "turns": {"turns": [{"turn_index": 1}]}}
    monkeypatch.setattr(cli_runtime, "_call", lambda vendor, op, **fields: (answers[op], {"cwd": "written"}))
    bag = {"kept"}
    with caplog.at_level(logging.WARNING, logger=cli_runtime.log.name):
        assert reader.parse_incremental(chat, {}).events == []
        assert reader.parse_activity(chat, bag) == [] and bag == {"kept"}, "the caller's bag was not touched"
        assert reader.turns_for_session(chat, "") == []
    assert len([r for r in caplog.records if "shape this backend cannot read" in r.getMessage()]) == 1, "said once per CLI"
    assert seam.status()["calls"]["qwen"]["fallback"] >= 3


def test_an_answer_that_cannot_be_read_is_logged_by_the_errors_type_alone(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, caplog: pytest.LogCaptureFixture) -> None:
    """The review's F7: what converting a bad answer raises can quote the
    answer (here a call's unknown field, named in the ``TypeError``), and an
    answer can quote a transcript. The log says the error's type only."""
    marker = "transcript-text-5b1e"
    turn = {"turn_index": 1, "session_id": "s", "started_at": "", "ended_at": "", "prompt_excerpt": "", "input": 0,
            "cache_read": 0, "cache_creation": 0, "output": 0, "calls": [{marker: 1}], "model_calls": 0,
            "cli_version": ""}
    reader, chat = _qwen(tmp_path)
    seam.apply(True)
    monkeypatch.setattr(cli_runtime, "_call", lambda vendor, op, **fields: ({"turns": [turn]}, {"cwd": "written"}))
    with caplog.at_level(logging.DEBUG):
        assert reader.turns_for_session(chat, "") == []
    said = [r.getMessage() for r in caplog.records if "shape this backend cannot read" in r.getMessage()]
    assert len(said) == 1 and "(TypeError)" in said[0], said
    assert not [r for r in caplog.records if marker in r.getMessage()], "no record carries the answer's text"


def test_status_counts_who_answered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam) -> None:
    cli_runtime_build.binary()
    scenario = parity._scenarios()["qwen_0_25"]
    seam.apply(True)
    parity._run(scenario, tmp_path, lambda: cli_runtime.wrap(cli_vendor("qwen").make_log_reader()), monkeypatch)
    status = seam.status()
    assert status["state"] == "running" and status["failures"] == 0
    assert status["calls"] == {"qwen": {"rust": 2 * len(scenario["steps"]) + 1, "unsupported": 0, "unreadable": 0,
                                        "python": 0, "deferred": 0, "fallback": 0}}
    # The process said which build it is, and it is the one this backend is written for.
    assert status["runtime"]["unusable"] is None and status["runtime"]["version"] == cli_runtime.RUNTIME_VERSION
    seam.shutdown()
    assert seam.status()["state"] == "idle"


def test_an_image_step_is_readable_and_only_a_new_image_prunes_the_cache(tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch, seam) -> None:
    """What main's ``image_entry`` and ``store_inline`` do beside the step: the
    path the runtime wrote is one ``rich.image`` may read back, and the cache
    is kept within its size after a new image, not after one already cached."""
    cli_runtime_build.binary()
    monkeypatch.setattr(rich_images, "_known", collections.OrderedDict())
    pruned: list[int] = []
    real_prune = rich_images.prune
    monkeypatch.setattr(rich_images, "prune", lambda *args: pruned.append(1) or real_prune(*args))
    pixel = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 8).decode("ascii")

    def prompt(uuid: str, second: int) -> str:
        record = parity.qwen_t._rec("user", uuid, None, second, message={"role": "user", "parts": [
            {"text": "look"}, {"inlineData": {"mimeType": "image/png", "data": pixel}}]})
        return json.dumps(record) + "\n"

    reader, chat = _qwen(tmp_path)
    seen: set[str] = set()
    seam.apply(True)
    chat.write_text(prompt("u1", 1), encoding="utf-8")
    [event] = reader.parse_activity(chat, seen)
    path = event.entries[1]["path"]
    assert Path(path).parent == rich_images._cache_dir()
    assert rich_images.read(path)["ok"], "the runtime's path is one rich.image reads"
    assert pruned == [1], "a new image: the cache is pruned once"

    with chat.open("a", encoding="utf-8") as fh:
        fh.write(prompt("u2", 2))
    events = reader.parse_activity(chat, seen)
    assert [e.entries[1]["path"] for e in events if e.detail == "user"] == [path]
    assert pruned == [1], "an image already cached is not a new one"
    assert seam.status()["calls"]["qwen"] == {"rust": 2, "unsupported": 0, "unreadable": 0, "python": 0,
                                              "deferred": 0, "fallback": 0}


#: A PNG header and eight bytes, base64: a 16-byte image.
PIXEL = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 8).decode("ascii")


def _image_prompt(uuid: str, second: int, *images: str) -> dict:
    """A qwen prompt carrying `images` as inline PNGs."""
    return parity.qwen_t._rec("user", uuid, None, second, message={"role": "user", "parts": [
        {"text": "look"}, *({"inlineData": {"mimeType": "image/png", "data": data}} for data in images)]})


def _cache_after_one_call(monkeypatch: pytest.MonkeyPatch, seam, data: Path, records: list[dict], routed: bool,
                          held: tuple[int, ...] = (10,), turns: bool = False) -> tuple[list[str], str]:
    """The image cache's files after one qwen activity call over `records`,
    and the call's events as JSON. The cache holds, before the call, one older
    file per size in `held`, oldest first. ``routed=False`` is main's reader
    alone; ``turns``: a `turns_for_session` call instead, and its turns."""
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(data))
    cache = rich_images._cache_dir()
    cache.mkdir(parents=True, mode=0o700)
    for n, size in enumerate(held):
        older = cache / f"older-{n}.png"
        older.write_bytes(b"x" * size)
        os.utime(older, (1_000 + n, 1_000 + n))
    chat = data / "chat.jsonl"
    chat.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    seam.apply(routed)
    reader = cli_runtime.wrap(cli_vendor("qwen").make_log_reader()) if routed else cli_vendor("qwen").make_log_reader()
    events = reader.turns_for_session(chat, "") if turns else reader.parse_activity(chat, set())
    shown = json.dumps([dataclasses.asdict(event) for event in events], ensure_ascii=False).replace(str(data), "")
    return sorted(os.listdir(cache)), shown


#: Another 16-byte image.
PIXEL_2 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"1" * 8).decode("ascii")


@pytest.mark.parametrize(("images", "held", "cap"), [
    pytest.param([[PIXEL]], (10,), 20, id="one new image pushes the cache over"),
    # main prunes after each write, the seam once for the call.
    pytest.param([[PIXEL], [PIXEL_2]], (10, 10), 40, id="two new images in one call"),
    pytest.param([[PIXEL]], (30, 10), 20, id="the cache is over its size before the call"),
])
def test_a_call_handed_over_after_a_new_image_prunes_the_cache_as_main_does(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, routes: int,
        images: list[list[str]], held: tuple[int, ...], cap: int) -> None:
    """The review's L1: the runtime writes a new image, then meets a record it
    hands over. main's reader, in that call, writes the image and prunes the
    cache; the reader the call is handed to finds the image cached and does
    not. The hand-over says it wrote one, and the seam prunes in that call:
    the cache ends as the switch-off reader leaves it."""
    cli_runtime_build.binary()
    monkeypatch.setattr(rich_images, "CACHE_MAX_BYTES", cap)
    records = [
        *(_image_prompt(f"u{n}", n, *prompt) for n, prompt in enumerate(images, 1)),
        # One the runtime hands over: main shows a dict id as its repr.
        parity.qwen_t._rec("assistant", "a1", "u1", 9, message={"role": "model", "parts": [
            {"functionCall": {"id": {"a": 1}, "name": "t", "args": {}}}]}),
    ]
    expected = _cache_after_one_call(monkeypatch, seam, tmp_path / "off", records, routed=False, held=held)
    assert "older-0.png" not in expected[0], "main prunes the oldest file in that call"
    assert _cache_after_one_call(monkeypatch, seam, tmp_path / "on", records, routed=True, held=held) == expected
    assert seam.status()["calls"]["qwen"] == {**dict.fromkeys(cli_runtime.OUTCOMES, 0), "python": routes}


def test_a_turns_call_over_a_prompt_image_leaves_the_cache_as_main_does(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, routes: int) -> None:
    """The P5 review's F1: main's `turns_for_session` reads the activity, so
    a prompt's new image is written to the cache and the oldest file pruned.
    The runtime's turns walk writes nothing: it declines, and Python answers
    the call and leaves the cache as main does."""
    cli_runtime_build.binary()
    monkeypatch.setattr(rich_images, "CACHE_MAX_BYTES", 20)

    def after(data: Path, routed: bool) -> tuple[list[str], str]:
        return _cache_after_one_call(monkeypatch, seam, data, [_image_prompt("u1", 1, PIXEL)], routed, turns=True)

    expected = after(tmp_path / "off", routed=False)
    assert "older-0.png" not in expected[0] and len(expected[0]) == 1, "main writes the image and prunes the oldest file"
    assert after(tmp_path / "on", routed=True) == expected
    assert seam.status()["calls"]["qwen"]["python"] == routes, "the turns call is handed over"


#: Answers the handshake; answers an activity call as the runtime does when
#: the call wrote a new image into the cache and then panicked: the image is
#: there, and the panic's answer says ``__WROTE__``. An image already cached is
#: touched, not written, and not said.
PANICS_AFTER_A_NEW_IMAGE = """
import base64, hashlib, os
for line in sys.stdin:
    request = json.loads(line)
    if request["op"] == "observes":
        print(json.dumps({"id": request["id"], "ok": True, "result": __OBSERVES__}), flush=True)
        continue
    raw = base64.b64decode(__PIXEL__)
    image = os.path.join(request["images"], hashlib.sha256(raw).hexdigest() + ".png")
    said = {}
    if os.path.exists(image):
        os.utime(image)
    else:
        os.makedirs(request["images"], mode=0o700, exist_ok=True)
        with open(os.open(image, os.O_WRONLY | os.O_CREAT, 0o600), "wb") as fh:
            fh.write(raw)
        said = __WROTE__
    print(json.dumps({"id": request["id"], "ok": False, "kind": "panic", "at": "src/observe/activity.rs:1",
                      "error": "panic at src/observe/activity.rs:1", **said}), flush=True)
"""


def test_a_call_that_panics_after_a_new_image_prunes_the_cache_as_main_does(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, routes: int) -> None:
    """The P3 review's finding 1: the runtime writes a new image and then
    panics. Its answer says it wrote one (the crate's
    ``a_panicking_call_still_says_it_wrote_an_image``), and the seam prunes
    before the Python reader, which finds the image cached, reads the call:
    the cache ends as the switch-off reader leaves it."""
    stand_in = PANICS_AFTER_A_NEW_IMAGE.replace("__PIXEL__", repr(PIXEL)).replace("__WROTE__", repr({"wrote": True}))
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(_stand_in(tmp_path, stand_in)))
    monkeypatch.setattr(rich_images, "CACHE_MAX_BYTES", 20)
    records = [_image_prompt("u1", 1, PIXEL)]
    expected = _cache_after_one_call(monkeypatch, seam, tmp_path / "off", records, routed=False)
    assert "older-0.png" not in expected[0], "main prunes the older image in that call"
    assert _cache_after_one_call(monkeypatch, seam, tmp_path / "on", records, routed=True) == expected
    assert seam.status()["calls"]["qwen"] == {**dict.fromkeys(cli_runtime.OUTCOMES, 0), "fallback": routes}


def test_an_image_cache_that_cannot_be_named_leaves_the_call_to_python(tmp_path: Path,
                                                                       monkeypatch: pytest.MonkeyPatch, seam,
                                                                       routes: int) -> None:
    """The activity call names the image cache before it asks the runtime.
    If that raises (no data dir to name), the reader reads the call and it is
    counted ``python``; the call does not fail."""
    cli_runtime_build.binary()

    def no_home() -> Path:
        raise RuntimeError("Could not determine home directory")

    reader, chat = _qwen(tmp_path)
    chat.write_text(json.dumps(parity.qwen_t._prompt("u1", None, 0, "hello")) + "\n", encoding="utf-8")
    expected = [event.text for event in cli_vendor("qwen").make_log_reader().parse_activity(chat, set())]
    assert expected == ["hello"]
    monkeypatch.setattr(rich_images, "_cache_dir", no_home)
    seam.apply(True)
    seen: set[str] = set()
    assert [event.text for event in reader.parse_activity(chat, seen)] == expected
    assert seam.status()["calls"]["qwen"] == {**dict.fromkeys(cli_runtime.OUTCOMES, 0), "python": routes}


#: A qwen tool call the runtime would answer otherwise than main, and what main
#: shows for it.
_PYTHON_ONLY_CALLS = {
    # serde_json would hold the integer as a float, 1.2345678901234568e+29.
    "a long integer": ({"id": "c1", "name": "t", "args": {"n": 123456789012345678901234567890}},
                       '"n": 123456789012345678901234567890'),
    # main writes str(call_id), which for a dict or a list is Python's repr.
    "a dict as the id": ({"id": {"a": 1}, "name": "t", "args": {}}, "{'a': 1}"),
    "a list as the name": ({"id": "c1", "name": ["x"], "args": {}}, "['x']"),
}


@pytest.mark.parametrize("kind", sorted(_PYTHON_ONLY_CALLS))
def test_a_qwen_record_the_runtime_would_answer_otherwise_is_read_by_python_and_counted(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seam, routes: int, kind: str) -> None:
    """The call that meets the record is Python's and counted ``python``, as a
    record only Python parses is; the next call is the runtime's again, and
    both show what main's reader shows."""
    cli_runtime_build.binary()
    call, shown = _PYTHON_ONLY_CALLS[kind]
    # Not the first line: the header slot is read from the file's start on
    # every call, so a first line like this keeps the file on Python.
    records = [
        parity.qwen_t._prompt("u1", None, 0, "go"),
        parity.qwen_t._rec("assistant", "a1", "u1", 1, message={"role": "model", "parts": [
            {"text": "calling"}, {"functionCall": call}]}),
        parity.qwen_t._rec("assistant", "a2", "a1", 2, message={"role": "model", "parts": [{"text": "done"}]}),
    ]
    reader, chat = _qwen(tmp_path)
    plain = cli_vendor("qwen").make_log_reader()
    python_seen: set[str] = set()
    seen: set[str] = set()

    def as_json(events: list) -> str:
        return json.dumps([dataclasses.asdict(event) for event in events], ensure_ascii=False)

    for record in records:
        with chat.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
        seam.apply(False)
        expected = as_json(plain.parse_activity(chat, python_seen))
        seam.apply(True)
        assert as_json(reader.parse_activity(chat, seen)) == expected
        assert seen == python_seen
        if record is records[1]:
            texts = [value for event in json.loads(expected) for entry in event["entries"]
                     for value in entry.values() if isinstance(value, str)]
            assert any(shown in text for text in texts), "the record is one main shows"
    assert seam.status()["calls"]["qwen"] == {**dict.fromkeys(cli_runtime.OUTCOMES, 0), "rust": 2, "python": routes}


def test_cargo_runs_with_the_accounts_rust_homes_not_the_suites_empty_home(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite's ``HOME`` is an empty directory. A rustup-managed cargo given
    only that finds no toolchain there, which failed every build on CI's Linux."""
    pwd = pytest.importorskip("pwd")
    account = tmp_path / "account"
    for name in (".rustup", ".cargo"):
        (account / name).mkdir(parents=True)
    stand_in = tmp_path / "bin" / "cargo"
    stand_in.parent.mkdir()
    stand_in.write_text('#!/bin/sh\necho "$RUSTUP_HOME"\necho "$CARGO_HOME"\n', encoding="utf-8")
    stand_in.chmod(0o755)
    monkeypatch.setenv("PATH", str(stand_in.parent), prepend=os.pathsep)
    monkeypatch.setenv(cli_runtime_build.REQUIRED_ENV, "1")
    monkeypatch.delenv("RUSTUP_HOME", raising=False)
    monkeypatch.delenv("CARGO_HOME", raising=False)
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: SimpleNamespace(pw_dir=str(account)))
    assert cli_runtime_build.cargo("build").stdout.splitlines() == [str(account / ".rustup"), str(account / ".cargo")]
    # A home the environment names is the one cargo gets.
    monkeypatch.setenv("RUSTUP_HOME", str(tmp_path / "named"))
    assert cli_runtime_build.cargo("build").stdout.splitlines()[0] == str(tmp_path / "named")
