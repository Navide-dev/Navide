"""What a pane's Formatted view holds, kept with its terminal for the next window.

The text may be anything a person typed: only a window gets it, and it is in no
log, no error and no file.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, error_ledger, resource_limits
from agent_team_backend.terminals import TerminalService, TerminalSession

TEXT = "half a line nobody else may read"


class Socket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


class Terminals:
    """The backend's one terminal table, which every connection shares."""

    def __init__(self) -> None:
        self._sessions: dict[str, TerminalSession] = {}
        self._last_output_at: dict[str, float] = {}

    def get(self, term_id: str) -> Any:
        return self._sessions.get(term_id)

    def force_redraw(self, *args: Any, **kwargs: Any) -> None:
        pass


@pytest.fixture
def terminals() -> Any:
    app._PTY_OWNERS.clear()
    table = Terminals()
    for tid in ("t1", "t2"):
        table._sessions[tid] = TerminalSession(
            id=tid, pane_id=f"pane-{tid}", agent_key="claude", command=["claude"], cwd="/ws",
            handle=None, proc=None,  # type: ignore[arg-type]
        )
    yield table
    app._PTY_OWNERS.clear()


def connection(terminals: Terminals) -> app.Session:
    session = app.Session(Socket())  # type: ignore[arg-type]
    session.terminals = terminals  # type: ignore[assignment]
    return session


async def ask(session: app.Session, msg_type: str, payload: Any) -> dict[str, Any]:
    await app.handle_message(session, {"id": "r", "type": msg_type, "payload": payload})
    return session.websocket.sent[-1]  # type: ignore[attr-defined,no-any-return]


async def reattach(session: app.Session, *ids: str) -> dict[str, Any]:
    return await ask(session, "terminal.reattach", {"terminal_session_ids": list(ids), "cols": 0, "rows": 0})


async def keep(session: app.Session, tid: str = "t1", **over: Any) -> dict[str, Any]:
    return await ask(session, "terminal.rich_input", {
        "terminal_session_id": tid, "text": TEXT, "in_cli": "", "formatted": True, **over})


@pytest.mark.asyncio
async def test_next_window_gets_it_for_that_terminal_only(terminals: Terminals) -> None:
    first, second = connection(terminals), connection(terminals)
    await reattach(first, "t1", "t2")
    assert (await keep(first))["payload"] == {"ok": True}
    answer = await reattach(second, "t1", "t2")
    assert answer["payload"]["rich_inputs"] == {"t1": {"text": TEXT, "in_cli": "", "formatted": True}}
    # A second pane of that window on the same terminal does not show it again.
    assert (await reattach(second, "t1"))["payload"]["rich_inputs"] == {}


@pytest.mark.asyncio
async def test_window_that_let_the_terminal_go_does_not_write_over_the_next(terminals: Terminals) -> None:
    first, second = connection(terminals), connection(terminals)
    await reattach(first, "t1")
    await reattach(second, "t1")
    await keep(second)
    assert (await keep(first, text="older"))["payload"] == {"ok": False}
    assert terminals._sessions["t1"].rich_input == {"text": TEXT, "in_cli": "", "formatted": True}


