from __future__ import annotations

import asyncio
import logging
import os
import threading
from types import SimpleNamespace
from typing import Any

import pytest

# Real POSIX PTY behaviour: the module is skipped where these do not exist.
pytest.importorskip("fcntl")

from agent_team_backend.osplat import _posix
from agent_team_backend import app, push_delivery
from agent_team_backend import terminals as terminals_module

class RecordingSocket:
    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[dict[str, Any]] = []
        self.fail = fail

    async def send_json(self, payload: dict[str, Any]) -> None:
        if self.fail:
            raise RuntimeError("socket closed")
        self.sent.append(payload)

class FakeTerminals:
    def __init__(self) -> None:
        self.created: list[SimpleNamespace] = []
        self.killed: list[tuple[str, bool]] = []
        self._sessions: dict[str, SimpleNamespace] = {}

    async def create_async(self, **kwargs: Any) -> Any:
        return self.create(**kwargs)

    def create(self, **kwargs: Any) -> SimpleNamespace:
        term = SimpleNamespace(
            id=f"term-{len(self.created) + 1}",
            pane_id=kwargs["pane_id"],
            command=kwargs["command"],
            proc=SimpleNamespace(pid=1200 + len(self.created)),
            closed=False,
        )
        self.created.append(term)
        self._sessions[term.id] = term
        return term

    async def kill(self, session_id: str, force: bool = False) -> None:
        self.killed.append((session_id, force))
        self._sessions.pop(session_id, None)

    def find_live_by_resume_id(self, *args: Any, **kwargs: Any) -> list[Any]:
        return []

