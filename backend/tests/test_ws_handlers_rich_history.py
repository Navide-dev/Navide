"""rich.history: a pane's recent turns read back from its CLI's own log.

The rich output view only sees `agent.activity` from the moment its window
opened; this is how it fills in what came before. Pinned here: the pane
resolves through the live-scan registry (same as tokens.turns), the fold is
the frontend's (prompt + final reply per turn), paging from the newest end,
the error codes, that a sign-in pane is refused, that the parse runs on its
own worker (never queueing the token live scans), and that real Claude and
Codex logs come back as turns.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, cli_handoff, login_panes
from agent_team_backend.cli_vendors.claude import ClaudeLogReader
from agent_team_backend.cli_vendors.codex import CodexLogReader
from agent_team_backend.log_readers.base import ActivityEvent, LogReader


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


def _ev(event_type: str, text: str, detail: str = "", session_id: str = "sess-1") -> ActivityEvent:
    return ActivityEvent(
        vendor="fake", event_type=event_type, cwd="", session_id=session_id,
        file_path="", dedup_key="", timestamp="2026-11-29T00:00:00Z", detail=detail, text=text,
    )


class _Reader(LogReader):
    vendor = "fake"

    def __init__(self) -> None:
        self.events: list[ActivityEvent] = []
        self.threads: list[str] = []

    def project_dirs(self) -> list[Path]:
        return []

    def session_files(self) -> list[Path]:
        return []

    def parse_session_file(self, path: Path, seen_keys: set[str]) -> list:
        return []

    def parse_activity(self, path: Path, seen_keys: set[str]) -> list[ActivityEvent]:
        assert not seen_keys  # replayed from the top, never the watcher's set
        self.threads.append(threading.current_thread().name)
        return list(self.events)


@pytest.fixture()
def reader(monkeypatch: pytest.MonkeyPatch) -> _Reader:
    fake = _Reader()
    monkeypatch.setattr(app, "_readers", [fake])
    monkeypatch.setattr(app, "_live_scans", {})
    app._history_cache.clear()
    login_panes._reset_for_test()
    return fake


def _bind(tmp_path: Path, pane_id: str, session_id: str, *, vendor: str = "fake",
          session_file: str | None = None) -> Path:
    log = tmp_path / f"{session_id}.jsonl"
    if session_file is None:
        log.write_text("{}\n", encoding="utf-8")
    app._live_scans[(str(tmp_path), session_id)] = {
        "vendor": vendor, "session_id": session_id,
        "session_file": str(log) if session_file is None else session_file,
        "identity": "", "size": -1, "mtime": -1.0, "cursor": {},
        "totals": {"input": 0, "output": 0, "calls": 0}, "panes": {pane_id},
    }
    return log


async def _call(**payload: Any) -> dict[str, Any]:
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "m1", "type": "rich.history", "payload": payload})
    return session.websocket.sent[-1]  # type: ignore[attr-defined]


async def test_turns_fold_like_the_live_view_and_run_on_the_history_worker(
    reader: _Reader, tmp_path: Path,
) -> None:
    reader.events = [
        _ev("agent_active", "first", "user"),
        _ev("agent_active", "", "tool_use"),          # no text: ignored
        _ev("turn_complete", "reply one"),
        _ev("turn_complete", "reply one"),            # a turn end seen twice
        _ev("turn_complete", "reply without prompt"),
        _ev("agent_active", "second", "prompt"),      # still running
    ]
    _bind(tmp_path, "pane-a", "sess-1")
    frame = await _call(pane_id="pane-a")
    assert frame["type"] == "rich.history.result"
    reply = frame["payload"]
    assert reply["ok"] is True
    assert (reply["pane_id"], reply["vendor"], reply["session_id"]) == ("pane-a", "fake", "sess-1")
    assert (reply["total"], reply["start"]) == (3, 0)
    assert [(t["index"], t["prompt"], t["reply"]) for t in reply["turns"]] == [
        (0, "first", "reply one"),
        (1, "", "reply without prompt"),
        (2, "second", ""),
    ]
    assert reader.threads and all(t.startswith("rich-history") for t in reader.threads)


async def test_pages_from_the_newest_end(reader: _Reader, tmp_path: Path) -> None:
    for n in range(7):
        reader.events += [_ev("agent_active", f"p{n}", "user"), _ev("turn_complete", f"r{n}")]
    _bind(tmp_path, "pane-a", "sess-1")
    newest = (await _call(pane_id="pane-a", limit=3))["payload"]
    assert (newest["total"], newest["start"]) == (7, 4)
    assert [t["prompt"] for t in newest["turns"]] == ["p4", "p5", "p6"]
    older = (await _call(pane_id="pane-a", limit=3, before=4))["payload"]
    assert older["start"] == 1
    assert [t["index"] for t in older["turns"]] == [1, 2, 3]
    oldest = (await _call(pane_id="pane-a", limit=3, before=1))["payload"]
    assert (oldest["start"], [t["prompt"] for t in oldest["turns"]]) == (0, ["p0"])


async def test_a_long_reply_is_cut_and_marked(reader: _Reader, tmp_path: Path) -> None:
    reader.events = [_ev("turn_complete", "x" * (app._HISTORY_REPLY_MAX_CHARS + 5))]
    _bind(tmp_path, "pane-a", "sess-1")
    turn = (await _call(pane_id="pane-a"))["payload"]["turns"][0]
    assert len(turn["reply"]) == app._HISTORY_REPLY_MAX_CHARS
    assert turn["truncated"] is True


async def test_full_returns_one_cut_reply_whole_on_the_history_worker(
    reader: _Reader, tmp_path: Path,
) -> None:
    long = "x" * (app._HISTORY_REPLY_MAX_CHARS + 5)
    reader.events = [
        _ev("agent_active", "short", "user"), _ev("turn_complete", "r0"),
        _ev("agent_active", "long", "user"), _ev("turn_complete", long),
    ]
    _bind(tmp_path, "pane-a", "sess-1")
    await _call(pane_id="pane-a")  # the page cache holds the cut copy
    frame = await _call(pane_id="pane-a", full=True, index=1, prompt="long")
    assert frame["type"] == "rich.history.result"
    assert frame["payload"] == {"ok": True, "pane_id": "pane-a", "session_id": "sess-1", "index": 1, "reply": long}
    assert all(t.startswith("rich-history") for t in reader.threads)
    # Read uncached every time: nothing whole is kept between requests.
    await _call(pane_id="pane-a", full=True, index=1)
    assert len(reader.threads) == 3
    # The cut page is unchanged by a full read.
    page = (await _call(pane_id="pane-a"))["payload"]["turns"]
    assert len(page[1]["reply"]) == app._HISTORY_REPLY_MAX_CHARS


async def test_full_finds_a_live_turn_by_when_its_prompt_was_logged(
    reader: _Reader, tmp_path: Path,
) -> None:
    long = "y" * (app._HISTORY_REPLY_MAX_CHARS + 1)
    first = _ev("agent_active", "same", "user")
    second = _ev("agent_active", "same", "user")
    second.timestamp = "2026-11-29T00:00:05Z"
    reader.events = [first, _ev("turn_complete", "early"), second, _ev("turn_complete", long)]
    _bind(tmp_path, "pane-a", "sess-1")
    reply = (await _call(pane_id="pane-a", full=True, started_at="2026-11-29T00:00:05Z", prompt="same"))["payload"]
    assert (reply["index"], reply["reply"]) == (1, long)
    # An index that no longer names that turn falls back to the identity.
    reply = (await _call(pane_id="pane-a", full=True, index=0, started_at="2026-11-29T00:00:05Z", prompt="same"))["payload"]
    assert reply["index"] == 1
    assert (await _call(pane_id="pane-a", full=True, started_at="2026-01-01T00:00:00Z"))["payload"] == {
        "ok": False, "error": "turn-missing",
    }
    assert (await _call(pane_id="pane-a", full=True))["payload"] == {"ok": False, "error": "turn-missing"}


async def test_full_on_a_sign_in_pane_is_refused(reader: _Reader, tmp_path: Path) -> None:
    reader.events = [_ev("turn_complete", "token: hunter2")]
    _bind(tmp_path, "pane-login", "sess-1")
    login_panes.note("pane-login", {"login_pane": True})
    assert (await _call(pane_id="pane-login", full=True, index=0))["payload"] == {"ok": False, "error": "login-pane"}
    assert reader.threads == []


async def test_a_shared_store_keeps_only_this_sessions_events(reader: _Reader, tmp_path: Path) -> None:
    reader.events = [
        _ev("turn_complete", "mine", session_id="sess-1"),
        _ev("turn_complete", "someone else's", session_id="sess-2"),
    ]
    _bind(tmp_path, "pane-a", "sess-1")
    turns = (await _call(pane_id="pane-a"))["payload"]["turns"]
    assert [t["reply"] for t in turns] == ["mine"]


async def test_an_unchanged_log_is_read_once(reader: _Reader, tmp_path: Path) -> None:
    reader.events = [_ev("turn_complete", "r")]
    log = _bind(tmp_path, "pane-a", "sess-1")
    await _call(pane_id="pane-a")
    await _call(pane_id="pane-a")
    assert len(reader.threads) == 1
    log.write_text("{}\n{}\n", encoding="utf-8")  # it grew: read again
    await _call(pane_id="pane-a")
    assert len(reader.threads) == 2


async def test_error_codes(reader: _Reader, tmp_path: Path) -> None:
    assert (await _call())["payload"] == {"ok": False, "error": "no-session"}
    assert (await _call(pane_id="nope"))["payload"] == {"ok": False, "error": "no-session"}
    _bind(tmp_path, "pane-gone", "sess-gone", session_file=str(tmp_path / "missing.jsonl"))
    assert (await _call(pane_id="pane-gone"))["payload"] == {
        "ok": False, "error": "file-missing", "detail": "sess-gone",
    }
    _bind(tmp_path, "pane-x", "sess-x", vendor="other")
    assert (await _call(pane_id="pane-x"))["payload"] == {
        "ok": False, "error": "unknown-vendor", "detail": "other",
    }


async def test_a_pane_rebuilt_around_its_pty_is_found_by_its_new_id(
    reader: _Reader, tmp_path: Path,
) -> None:
    # A window reload rebuilds the pane around the live PTY under a new id;
    # the registry still names the id the PTY was created under.
    reader.events = [_ev("turn_complete", "before the reload")]
    _bind(tmp_path, "pane-old", "sess-1")
    agent_messaging._reset_for_test()
    try:
        agent_messaging.add_aliases("pane-new", ["pane-old"], str(tmp_path))
        reply = (await _call(pane_id="pane-new"))["payload"]
    finally:
        agent_messaging._reset_for_test()
    assert reply["ok"] is True
    assert [t["reply"] for t in reply["turns"]] == ["before the reload"]


async def test_a_sign_in_pane_is_refused(reader: _Reader, tmp_path: Path) -> None:
    reader.events = [_ev("turn_complete", "token: hunter2")]
    _bind(tmp_path, "pane-login", "sess-1")
    login_panes.note("pane-login", {"login_pane": True})
    assert (await _call(pane_id="pane-login"))["payload"] == {"ok": False, "error": "login-pane"}
    assert reader.threads == []


def _write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


async def test_a_real_claude_transcript_comes_back_as_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(app, "_readers", [ClaudeLogReader()])
    monkeypatch.setattr(app, "_live_scans", {})
    app._history_cache.clear()
    session = tmp_path / "projects" / "-tmp-demo" / "abc-123.jsonl"
    _write_jsonl(session, [
        {"type": "user", "timestamp": "2026-11-29T01:00:00Z", "message": {"content": "Fix the login bug"}},
        {"type": "assistant", "timestamp": "2026-11-29T01:00:05Z",
         "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "## Fixed\n\nDone."}]}},
    ])
    app._live_scans[(str(tmp_path), "abc-123")] = {
        "vendor": "claude", "session_id": "abc-123", "session_file": str(session),
        "panes": {"pane-c"},
    }
    reply = (await _call(pane_id="pane-c"))["payload"]
    assert reply["ok"] is True
    assert [(t["prompt"], t["reply"]) for t in reply["turns"]] == [("Fix the login bug", "## Fixed\n\nDone.")]


async def test_a_real_codex_rollout_comes_back_as_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, set_home,
) -> None:
    set_home(tmp_path)
    monkeypatch.setattr(app, "_readers", [CodexLogReader()])
    monkeypatch.setattr(app, "_live_scans", {})
    app._history_cache.clear()
    rollout = tmp_path / ".codex" / "sessions" / "2026" / "11" / "29" / "rollout-2026-11-29-0199a.jsonl"
    _write_jsonl(rollout, [
        {"timestamp": "2026-11-29T01:00:00Z", "type": "session_meta", "payload": {"id": "0199a", "cwd": "/tmp/demo"}},
        {"timestamp": "2026-11-29T01:00:01Z", "type": "event_msg",
         "payload": {"type": "user_message", "message": "Explain the diff"}},
        {"timestamp": "2026-11-29T01:00:09Z", "type": "event_msg",
         "payload": {"type": "task_complete", "turn_id": "u", "last_agent_message": "It renames `foo`."}},
    ])
    # Registered under the rollout's real id, while its events carry the
    # file stem: the resolved file is this session's own and is taken whole.
    app._live_scans[(str(tmp_path), "0199a")] = {
        "vendor": "codex", "session_id": "0199a", "session_file": str(rollout),
        "panes": {"pane-x"},
    }
    reply = (await _call(pane_id="pane-x"))["payload"]
    assert reply["ok"] is True
    assert [(t["prompt"], t["reply"]) for t in reply["turns"]] == [("Explain the diff", "It renames `foo`.")]



class _Terms:
    """Stands in for the app's TerminalService: which panes still run a PTY."""

    def __init__(self, live: set[str]) -> None:
        self.live = live

    def live_session_ids_for_pane(self, pane_id: str) -> list[str]:
        return ["tid"] if pane_id in self.live else []


