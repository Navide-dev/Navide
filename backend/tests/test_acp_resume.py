"""An ACP pane reopening its earlier session: session/resume, session/load, or
an honest new session when the agent cannot (against tests/fake_acp_agent.py)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import acp_session_store, acp_ws, pty_registry
from agent_team_backend.acp_sessions import AcpSessionService
from agent_team_backend.acp_vendors import AcpLaunch

FAKE_AGENT = Path(__file__).with_name("fake_acp_agent.py")


def _argv(scenario: str = "reply") -> list[str]:
    return [sys.executable, str(FAKE_AGENT), scenario]


@pytest.fixture(autouse=True)
def _no_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pty_registry, "register", lambda pid, argv: None)
    monkeypatch.setattr(pty_registry, "unregister", lambda pid: None)


class Events:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    async def __call__(self, event: dict[str, Any]) -> None:
        self.items.append(event)


@pytest.fixture
async def service() -> Any:
    svc = AcpSessionService(emit=Events())
    yield svc
    await svc.kill_all()


def _env(tmp_path: Path, **extra: str) -> dict[str, str]:
    return {**os.environ, "ACP_FAKE_CALLS": str(tmp_path / "calls.jsonl"), **extra}


def _calls(tmp_path: Path) -> list[str]:
    path = tmp_path / "calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line)["method"] for line in path.read_text().splitlines()]


async def test_resume_is_preferred_when_the_agent_offers_it(service, tmp_path) -> None:
    session = await service.create(
        pane_id="p1", agent_key="fake", argv=_argv(), cwd=str(tmp_path),
        env=_env(tmp_path, ACP_FAKE_CAPS="resume"), load_session_id="s-1",
    )

    assert _calls(tmp_path) == ["session/resume"]
    assert (session.acp_session_id, session.resumed, session.resume_note) == ("s-1", "resume", "")
    snap = session.snapshot()
    assert snap["resumed"] == "resume" and snap["resume_requested"] == "s-1" and snap["resume_session"] is True


async def test_load_is_used_when_resume_is_not_offered(service, tmp_path) -> None:
    session = await service.create(
        pane_id="p1", agent_key="fake", argv=_argv(), cwd=str(tmp_path),
        env=_env(tmp_path), load_session_id="s-1",
    )

    assert _calls(tmp_path) == ["session/load"]
    assert (session.acp_session_id, session.resumed) == ("s-1", "load")


async def test_an_agent_that_cannot_reopen_gets_a_new_session_and_says_so(service, tmp_path) -> None:
    session = await service.create(
        pane_id="p1", agent_key="fake", argv=_argv(), cwd=str(tmp_path),
        env=_env(tmp_path, ACP_FAKE_CAPS="none"), load_session_id="old-1",
    )

    assert _calls(tmp_path) == ["session/new"]
    assert session.resumed == "new" and session.resume_requested == "old-1"
    assert session.resume_note == "this agent cannot reopen an earlier session"
    assert session.state == "idle"


async def test_a_refused_reopen_falls_back_to_a_new_session(service, tmp_path) -> None:
    session = await service.create(
        pane_id="p1", agent_key="fake", argv=_argv(), cwd=str(tmp_path),
        env=_env(tmp_path, ACP_FAKE_CAPS="resume", ACP_FAKE_REOPEN_ERROR="1"), load_session_id="gone",
    )

    assert _calls(tmp_path) == ["session/resume", "session/new"]
    assert session.resumed == "new" and "session not found" in session.resume_note
    assert session.acp_session_id == "s-1"


async def test_a_plain_start_reports_no_reopen(service, tmp_path) -> None:
    session = await service.create(pane_id="p1", agent_key="fake", argv=_argv(), cwd=str(tmp_path), env=_env(tmp_path))

    assert _calls(tmp_path) == ["session/new"]
    assert (session.resumed, session.resume_requested, session.resume_note) == ("", "", "")


# -- the session record ------------------------------------------------------

def test_the_record_holds_pane_and_session_ids_only_and_is_owner_only(tmp_path) -> None:
    acp_session_store.remember("pane-a", "s-1")
    acp_session_store.remember("pane-b", "s-2")
    acp_session_store.forget("pane-b")

    path = tmp_path / acp_session_store.FILE_NAME
    assert json.loads(path.read_text()) == {"pane-a": "s-1"}
    assert acp_session_store.last_session("pane-a") == "s-1"
    assert acp_session_store.last_session("pane-b") == ""
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o600


def test_an_unreadable_record_reads_as_empty(tmp_path) -> None:
    (tmp_path / acp_session_store.FILE_NAME).write_text("{not json")

    assert acp_session_store.last_session("pane-a") == ""
    acp_session_store.remember("pane-a", "s-9")
    assert acp_session_store.last_session("pane-a") == "s-9"


# -- acp.create / acp.kill ---------------------------------------------------

class Window:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.window_id = "win"
        self.dead = False

    async def send_json(self, message: dict[str, Any]) -> None:
        self.sent.append(message)

    def result(self, msg_id: str) -> dict[str, Any]:
        return next(m for m in self.sent if m.get("id") == msg_id)


@pytest.fixture
def launchable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(acp_ws, "_SERVICE", None)
    monkeypatch.setattr(acp_ws, "_OWNERS", {})
    monkeypatch.setattr(acp_ws, "_CREATORS", {})
    monkeypatch.setattr(acp_ws, "_OWNERLESS_SINCE", {})
    monkeypatch.setattr(acp_ws, "acp_launch", lambda key: AcpLaunch(argv=tuple(_argv())))
    monkeypatch.setattr(acp_ws, "cli_vendor", lambda key: SimpleNamespace(spawn_env_defaults=()))


async def test_create_records_the_session_resume_reopens_it_and_closing_forgets_it(
    launchable, monkeypatch, tmp_path,
) -> None:
    monkeypatch.setenv("ACP_FAKE_CAPS", "resume")
    window = Window()
    try:
        await acp_ws.acp_create(window, "c1", "acp.create", {"agent_key": "x", "pane_id": "p1", "cwd": str(tmp_path)})
        first = window.result("c1")["payload"]["session"]
        assert first["resumed"] == "" and acp_session_store.last_session("p1") == "s-1"
        await acp_ws.shutdown()  # Navide quits: the record stays

        await acp_ws.acp_create(
            window, "c2", "acp.create",
            {"agent_key": "x", "pane_id": "p2", "cwd": str(tmp_path), "resume_from_pane": "p1"},
        )
        again = window.result("c2")["payload"]["session"]
        assert again["resumed"] == "resume" and again["resume_requested"] == "s-1"
        # The restored pane carries the record on; the pane it replaced is gone.
        assert acp_session_store.last_session("p2") == "s-1"
        assert acp_session_store.last_session("p1") == ""

        await acp_ws.acp_kill(window, "k", "acp.kill", {"session_id": again["session_id"]})
        assert acp_session_store.last_session("p2") == ""
    finally:
        await acp_ws.shutdown()


async def test_a_loaded_session_shows_its_history_in_the_window(launchable, monkeypatch, tmp_path) -> None:
    # session/load replays the history as session/update before it answers,
    # that is before acp.create has made this window the session's owner.
    monkeypatch.delenv("ACP_FAKE_CAPS", raising=False)  # loadSession only
    window = Window()
    try:
        await acp_ws.acp_create(window, "c1", "acp.create", {"agent_key": "x", "pane_id": "p1", "cwd": str(tmp_path)})
        await acp_ws.shutdown()
        window.sent.clear()

        await acp_ws.acp_create(
            window, "c2", "acp.create",
            {"agent_key": "x", "pane_id": "p2", "cwd": str(tmp_path), "resume_from_pane": "p1"},
        )
        assert window.result("c2")["payload"]["session"]["resumed"] == "load"
        # Only the history goes ahead of the reply: no state ("idle") before the
        # window has the session id it would send a prompt to.
        before_reply = window.sent[: window.sent.index(window.result("c2"))]
        assert {m.get("type") for m in before_reply} == {"acp.update"}
        updates = json.dumps([m["payload"] for m in window.sent if m.get("type") == "acp.update"])
        assert "earlier question" in updates
        assert "earlier answer" in updates
    finally:
        await acp_ws.shutdown()


async def test_resume_with_nothing_recorded_is_a_plain_start(launchable, tmp_path) -> None:
    window = Window()
    try:
        await acp_ws.acp_create(
            window, "c", "acp.create",
            {"agent_key": "x", "pane_id": "p9", "cwd": str(tmp_path), "resume_from_pane": "p8"},
        )
        assert window.result("c")["payload"]["session"]["resumed"] == ""
    finally:
        await acp_ws.shutdown()


async def test_a_reopened_session_keeps_the_modes_its_load_answer_offered(service, tmp_path) -> None:
    session = await service.create(
        pane_id="p1", agent_key="fake", argv=_argv(), cwd=str(tmp_path),
        env=_env(tmp_path, ACP_FAKE_MODES="1"), load_session_id="s-1",
    )

    assert session.resumed == "load"
    assert session.snapshot()["modes"]["currentModeId"] == "default"