class BlockingAttribution:
    """Registration is instant; the baseline scan (run off-loop after the
    ack) blocks until the test releases it."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.registered: list[str] = []
        self.scanned: list[str] = []
        self.unregistered: list[str] = []

    def register_pane(self, pane_id: str, **_kwargs: Any) -> None:
        self.registered.append(pane_id)

    def scan_pane_baseline(self, pane_id: str) -> None:
        self.started.set()
        self.release.wait(timeout=5)
        self.scanned.append(pane_id)

    def unregister_pane(self, pane_id: str) -> None:
        self.unregistered.append(pane_id)


class AckGatedSocket(RecordingSocket):
    """Parks the terminal.create ack until the test opens the gate — the one
    await left between the PTY spawn and the commit where a cancel can land."""

    def __init__(self) -> None:
        super().__init__()
        self.parked = asyncio.Event()
        self.gate = asyncio.Event()

    async def send_json(self, payload: dict[str, Any]) -> None:
        if payload.get("id") == "create-request" and payload.get("ok"):
            self.parked.set()
            await self.gate.wait()
        await super().send_json(payload)

async def _until(condition: Any, timeout: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        assert asyncio.get_running_loop().time() < deadline, "condition never held"
        await asyncio.sleep(0.01)

def make_session(socket: RecordingSocket | None = None) -> app.Session:
    session = app.Session(socket or RecordingSocket())  # type: ignore[arg-type]
    session.terminals = FakeTerminals()  # type: ignore[assignment]
    return session

@pytest.fixture(autouse=True)
def terminal_create_stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_path_refresh(_agent_key: str) -> None:
        return None

    monkeypatch.setattr(app, "_ensure_fresh_path_for_spawn", no_path_refresh)
    monkeypatch.setattr(app, "_probe_agent_cli_for_spawn", lambda *_args: None)
    monkeypatch.setattr(app, "_register_workspace_and_backfill", lambda _ws: None)
    monkeypatch.setattr(
        app.plugin_wiring,
        "apply_spawn_wiring",
        lambda _host, _agent, command, _pane_id="", _env=None, _cwd="": command,
    )
    app._PTY_OWNERS.clear()
    yield
    app._PTY_OWNERS.clear()

def create_message(*, pane_id: str = "pane-1", generation: str = "gen-1", agent: str = "terminal") -> dict[str, Any]:
    return {
        "id": "create-request",
        "type": "terminal.create",
        "payload": {
            "pane_id": pane_id,
            "create_generation": generation,
            "agent_key": agent,
            "command": "bash",
            "cwd": "/",
            "metadata": {"workspace_path": "/"},
        },
    }

def cancel_message(*, pane_id: str = "pane-1", generation: str = "gen-1", msg_id: str = "cancel-request") -> dict[str, Any]:
    return {
        "id": msg_id,
        "type": "terminal.create.cancel",
        "payload": {"pane_id": pane_id, "create_generation": generation},
    }

@pytest.mark.asyncio
async def test_cancel_before_popen_tombstones_generation() -> None:
    session = make_session()

    await app.handle_message(session, cancel_message())
    await app.handle_message(session, create_message())

    assert session.terminals.created == []  # type: ignore[attr-defined]
    assert session.websocket.sent[0]["payload"]["cancelled"] is True  # type: ignore[attr-defined]
    assert session.websocket.sent[1]["error"]["code"] == "CREATE_CANCELLED"  # type: ignore[attr-defined]

@pytest.mark.asyncio
async def test_ack_does_not_wait_for_the_baseline_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scan used to sit between popen and the ack; on a large session
    tree it outlived the renderer's deadline (#118). Now the create commits
    with the scan still running, and a cancel that arrives after that is the
    usual post-commit no-op."""
    attribution = BlockingAttribution()
    monkeypatch.setattr(app, "attribution", attribution)
    session = make_session()

    create_task = asyncio.create_task(
        app.handle_message(session, create_message(agent="claude"))
    )
    assert await asyncio.to_thread(attribution.started.wait, 2)
    await asyncio.wait_for(create_task, timeout=2)
    assert session.websocket.sent[-1]["ok"] is True  # type: ignore[attr-defined]
    assert attribution.registered == ["pane-1"]
    assert attribution.scanned == []

    await app.handle_message(session, cancel_message())
    attribution.release.set()
    await asyncio.to_thread(attribution.release.wait, 2)

    terminals = session.terminals  # type: ignore[assignment]
    assert session.websocket.sent[-1]["payload"]["cancelled"] is False  # type: ignore[attr-defined]
    assert terminals.killed == []
    assert attribution.unregistered == []
    assert "term-1" in app._PTY_OWNERS