async def test_a_window_reload_keeps_the_session_of_a_pane_whose_cli_still_runs(
    reader: _Reader, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Reload: the old window unregisters its panes (forget_pane_activity),
    # then the rebuilt pane reattaches to the live PTY under a new id —
    # there is no terminal.create to track the session again.
    reader.events = [_ev("turn_complete", "still here")]
    _bind(tmp_path, "pane-old", "sess-1")
    monkeypatch.setattr(app, "_TERMINALS", _Terms({"pane-old"}))
    agent_messaging._reset_for_test()
    try:
        app.forget_pane_live_sessions("pane-old")
        assert app._live_scans, "a pane whose CLI still runs keeps its session"
        agent_messaging.add_aliases("pane-new", ["pane-old"], str(tmp_path))
        reply = (await _call(pane_id="pane-new"))["payload"]
        assert [t["reply"] for t in reply["turns"]] == ["still here"]
        # Turn Stats and the pane's tally find it by the new id too.
        assert (await app.scan_session_turns(pane_id="pane-new"))["ok"] is True
        assert app.pane_token_total("pane-new") is not None
    finally:
        agent_messaging._reset_for_test()


async def test_a_second_reload_still_finds_the_session_of_a_pane_whose_cli_still_runs(
    reader: _Reader, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Each reload unregisters the pane before the rebuilt one declares the id
    # it had last: A→B, then B is unregistered and C declares only B. The
    # PTY, its session and its hooks still go by A.
    reader.events = [_ev("turn_complete", "still here")]
    _bind(tmp_path, "pane-a", "sess-1")
    monkeypatch.setattr(app, "_TERMINALS", _Terms({"pane-a"}))
    ws = str(tmp_path)
    agent_messaging._reset_for_test()
    try:
        agent_messaging.register("pane-a", "a", ws, "claude")
        agent_messaging.unregister("pane-a")
        agent_messaging.register("pane-b", "b", ws, "claude")
        agent_messaging.add_aliases("pane-b", ["pane-a"], ws)
        agent_messaging.unregister("pane-b")
        app.forget_pane_live_sessions("pane-b")
        agent_messaging.register("pane-c", "c", ws, "claude")
        agent_messaging.add_aliases("pane-c", ["pane-b"], ws)
        assert agent_messaging.resolve_alias("pane-a") == "pane-c"
        reply = (await _call(pane_id="pane-c"))["payload"]
        assert [t["reply"] for t in reply["turns"]] == ["still here"]
    finally:
        agent_messaging._reset_for_test()


async def test_the_session_is_released_once_the_pty_has_ended(
    reader: _Reader, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _bind(tmp_path, "pane-a", "sess-1")
    monkeypatch.setattr(app, "_TERMINALS", _Terms(set()))
    app.forget_pane_live_sessions("pane-a")
    assert app._live_scans == {}
    assert (await _call(pane_id="pane-a"))["payload"] == {"ok": False, "error": "no-session"}


async def test_a_pty_exit_releases_the_claim_after_the_grace_period(
    reader: _Reader, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _bind(tmp_path, "pane-a", "sess-1")
    monkeypatch.setattr(app, "_TERMINALS", _Terms(set()))
    monkeypatch.setattr(app, "_UNREGISTER_GRACE_SEC", 0.0)
    monkeypatch.setattr(app.attribution, "unregister_pane", lambda _pane_id: None)
    app._schedule_pane_unregister("pane-a")
    import asyncio
    await asyncio.sleep(0.01)
    assert app._live_scans == {}


async def test_a_sign_in_pane_rebuilt_under_a_new_id_is_still_refused(
    reader: _Reader, tmp_path: Path,
) -> None:
    reader.events = [_ev("turn_complete", "token: hunter2")]
    _bind(tmp_path, "pane-old", "sess-1")
    login_panes.note("pane-old", {"login_pane": True})
    agent_messaging._reset_for_test()
    try:
        agent_messaging.add_aliases("pane-new", ["pane-old"], str(tmp_path))
        assert (await _call(pane_id="pane-new"))["payload"] == {"ok": False, "error": "login-pane"}
    finally:
        agent_messaging._reset_for_test()
    assert reader.threads == []


@pytest.mark.parametrize("recorded, shown", [("sess-1", "sess-1"), ("sess-2", "sess-2"), ("", "sess-2"), ("gone", "sess-2")])
async def test_a_pane_that_went_on_in_a_copy_shows_the_conversation_it_is_on(
    reader: _Reader, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recorded: str, shown: str,
) -> None:
    logs = {sid: _bind(tmp_path, "pane-a", sid) for sid in ("sess-1", "sess-2")}
    _bind(tmp_path, "pane-b", "sess-3")
    monkeypatch.setattr(app, "project_store", SimpleNamespace(peek=lambda _ws: SimpleNamespace(
        panes=[SimpleNamespace(pane_id="pane-b", session_id="sess-3"),
               SimpleNamespace(pane_id="pane-a", session_id=recorded)])))
    read: list[Path] = []
    real = reader.parse_activity
    monkeypatch.setattr(reader, "parse_activity", lambda path, seen: read.append(Path(path)) or real(path, seen))
    reader.events = [_ev("turn_complete", "a reply")]
    assert (await _call(pane_id="pane-a"))["payload"]["ok"] is True
    assert read == [logs[shown]]
    # What another CLI is handed when the pane changes to it.
    assert cli_handoff._session_path("pane-a") == str(logs[shown])
