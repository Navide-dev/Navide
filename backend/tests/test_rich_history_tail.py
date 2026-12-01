"""rich.history reads a Claude transcript back from its end.

Read whole, a 703 MB transcript took 40-60 s on every switch to Formatted
(2026-12-01), on the worker the token live scans share. A reader whose
parse_activity takes a byte ``span`` is now read in windows growing back from
the end, only as far as a page needs. Pinned here: the pages, walked back to
the head, are exactly the whole-log fold (same turns, order, steps, cut
replies), seams included, at any window size; a turn's index is the byte
offset of the line that opened it; a full reply is found by that offset or by
identity; and the newest page never reads the head of a long log.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, login_panes
from agent_team_backend.cli_vendors.claude import ClaudeLogReader


class _WholeLog(ClaudeLogReader):
    """Claude's reader without spans: the whole-log fold, as before."""

    activity_spans = False


def _user(text: Any, ts: str) -> dict:
    return {"type": "user", "timestamp": ts, "message": {"content": text}}


def _say(text: str, ts: str, stop: str = "end_turn") -> dict:
    return {"type": "assistant", "timestamp": ts,
            "message": {"stop_reason": stop, "content": [{"type": "text", "text": text}]}}


def _tool(n: int, ts: str) -> list[dict]:
    call = {"type": "assistant", "timestamp": ts, "message": {"stop_reason": "tool_use", "content": [
        {"type": "tool_use", "id": f"t{n}", "name": "Bash", "input": {"command": f"echo {n}"}}]}}
    result = _user([{"type": "tool_result", "tool_use_id": f"t{n}", "content": f"out {n} " + "o" * 300}], ts)
    return [call, result]


def _transcript(path: Path, turns: int) -> None:
    recs: list[dict] = [
        {"type": "summary", "summary": "earlier work"},
        _say("a reply with no prompt before it", "2026-12-01T00:00:00Z"),
    ]
    for n in range(turns):
        ts = f"2026-12-01T01:{n // 60:02d}:{n % 60:02d}Z"
        recs.append(_user(f"prompt {n}", ts))
        for k in range(n % 4):
            recs += _tool(n * 10 + k, ts)
        reply = "x" * (app._HISTORY_REPLY_MAX_CHARS + 7) if n == 5 else f"reply {n}"
        recs.append(_say(reply, ts))
        if n == 7:
            recs.append(_say(reply, ts))  # the same turn end written twice
        if n == 9:
            recs += _tool(999, ts)  # steps after a finished turn: a turn of their own
            recs.append(_say("background done", ts))
    recs.append(_user("still running", "2026-12-01T02:00:00Z"))
    recs += _tool(4242, "2026-12-01T02:00:01Z")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")


@pytest.fixture()
def log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "projects" / "-tmp-demo" / "sess-1.jsonl"
    _transcript(path, 40)
    monkeypatch.setattr(app, "_live_scans", {(str(tmp_path), "sess-1"): {
        "vendor": "claude", "session_id": "sess-1", "session_file": str(path), "panes": {"pane-c"},
    }})
    app._history_cache.clear()
    login_panes._reset_for_test()
    return path


def _use(monkeypatch: pytest.MonkeyPatch, reader: ClaudeLogReader) -> None:
    monkeypatch.setattr(app, "_readers", [reader])
    app._history_cache.clear()


def _bare(turn: dict) -> dict:
    return {k: v for k, v in turn.items() if k != "index"}


async def _walk_to_head(limit: int) -> list[list[dict]]:
    pages = []
    reply = await app.scan_session_history(pane_id="pane-c", limit=limit)
    pages.append(reply)
    while reply["has_older"]:
        reply = await app.scan_session_history(pane_id="pane-c", limit=limit, before=reply["start"])
        pages.append(reply)
    return pages