@pytest.mark.asyncio
async def test_plugin_connection_neither_reads_nor_writes_it(
    terminals: Terminals, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = connection(terminals)
    await reattach(window, "t1")
    await keep(window)
    # A plugin's terminal requests go out on the Host's connection
    # (frontendPluginManager), which signs in as it does here.
    monkeypatch.setattr(app, "_HOST_SESSION_TOKEN", "host-" + "token")
    plugin = connection(terminals)
    assert (await ask(plugin, "host.register", {"token": "host-" + "token"}))["ok"] is True
    assert plugin.host_authenticated is True
    answer = await reattach(plugin, "t1")
    assert answer["payload"]["alive"] == ["t1"]
    assert "rich_inputs" not in answer["payload"]
    assert (await keep(plugin, text="from a plugin"))["error"]["code"] == "UNAUTHORIZED"
    assert TEXT not in json.dumps(plugin.websocket.sent)  # type: ignore[attr-defined]
    assert terminals._sessions["t1"].rich_input["text"] == TEXT  # type: ignore[index]


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"terminal_session_id": "t1", "text": [TEXT], "in_cli": "", "formatted": True},
    {"terminal_session_id": "t1", "text": TEXT, "in_cli": None, "formatted": True},
    {"terminal_session_id": "t1", "text": TEXT, "in_cli": "", "formatted": TEXT},
    {"terminal_session_id": [TEXT], "text": TEXT, "in_cli": "", "formatted": True},
    {"terminal_session_id": "gone", "text": TEXT, "in_cli": "", "formatted": True},
    {"text": TEXT},
    [TEXT],
    TEXT,
])
async def test_malformed_request_repeats_the_text_nowhere(
    terminals: Terminals, payload: Any, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    noted: list[Any] = []
    monkeypatch.setattr(error_ledger, "record", lambda *args, **kwargs: noted.append((args, kwargs)))
    window = connection(terminals)
    with caplog.at_level(logging.DEBUG):
        answer = await ask(window, "terminal.rich_input", payload)
    assert answer.get("ok") is not True or answer["payload"] == {"ok": False}
    assert TEXT not in json.dumps(answer)
    assert TEXT not in caplog.text
    assert TEXT not in repr(noted)
    assert terminals._sessions["t1"].rich_input is None


@pytest.mark.asyncio
async def test_kept_in_memory_only(
    terminals: Terminals, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    noted: list[Any] = []
    monkeypatch.setattr(error_ledger, "record", lambda *args, **kwargs: noted.append((args, kwargs)))
    window = connection(terminals)
    with caplog.at_level(logging.DEBUG):
        await keep(window)
        await reattach(connection(terminals), "t1")
    assert TEXT not in caplog.text
    assert TEXT not in repr(noted)
    # Printed or logged whole, the terminal does not show it; nor is it with what
    # is recorded of a terminal.
    assert TEXT not in repr(terminals._sessions["t1"])
    assert TEXT not in repr(terminals._sessions["t1"].metadata)


@pytest.mark.asyncio
@pytest.mark.skipif(os.name == "nt", reason="POSIX PTY")
@pytest.mark.parametrize("ends", ["closed", "exits"])
async def test_gone_with_its_terminal(ends: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Closing a pane and reclaiming one both end in terminal.kill. A pane opened
    after it, under the same id or another, finds nothing of it."""
    monkeypatch.setattr(resource_limits, "_settings_reader", dict)

    async def emit(_event: Any) -> None:
        pass

    service = TerminalService(emit)
    app._PTY_OWNERS.clear()
    code = "input()" if ends == "exits" else "import time; time.sleep(30)"
    log_path = tmp_path / "pane.log"

    def spawn() -> TerminalSession:
        return service.create(pane_id="p1", agent_key=None, command=[sys.executable, "-c", code],
                              cwd=str(tmp_path), output_log_file=str(log_path))

    old = spawn()
    again = None
    try:
        window = connection(service)  # type: ignore[arg-type]
        assert (await keep(window, old.id))["payload"] == {"ok": True}
        assert old.rich_input is not None
        if ends == "closed":
            assert (await ask(window, "terminal.kill", {"terminal_session_id": old.id, "force": True}))["ok"] is True
        else:
            service.write(old.id, "\r")
        for _ in range(200):
            if old.id not in service._sessions:
                break
            await asyncio.sleep(0.05)
        assert old.rich_input is None
        again = spawn()
        answer = await reattach(connection(service), old.id, again.id)  # type: ignore[arg-type]
        assert answer["payload"]["alive"] == [again.id]
        assert answer["payload"]["rich_inputs"] == {}
        for path in tmp_path.rglob("*"):
            if path.is_file():
                assert TEXT not in path.read_text(encoding="utf-8", errors="replace")
    finally:
        app._PTY_OWNERS.clear()
        for session in filter(None, (old, again)):
            if not session.closed:
                await service.kill(session.id, force=True)