@pytest.mark.asyncio
@pytest.mark.parametrize("response_order", ["natural", "cancel-first", "create-error-first"])
async def test_cancel_before_commit_waits_for_the_scan_then_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
    response_order: str,
) -> None:
    attribution = BlockingAttribution()
    monkeypatch.setattr(app, "attribution", attribution)
    socket = AckGatedSocket()
    session = make_session(socket)
    # Both handlers share rollback, but their result frames have no ordering
    # contract. Exercise either legal completion order before taking the send
    # lock, so correctness is tied to request identity rather than scheduling.
    create_error_sent = asyncio.Event()
    cancel_sent = asyncio.Event()
    original_send = session.send_json

    async def ordered_send(frame: dict[str, Any]) -> None:
        is_create_error = frame.get("id") == "create-request" and not frame.get("ok")
        is_cancel = frame.get("id") == "cancel-request"
        if response_order == "cancel-first" and is_create_error:
            await asyncio.wait_for(cancel_sent.wait(), timeout=2)
        if response_order == "create-error-first" and is_cancel:
            await asyncio.wait_for(create_error_sent.wait(), timeout=2)
        await original_send(frame)
        if is_create_error:
            create_error_sent.set()
        if is_cancel:
            cancel_sent.set()

    monkeypatch.setattr(session, "send_json", ordered_send)

    create_task = asyncio.create_task(
        app.handle_message(session, create_message(agent="claude"))
    )
    await asyncio.wait_for(socket.parked.wait(), timeout=2)
    assert await asyncio.to_thread(attribution.started.wait, 2)
    cancel_task = asyncio.create_task(app.handle_message(session, cancel_message()))
    await asyncio.sleep(0.05)
    assert attribution.unregistered == []  # rollback is parked behind the scan

    attribution.release.set()
    await _until(lambda: attribution.unregistered == ["pane-1"])
    # The cancel's own response queues behind the parked ack on the session's
    # send lock, so the gate opens before either task is awaited.
    socket.gate.set()
    await asyncio.gather(create_task, cancel_task)

    terminals = session.terminals  # type: ignore[assignment]
    assert terminals.killed == [("term-1", True)]
    assert attribution.registered == ["pane-1"]
    assert attribution.scanned == ["pane-1"]
    assert attribution.unregistered == ["pane-1"]
    assert "term-1" not in app._PTY_OWNERS
    assert terminals._sessions == {}
    create_errors = [frame for frame in socket.sent if frame.get("id") == "create-request" and frame.get("ok") is False]
    cancel_results = [frame for frame in socket.sent if frame.get("id") == "cancel-request"]
    assert len(create_errors) == 1
    assert create_errors[0]["error"]["code"] == "CREATE_CANCELLED"
    assert len(cancel_results) == 1
    assert cancel_results[0]["ok"] is True
    assert cancel_results[0]["payload"]["cancelled"] is True
    if response_order == "cancel-first":
        assert socket.sent.index(cancel_results[0]) < socket.sent.index(create_errors[0])
    elif response_order == "create-error-first":
        assert socket.sent.index(create_errors[0]) < socket.sent.index(cancel_results[0])

@pytest.mark.asyncio
async def test_send_failure_marks_dead_and_rolls_back_uncommitted_terminal() -> None:
    session = make_session(RecordingSocket(fail=True))

    await app.handle_message(session, create_message())

    assert session.dead is True
    assert session.terminals.killed == [("term-1", True)]  # type: ignore[attr-defined]
    assert "term-1" not in app._PTY_OWNERS

@pytest.mark.asyncio
async def test_already_dead_session_rolls_back_before_commit() -> None:
    session = make_session()
    session.dead = True

    await app.handle_message(session, create_message())

    assert session.websocket.sent == []  # type: ignore[attr-defined]
    assert session.terminals.killed == [("term-1", True)]  # type: ignore[attr-defined]

@pytest.mark.asyncio
async def test_handler_cancellation_before_commit_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attribution = BlockingAttribution()
    monkeypatch.setattr(app, "attribution", attribution)
    socket = AckGatedSocket()
    session = make_session(socket)
    create_task = asyncio.create_task(
        app.handle_message(session, create_message(agent="claude"))
    )
    await asyncio.wait_for(socket.parked.wait(), timeout=2)
    assert await asyncio.to_thread(attribution.started.wait, 2)

    create_task.cancel()
    attribution.release.set()
    with pytest.raises(asyncio.CancelledError):
        await create_task

    assert session.terminals.killed == [("term-1", True)]  # type: ignore[attr-defined]
    assert attribution.unregistered == ["pane-1"]
    assert "term-1" not in app._PTY_OWNERS

@pytest.mark.asyncio
async def test_cancel_while_the_spawn_runs_off_loop_still_kills_the_child() -> None:
    """Windows spawns on a worker thread, so terminal.create.cancel can land
    mid-spawn. Its rollback finds no term_id yet and is spent by the time the
    child exists — the create itself has to put that child down."""
    session = make_session()
    real_create_async = session.terminals.create_async  # type: ignore[attr-defined]
    spawning = asyncio.Event()
    release = asyncio.Event()

    async def slow_create_async(**kwargs: Any) -> Any:
        spawning.set()
        await release.wait()
        return await real_create_async(**kwargs)

    session.terminals.create_async = slow_create_async  # type: ignore[attr-defined]
    create_task = asyncio.create_task(app.handle_message(session, create_message()))
    await asyncio.wait_for(spawning.wait(), timeout=2)

    await app.handle_message(session, cancel_message())
    release.set()
    await asyncio.wait_for(create_task, timeout=2)

    assert session.terminals.killed == [("term-1", True)]  # type: ignore[attr-defined]
    assert "term-1" not in app._PTY_OWNERS
    codes = [(m.get("error") or {}).get("code") for m in session.websocket.sent]  # type: ignore[attr-defined]
    assert "CREATE_CANCELLED" in codes

