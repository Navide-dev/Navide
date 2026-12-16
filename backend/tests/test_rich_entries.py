"""Formatted-view steps (ActivityEvent.entries): what the Claude and Codex
readers record between a turn's prompt and its final reply, and how a log
read back folds them into turns (app._fold_history)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from agent_team_backend import app
from agent_team_backend import osplat
from agent_team_backend.cli_vendors.claude import ClaudeLogReader
from agent_team_backend.cli_vendors.codex import CodexLogReader
from agent_team_backend.log_readers.base import (
    ENTRY_OUTPUT_MAX_CHARS,
    tool_call_entry,
    tool_result_entry,
)


def _write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def _claude_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, records: list[dict]) -> tuple[ClaudeLogReader, Path]:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "projects" / "-tmp-demo" / "abc.jsonl"
    _write_jsonl(path, records)
    return ClaudeLogReader(), path


CLAUDE_TURN = [
    {"type": "user", "timestamp": "t1", "message": {"content": "Fix " + "x" * 600}},
    {"type": "assistant", "timestamp": "t2", "message": {"stop_reason": "tool_use", "content": [
        {"type": "thinking", "thinking": "hmm"},
        {"type": "text", "text": "Let me look."},
        {"type": "tool_use", "id": "tu1", "name": "Bash", "input": {"command": "ls"}},
    ]}},
    {"type": "user", "timestamp": "t3", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "tu1", "content": "a.py\nb.py"},
    ]}},
    {"type": "assistant", "timestamp": "t4", "message": {"stop_reason": "end_turn", "content": [
        {"type": "text", "text": "Two files."},
    ]}},
]


def test_claude_records_the_steps_of_a_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reader, path = _claude_session(tmp_path, monkeypatch, CLAUDE_TURN)
    events = reader.parse_activity(path, set())
    by_detail = [(e.detail, e.event_type, e.entries) for e in events]
    prompt = by_detail[0]
    assert prompt[2] == [{"kind": "prompt", "text": "Fix " + "x" * 600}]
    assert events[0].text == ("Fix " + "x" * 600)[:500]  # every other consumer still reads 500
    # Thinking is a step too, as the log keeps it.
    assert by_detail[1][2] == [
        {"kind": "thinking", "text": "hmm"},
        {"kind": "text", "text": "Let me look."},
        tool_call_entry("tu1", "Bash", {"command": "ls"}),
    ]
    assert by_detail[2][2] == [tool_result_entry("tu1", "a.py\nb.py")]
    final = [e for e in events if e.event_type == "turn_complete"]
    assert final and final[0].text == "Two files."
    assert all(not e.entries for e in events if e.detail == "assistant" and e.dedup_key == "act:4")


def test_claude_marks_attached_images_and_failed_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reader, path = _claude_session(tmp_path, monkeypatch, [
        {"type": "user", "timestamp": "t1", "message": {"content": [
            {"type": "text", "text": "What is this?"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBO"}},
        ]}},
        {"type": "user", "timestamp": "t2", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "tu9", "is_error": True, "content": [{"type": "text", "text": "boom"}]},
        ]}},
    ])
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    events = reader.parse_activity(path, set())
    image = next(e for e in events[0].entries if e["kind"] == "image")
    assert image["label"] == "[Image #1]"
    # The inline image is written to this machine's data dir, once, private.
    cached = Path(image["path"])
    assert cached.parent == tmp_path / "data" / "rich-images"
    assert cached.read_bytes() == base64.b64decode("iVBO")
    # NTFS ignores mode bits; privacy there is the user-profile ACL.
    if osplat.paths.enforces_posix_modes():
        assert cached.stat().st_mode & 0o077 == 0
    assert reader.parse_activity(path, set())[0].entries == events[0].entries
    assert events[1].entries == [{"kind": "tool_result", "id": "tu9", "output": "boom", "is_error": True}]


def test_claude_image_without_inline_data_keeps_its_label(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reader, path = _claude_session(tmp_path, monkeypatch, [
        {"type": "user", "timestamp": "t1", "message": {"content": [
            {"type": "text", "text": "What is this?"},
            {"type": "image", "source": {"type": "url", "url": "https://example.com/a.png"}},
        ]}},
    ])
    events = reader.parse_activity(path, set())
    assert {"kind": "image", "label": "[Image #1]"} in events[0].entries


def test_codex_prompt_images_point_at_local_files(tmp_path: Path, set_home, monkeypatch: pytest.MonkeyPatch) -> None:
    set_home(tmp_path)
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"\x89PNG")
    rollout = tmp_path / ".codex" / "sessions" / "2026" / "11" / "29" / "rollout-img.jsonl"
    _write_jsonl(rollout, [
        {"timestamp": "t0", "type": "event_msg", "payload": {
            "type": "user_message", "message": "Look", "local_images": [str(shot)],
            "images": ["data:image/png;base64,iVBO"]}},
        {"timestamp": "t1", "type": "event_msg", "payload": {"type": "item_completed", "item": {
            "type": "UserMessage", "content": [
                {"type": "text", "text": "And this"}, {"type": "local_image", "path": str(shot)}]}}},
    ])
    events = CodexLogReader().parse_activity(rollout, set())
    images = [[s for s in e.entries if s["kind"] == "image"] for e in events if e.detail == "user_message"]
    assert [i["label"] for i in images[0]] == ["[Image #1]", "[Image #2]"]
    assert images[0][0]["path"] == str(shot)
    assert Path(images[0][1]["path"]).parent == tmp_path / "data" / "rich-images"
    assert images[1] == [{"kind": "image", "label": "[Image #1]", "path": str(shot)}]


def test_rich_image_reads_only_a_path_a_reader_named(tmp_path: Path) -> None:
    from agent_team_backend import rich_images
    from agent_team_backend.log_readers.base import image_entry

    named = tmp_path / "a.png"
    named.write_bytes(b"\x89PNG")
    other = tmp_path / "b.png"
    other.write_bytes(b"\x89PNG")
    image_entry("[Image #1]", str(named))
    assert rich_images.read(str(named)) == {"ok": True, "data_url": "data:image/png;base64," + base64.b64encode(b"\x89PNG").decode()}
    assert rich_images.read(str(other)) == {"ok": False, "error": "unknown-image"}
    secret = tmp_path / "id_rsa"
    secret.write_text("x", encoding="utf-8")
    image_entry("[Image #2]", str(secret))
    assert rich_images.read(str(secret)) == {"ok": False, "error": "not-an-image"}


def test_a_long_tool_output_is_cut_and_marked() -> None:
    entry = tool_result_entry("t", "y" * (ENTRY_OUTPUT_MAX_CHARS + 10))
    assert len(entry["output"]) == ENTRY_OUTPUT_MAX_CHARS and entry["truncated"] is True


def test_codex_records_tool_calls_their_output_and_mid_turn_words(tmp_path: Path, set_home) -> None:
    set_home(tmp_path)
    rollout = tmp_path / ".codex" / "sessions" / "2026" / "11" / "29" / "rollout-x.jsonl"
    _write_jsonl(rollout, [
        {"timestamp": "t0", "type": "event_msg", "payload": {"type": "user_message", "message": "Run the tests"}},
        {"timestamp": "t1", "type": "event_msg", "payload": {"type": "agent_message", "message": "Running them now."}},
        {"timestamp": "t2", "type": "response_item", "payload": {
            "type": "function_call", "name": "shell", "call_id": "c1",
            "arguments": json.dumps({"command": ["pytest", "-q"]})}},
        {"timestamp": "t3", "type": "response_item", "payload": {
            "type": "function_call_output", "call_id": "c1", "output": json.dumps({"output": "3 passed"})}},
        {"timestamp": "t4", "type": "event_msg", "payload": {"type": "agent_message", "message": "All green."}},
        {"timestamp": "t5", "type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "All green."}},
    ])
    events = CodexLogReader().parse_activity(rollout, set())
    steps = [s for e in events for s in e.entries]
    assert steps == [
        {"kind": "prompt", "text": "Run the tests"},
        {"kind": "text", "text": "Running them now."},
        tool_call_entry("c1", "shell", {"command": ["pytest", "-q"]}),
        tool_result_entry("c1", "3 passed"),
        {"kind": "text", "text": "All green."},
    ]
    turns = app._fold_history(events)
    assert len(turns) == 1
    turn = turns[0]
    assert (turn["prompt"], turn["reply"]) == ("Run the tests", "All green.")
    # The last agent_message is the reply itself, not shown twice.
    assert [s["kind"] for s in turn["steps"]] == ["text", "tool_call", "tool_result"]


@pytest.mark.parametrize("output, is_error", [
    (json.dumps({"output": "zsh: command not found: foo", "metadata": {"exit_code": 127}}), True),
    ({"output": "boom", "metadata": {"exit_code": 1}}, True),
    (json.dumps({"output": "ok", "metadata": {"exit_code": 0}}), False),
    (json.dumps({"output": "no metadata"}), False),
])
def test_codex_marks_a_non_zero_exit_as_an_error(output, is_error) -> None:
    from agent_team_backend.cli_vendors.codex import _tool_item_entry

    entry = _tool_item_entry({"type": "function_call_output", "call_id": "c1", "output": output})
    assert entry is not None and entry["kind"] == "tool_result"
    assert entry.get("is_error", False) is is_error


def test_the_fold_keeps_a_turns_latest_steps_within_its_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend.log_readers.base import ActivityEvent

    monkeypatch.setattr(app, "_HISTORY_STEPS_MAX_CHARS", 100)
    def ev(event_type: str, text: str = "", detail: str = "", entries: list | None = None) -> ActivityEvent:
        return ActivityEvent(vendor="x", event_type=event_type, cwd="", session_id="s", file_path="",
                             dedup_key="", detail=detail, text=text, entries=entries or [])
    events = [ev("agent_active", "go", "user")] + [
        ev("agent_active", detail="assistant", entries=[{"kind": "text", "text": f"{n}" * 40}]) for n in range(5)
    ] + [ev("turn_complete", "done")]
    turn = app._fold_history(events)[0]
    assert [s["text"][0] for s in turn["steps"]] == ["3", "4"]
    assert turn["steps_dropped"] == 3


def _cached(tmp_path: Path, n: int, size: int, age: float) -> Path:
    """One image in the cache, last used ``age`` seconds ago."""
    import os
    import time

    folder = tmp_path / "data" / "rich-images"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{n:064x}.png"
    path.write_bytes(b"x" * size)
    when = time.time() - age
    os.utime(path, (when, when))
    return path


def test_rich_image_cache_drops_the_least_recently_used_past_its_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import rich_images

    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    old, mid, new = (_cached(tmp_path, n, 100, age) for n, age in ((1, 300), (2, 200), (3, 100)))
    # Reading an image counts as using it: the oldest one is now the newest.
    rich_images.remember(str(old))
    assert rich_images.read(str(old))["ok"] is True
    assert rich_images.prune(max_bytes=200) == 100
    assert old.exists() and new.exists() and not mid.exists()


def test_rich_image_cache_stays_under_its_cap_as_images_are_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import rich_images

    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(rich_images, "CACHE_MAX_BYTES", 250)
    stale = _cached(tmp_path, 9, 200, 1000)
    path = Path(rich_images.store_inline("image/png", base64.b64encode(b"y" * 100).decode()))
    assert path.exists() and not stale.exists()


def test_a_pruned_image_reads_as_missing_so_the_view_shows_its_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import rich_images
    from agent_team_backend.log_readers.base import image_entry

    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    entry = image_entry("[Image #1]", rich_images.store_inline("image/png", "iVBO"))
    assert rich_images.read(entry["path"])["ok"] is True
    rich_images.prune(max_bytes=0)
    assert rich_images.read(entry["path"]) == {"ok": False, "error": "file-missing"}


def test_rich_image_prune_clears_a_temp_file_a_killed_write_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import rich_images

    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    # A rename keeps the mtime: one temp file two hours old, one seconds old.
    left, fresh = (p.rename(p.with_suffix(".1.tmp")) for p in (_cached(tmp_path, 1, 10, 7200), _cached(tmp_path, 2, 10, 5)))
    rich_images.prune()
    assert not left.exists() and fresh.exists()


def test_rich_image_prune_without_a_cache_is_a_no_op(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend import rich_images

    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "nothing"))
    assert rich_images.prune() == 0