@pytest.mark.parametrize("window", [64, 700, 5000, 1 << 20])
@pytest.mark.parametrize("limit", [1, 3, 50])
async def test_pages_back_to_the_head_are_the_whole_log_fold(
    log: Path, monkeypatch: pytest.MonkeyPatch, window: int, limit: int,
) -> None:
    _use(monkeypatch, _WholeLog())
    whole = await app.scan_session_history(pane_id="pane-c", limit=app._HISTORY_PAGE_MAX)
    assert not whole["has_older"]
    expected = [_bare(t) for t in whole["turns"]]
    assert any(t.get("truncated") for t in expected) and any(t.get("steps") for t in expected)
    assert expected[0]["prompt"] == "" and expected[-1]["prompt"] == "still running"

    monkeypatch.setattr(app, "_HISTORY_TAIL_BYTES", window)
    _use(monkeypatch, ClaudeLogReader())
    pages = await _walk_to_head(limit)
    got = [_bare(t) for page in reversed(pages) for t in page["turns"]]
    assert got == expected
    assert all(len(p["turns"]) == limit for p in pages[:-1])
    indexes = [t["index"] for page in reversed(pages) for t in page["turns"]]
    assert indexes == sorted(set(indexes))


async def test_a_turn_is_indexed_by_the_line_that_opened_it(log: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, ClaudeLogReader())
    data = log.read_bytes()
    for turn in (await app.scan_session_history(pane_id="pane-c", limit=10))["turns"]:
        at = turn["index"]
        assert at == 0 or data[at - 1:at] == b"\n"
        line = json.loads(data[at:data.index(b"\n", at)])
        if turn["prompt"]:
            assert line["message"]["content"] == turn["prompt"]


async def test_the_newest_page_reads_only_the_end_of_a_long_log(
    log: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _transcript(log, 2000)
    reader = ClaudeLogReader()
    spans: list[tuple[int, int]] = []
    real = reader.parse_activity

    def spy(path: Path, seen: set[str], *, span: tuple[int, int] | None = None) -> list:
        spans.append(span)
        return real(path, seen, span=span)

    monkeypatch.setattr(reader, "parse_activity", spy)
    monkeypatch.setattr(app, "_HISTORY_TAIL_BYTES", 4096)
    _use(monkeypatch, reader)
    reply = await app.scan_session_history(pane_id="pane-c", limit=5)
    assert [t["prompt"] for t in reply["turns"]][-1] == "still running"
    size = log.stat().st_size
    assert spans and all(s is not None for s in spans)
    assert size - min(s[0] for s in spans) < size // 10


async def test_a_full_reply_is_found_by_its_offset_or_its_identity(
    log: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app, "_HISTORY_TAIL_BYTES", 300)
    _use(monkeypatch, ClaudeLogReader())
    pages = await _walk_to_head(50)
    cut = next(t for p in pages for t in p["turns"] if t.get("truncated"))
    whole = "x" * (app._HISTORY_REPLY_MAX_CHARS + 7)

    async def full(**kw: Any) -> dict:
        return await app.scan_session_history(pane_id="pane-c", full=True, **kw)

    assert await full(index=cut["index"], prompt=cut["prompt"]) == {
        "ok": True, "pane_id": "pane-c", "session_id": "sess-1", "index": cut["index"], "reply": whole,
    }
    # An offset that is no turn of that identity (or no line start) falls back to it.
    for stale in (0, cut["index"] + 1):
        reply = await full(index=stale, started_at=cut["started_at"], prompt=cut["prompt"])
        assert (reply["index"], reply["reply"]) == (cut["index"], whole)
    assert await full(index=cut["index"] + 1) == {"ok": False, "error": "turn-missing"}
    assert await full(started_at="2020-01-01T00:00:00Z") == {"ok": False, "error": "turn-missing"}


async def test_reads_never_wait_on_the_token_live_scans(log: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    _use(monkeypatch, ClaudeLogReader())
    release = threading.Event()
    busy = app._live_scan_pool.submit(release.wait, 10)
    try:
        reply = await app.scan_session_history(pane_id="pane-c")
        assert reply["ok"] is True
    finally:
        release.set()
        busy.result()