@pytest.mark.asyncio
async def test_a_new_pty_is_claimed_before_its_folder_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    """What an unclaimed PTY prints is dropped (app._active_emit), so nothing may
    be awaited between the spawn and the claim. The folder record still comes
    after the process exists and before the window hears of it."""
    from agent_team_backend import folder_start

    session = make_session()
    seen: list[tuple[bool, bool]] = []

    def started(_seen: Any, _memory: Any, terminal_id: str = "", _agent: str = "") -> bool:
        acked = any(m.get("id") == "create-request" for m in session.websocket.sent)  # type: ignore[attr-defined]
        seen.append((app._PTY_OWNERS.get(terminal_id) is session, acked))
        return False

    monkeypatch.setattr(folder_start, "started", started)
    await app.handle_message(session, create_message())

    assert seen == [(True, False)]
    assert session.websocket.sent[-1]["ok"] is True  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_cancel_while_the_folder_is_recorded_leaves_no_child_and_no_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import folder_start

    session = make_session()
    recording = threading.Event()
    release = threading.Event()

    def started(*_args: Any) -> bool:
        recording.set()
        release.wait(timeout=5)
        return False

    monkeypatch.setattr(folder_start, "started", started)
    create_task = asyncio.create_task(app.handle_message(session, create_message()))
    assert await asyncio.to_thread(recording.wait, 2)
    cancel_task = asyncio.create_task(app.handle_message(session, cancel_message()))
    await asyncio.sleep(0.05)
    release.set()
    await asyncio.wait_for(asyncio.gather(create_task, cancel_task), timeout=5)

    assert ("term-1", True) in session.terminals.killed  # type: ignore[attr-defined]
    assert session.terminals._sessions == {}  # type: ignore[attr-defined]
    assert "term-1" not in app._PTY_OWNERS
    codes = [(m.get("error") or {}).get("code") for m in session.websocket.sent]  # type: ignore[attr-defined]
    assert "CREATE_CANCELLED" in codes


@pytest.mark.asyncio
async def test_repeated_cancel_is_idempotent() -> None:
    session = make_session()

    await app.handle_message(session, cancel_message(msg_id="cancel-1"))
    await app.handle_message(session, cancel_message(msg_id="cancel-2"))

    assert [message["payload"]["cancelled"] for message in session.websocket.sent] == [True, True]  # type: ignore[attr-defined]
    assert session.terminals.killed == []  # type: ignore[attr-defined]

@pytest.mark.asyncio
async def test_repeated_committed_create_reuses_same_terminal() -> None:
    session = make_session()

    await app.handle_message(session, create_message())
    await app.handle_message(session, create_message())

    assert len(session.terminals.created) == 1  # type: ignore[attr-defined]
    # terminal.create.progress events come before each answer.
    answers = [m for m in session.websocket.sent if m.get("type") != "terminal.create.progress"]  # type: ignore[attr-defined]
    assert [message["payload"]["terminal_session_id"] for message in answers] == [
        "term-1",
        "term-1",
    ]

@pytest.mark.asyncio
async def test_cancel_after_ack_does_not_kill_committed_terminal() -> None:
    session = make_session()

    await app.handle_message(session, create_message())
    await app.handle_message(session, cancel_message())

    assert session.websocket.sent[-1]["payload"]["cancelled"] is False  # type: ignore[attr-defined]
    assert session.terminals.killed == []  # type: ignore[attr-defined]
    assert "term-1" in session.terminals._sessions  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_cancel_after_ack_names_the_committed_terminal() -> None:
    """A window that gave up on the create (its request timed out) learns the
    PTY it would otherwise leave running unseen."""
    session = make_session()

    await app.handle_message(session, create_message())
    await app.handle_message(session, cancel_message())

    assert session.websocket.sent[-1]["payload"]["terminal_session_id"] == "term-1"  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_cancel_before_any_create_names_no_terminal() -> None:
    session = make_session()

    await app.handle_message(session, cancel_message())

    assert "terminal_session_id" not in session.websocket.sent[-1]["payload"]  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_every_create_logs_its_steps_and_outcome(caplog: pytest.LogCaptureFixture) -> None:
    session = make_session()

    with caplog.at_level(logging.INFO, logger="agent_team_backend.ws_handlers"):
        await app.handle_message(session, create_message())

    [line] = [r.getMessage() for r in caplog.records if r.getMessage().startswith("terminal.create: pane=")]
    assert "outcome=ok" in line
    for step in ("started+", "path+", "probe+", "spawn+", "spawned+"):
        assert step in line, step

@pytest.mark.asyncio
async def test_terminal_kill_requires_owner_and_clears_owner() -> None:
    first = make_session()
    second = make_session()
    term = first.terminals.create(  # type: ignore[attr-defined]
        pane_id="pane-1", command="bash"
    )
    app._PTY_OWNERS[term.id] = first

    await app.handle_message(
        second,
        {"id": "kill-1", "type": "terminal.kill", "payload": {"terminal_session_id": term.id}},
    )
    assert second.websocket.sent[-1]["error"]["code"] == "TERMINAL_NOT_OWNED"  # type: ignore[attr-defined]
    assert second.terminals.killed == []  # type: ignore[attr-defined]

    # Reattach is the legal ownership transfer before a new connection kills.
    second.terminals = first.terminals
    await app.handle_message(
        second,
        {"id": "reattach", "type": "terminal.reattach", "payload": {"terminal_session_ids": [term.id]}},
    )
    await app.handle_message(
        second,
        {"id": "kill-2", "type": "terminal.kill", "payload": {"terminal_session_id": term.id}},
    )
    assert second.terminals.killed == [(term.id, False)]  # type: ignore[attr-defined]
    assert term.id not in app._PTY_OWNERS

# ── the push channel a create wires ─────────────────────────────────────────
# A push channel is wired into the command before the spawn, but a spawn is not
# a pane: it can still die, and the create can still be rolled back. What the
# window is told, and when, has to follow the PTY rather than the wiring.

@pytest.fixture()
def push_events(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A timeline of PTY creates and push_state broadcasts, in order."""
    timeline: list[str] = []

    async def fake_broadcast(event, **_kwargs):
        if event.get("type") == "agent_msg.push_state":
            timeline.append(f"push_state:{event['payload']['ready']}")

    monkeypatch.setattr(app, "broadcast", fake_broadcast)
    push_delivery._reset_for_test()
    yield timeline
    push_delivery._reset_for_test()

def _free_attribution(monkeypatch: pytest.MonkeyPatch) -> BlockingAttribution:
    attribution = BlockingAttribution()
    attribution.release.set()
    monkeypatch.setattr(app, "attribution", attribution)
    return attribution

@pytest.mark.asyncio
async def test_the_channel_is_announced_only_once_the_pty_exists(
    push_events: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _free_attribution(monkeypatch)
    session = make_session()
    real_create = session.terminals.create  # type: ignore[attr-defined]

    def recording_create(**kwargs: Any):
        push_events.append("pty")
        return real_create(**kwargs)

    session.terminals.create = recording_create  # type: ignore[attr-defined]

    await app.handle_message(session, create_message(agent="qwen"))

    assert push_events == ["pty", "push_state:True"]

@pytest.mark.asyncio
async def test_a_spawn_that_never_starts_announces_nothing_and_keeps_no_channel(
    push_events: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The channel was wired into the command; the PTY then failed. A window
    told it could push here would push into a pane that does not exist."""
    _free_attribution(monkeypatch)
    session = make_session()

    def failing_create(**_kwargs: Any):
        raise RuntimeError("spawn failed")

    session.terminals.create = failing_create  # type: ignore[attr-defined]

    await app.handle_message(session, create_message(agent="qwen"))

    assert push_events == []
    # And the rollback dropped the registration, so nothing can be pushed to
    # the pane id either — the watch file goes with it.
    assert push_delivery.get("pane-1") is None

@pytest.mark.asyncio
async def test_a_cancelled_create_takes_the_channel_with_it(
    push_events: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    attribution = BlockingAttribution()
    monkeypatch.setattr(app, "attribution", attribution)
    socket = AckGatedSocket()
    session = make_session(socket)

    create_task = asyncio.create_task(
        app.handle_message(session, create_message(agent="qwen"))
    )
    await asyncio.wait_for(socket.parked.wait(), timeout=2)
    cancel_task = asyncio.create_task(app.handle_message(session, cancel_message()))
    await asyncio.sleep(0)
    attribution.release.set()
    await _until(lambda: attribution.unregistered == ["pane-1"])
    socket.gate.set()
    await asyncio.gather(create_task, cancel_task)

    assert push_delivery.get("pane-1") is None

@pytest.mark.asyncio
async def test_terminal_service_create_rolls_back_post_popen_setup_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def emit(_event: dict[str, Any]) -> None:
        return None

    class FakeProcess:
        pid = 9876
        returncode: int | None = None

        def wait(self, timeout: float | None = None) -> int:
            self.returncode = -9
            return self.returncode

        def poll(self) -> int | None:
            return self.returncode

    service = terminals_module.TerminalService(emit)
    process = FakeProcess()
    opened: list[int] = []
    real_openpty = _posix.pty.openpty

    def recording_openpty() -> tuple[int, int]:
        master, slave = real_openpty()
        opened.append(master)
        return master, slave

    registered = threading.Event()
    unregistered = threading.Event()
    killed: list[tuple[int, bool]] = []

    monkeypatch.setattr(_posix.pty, "openpty", recording_openpty)
    monkeypatch.setattr(terminals_module.shutil, "which", lambda _cmd: "/bin/bash")
    monkeypatch.setattr(terminals_module.subprocess, "Popen", lambda *_a, **_kw: process)
    monkeypatch.setattr(terminals_module.pty_registry, "register", lambda *_a: registered.set())
    monkeypatch.setattr(terminals_module.pty_registry, "unregister", lambda *_a: unregistered.set())
    # Stub the seam, not the os primitives under it: the rollback asks
    # `process_tree.group_of` / `kill_group`, and which group gets killed is
    # the platform-neutral fact this test is about (the signal is
    # `_posix`'s business). The module stays gated on fcntl regardless —
    # the real PTY above is POSIX — so this does not unlock Windows.
    monkeypatch.setattr(terminals_module.osplat.process_tree, "group_of", lambda pid: pid)
    monkeypatch.setattr(
        terminals_module.osplat.process_tree,
        "kill_group",
        lambda pgid, *, force: killed.append((pgid, force)),
    )

    def fail_add_reader(*_args: Any) -> None:
        raise RuntimeError("reader setup failed")

    monkeypatch.setattr(service._loop, "add_reader", fail_add_reader)

    with pytest.raises(RuntimeError, match="reader setup failed"):
        service.create(pane_id="pane-1", agent_key=None, command="bash", cwd="/")

    assert await asyncio.to_thread(registered.wait, 2)
    assert await asyncio.to_thread(unregistered.wait, 2)
    assert service._sessions == {}
    assert process.returncode == -9
    assert killed == [(9876, True)]
    with pytest.raises(OSError):
        os.fstat(opened[0])
