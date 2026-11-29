"""Formatted-view steps (ActivityEvent.entries) from the aider, antigravity,
muse and pi readers: tool calls and results, mid-turn words, images. Every
record is built here at run time in the shape each reader's notes give."""

from __future__ import annotations

import base64
import json
import sqlite3
from pathlib import Path

import pytest

from agent_team_backend.cli_vendors.aider import AiderLogReader
from agent_team_backend.cli_vendors.antigravity import AntigravityLogReader
from agent_team_backend.cli_vendors.muse import MuseLogReader
from agent_team_backend.cli_vendors.pi import PiLogReader
from agent_team_backend.log_readers.base import tool_call_entry, tool_result_entry

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


@pytest.fixture(autouse=True)
def _image_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))


def _write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def _cached_png(entry: dict) -> None:
    assert entry["kind"] == "image"
    assert Path(entry["path"]).read_bytes() == _PNG


# ── pi ──────────────────────────────────────────────────────────────────────

def _pi_message(eid: str, message: dict) -> dict:
    return {"type": "message", "id": eid, "parentId": None,
            "timestamp": "2026-07-27T10:00:01.000Z", "message": message}


def test_pi_records_tool_calls_results_words_and_images(tmp_path: Path) -> None:
    path = tmp_path / "--tmp-demo--" / "2026-07-27T10-00-00-000Z_s1.jsonl"
    png = base64.b64encode(_PNG).decode()
    _write_jsonl(path, [
        {"type": "session", "version": 3, "id": "s1", "cwd": "/tmp/demo"},
        _pi_message("a1", {"role": "user", "content": [
            {"type": "text", "text": "What is in this?"},
            {"type": "image", "data": png, "mimeType": "image/png"},
        ]}),
        _pi_message("a2", {"role": "assistant", "stopReason": "toolUse", "content": [
            {"type": "thinking", "thinking": "hmm"},
            {"type": "text", "text": "Let me look."},
            {"type": "toolCall", "id": "c1", "name": "bash", "arguments": {"command": "ls"}},
        ]}),
        _pi_message("a3", {"role": "toolResult", "toolCallId": "c1", "toolName": "bash",
                           "content": [{"type": "text", "text": "ls: denied"}], "isError": True}),
        _pi_message("a4", {"role": "assistant", "stopReason": "stop", "content": [
            {"type": "text", "text": "Done."},
        ]}),
    ])
    events = PiLogReader().parse_activity(path, set())
    by_detail = {e.detail: e.entries for e in events if e.event_type == "agent_active" and e.entries}

    prompt, image = by_detail["user"]
    assert prompt == {"kind": "prompt", "text": "What is in this?"}
    assert image["label"] == "[Image #1]"
    _cached_png(image)
    assert events[1].entries == [
        {"kind": "text", "text": "Let me look."},
        tool_call_entry("c1", "bash", {"command": "ls"}),
    ]
    assert by_detail["toolResult"] == [tool_result_entry("c1", "ls: denied", is_error=True)]
    # The reply that ends the turn is the turn's text, not a step.
    assert events[3].detail == "assistant" and events[3].entries == []


# ── muse ────────────────────────────────────────────────────────────────────

def _muse(seq: int, payload_type: str, payload: dict) -> dict:
    return {"schema_version": 1, "id": f"env-{seq}", "stream": {"kind": "session", "id": "m1"},
            "sequence": seq, "recorded_at": 1786491820000000 + seq, "record_type": "event",
            "payload_type": payload_type, "payload": payload}


def _muse_run(seq: int, event: dict) -> dict:
    return _muse(seq, "runtime.session", {"kind": "run", "run_id": "r1", "event": event})


def _muse_effect_end(seq: int, call_id: str, outcome: dict) -> dict:
    return _muse(seq, "tool_batch.effect.terminal", {"kind": "tool_batch_effect", "run_id": "r1", "record": {
        "kind": "terminal", "call_id": call_id, "outcome": outcome}})


def test_muse_records_tool_calls_results_words_and_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    path = tmp_path / "share" / "muse" / "sessions" / "2026" / "08" / "12" / "m1" / "session.jsonl"
    _write_jsonl(path, [
        _muse(1, "runtime.session.metadata", {"kind": "metadata", "record": {"workspace_root": "/tmp/demo"}}),
        _muse_run(2, {"kind": "assistant_message_committed", "text": "Reading both."}),
        _muse_run(3, {"kind": "assistant_tool_calls_committed", "tool_calls": [
            {"id": "i1", "call_id": "c1", "name": "read_file", "args": '{"path": "a.png"}'},
            {"id": "i2", "call_id": "c2", "name": "shell", "args": '{"cmd": "false"}'},
        ]}),
        _muse_effect_end(4, "c1", {"kind": "completed", "task_completion": {
            "kind": "terminal", "terminal": {"kind": "completed"}}}),
        _muse_effect_end(5, "c2", {"kind": "completed", "task_completion": {
            "kind": "terminal", "terminal": {"kind": "failed", "reason": "exit 1"}}}),
        _muse_run(6, {"kind": "tool_result_model_visible_content", "call_id": "c1", "content": [
            {"kind": "image", "source_tool_name": "read_file", "path": "a.png",
             "media_type": "image/png", "base64_data": base64.b64encode(_PNG).decode()},
        ]}),
        _muse_run(7, {"kind": "tool_result_batch_committed", "results": [
            {"tool_call_index": 0, "tool_call_id": "c1", "text": "[image]"},
            {"tool_call_index": 1, "tool_call_id": "c2", "text": "exit status 1"},
        ]}),
        _muse_run(8, {"kind": "assistant_message_committed", "text": "One failed."}),
        _muse_run(9, {"kind": "terminal", "terminal": "completed", "reason": None}),
    ])
    events = MuseLogReader().parse_activity(path, set())
    steps = [e.entries for e in events if e.entries]

    assert steps[0] == [{"kind": "text", "text": "Reading both."}]
    assert steps[1] == [
        tool_call_entry("c1", "read_file", {"path": "a.png"}),
        tool_call_entry("c2", "shell", {"cmd": "false"}),
    ]
    _cached_png(steps[2][0])
    assert steps[3] == [
        tool_result_entry("c1", "[image]"),
        tool_result_entry("c2", "exit status 1", is_error=True),
    ]
    # The effect records are bookkeeping, not activity of their own.
    assert [e.detail for e in events if e.event_type == "agent_active"] == [
        "assistant_message_committed", "assistant_tool_calls_committed",
        "tool_result_model_visible_content", "tool_result_batch_committed",
        "assistant_message_committed",
    ]
    assert events[-1].event_type == "turn_complete" and events[-1].text == "One failed."


# ── antigravity ─────────────────────────────────────────────────────────────

def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _field(number: int, value: bytes) -> bytes:
    return _varint((number << 3) | 2) + _varint(len(value)) + value


def _call(call_id: str, name: str, args: dict) -> bytes:
    return _field(7, _field(1, call_id.encode()) + _field(2, name.encode())
                  + _field(3, json.dumps(args).encode()))


def _ran(call_id: str, own: bytes) -> bytes:
    """A tool step: the call it answers at 5.4.1, then its own submessage."""
    return _field(5, _field(4, _field(1, call_id.encode()))) + own


def test_antigravity_records_tool_calls_results_words_and_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    reader = AntigravityLogReader()
    db = tmp_path / ".gemini" / "antigravity-cli" / "conversations" / "aa11bb22.db"
    db.parent.mkdir(parents=True)
    rows = [
        (1, 15, 3, b"", _field(20, _field(1, b"Checking.") + _call("c1", "run_command", {"CommandLine": "ls"}))),
        (2, 21, 3, b"", _ran("c1", _field(28, _field(2, b"ls") + _field(23, b"a.py\nb.py\n")))),
        (3, 15, 3, b"", _field(20, _call("c2", "view_file", {"Path": "x"})
                              + _call("c3", "call_mcp_tool", {"name": "shot"}))),
        (4, 8, 7, b"", _ran("c2", _field(31, _field(3, b"file not found")))),
        (5, 38, 3, b"", _ran("c3", _field(47, _field(1, b"ok") + _field(6, _field(1, b"image/png") + _field(2, _PNG))))),
        (6, 15, 5, b"", _field(20, _call("c4", "list_dir", {}))),
        (7, 15, 3, b"", _field(20, _field(1, b"All done."))),
    ]
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE steps (idx integer PRIMARY KEY, step_type integer, status integer, "
                "metadata blob, step_payload blob)")
    con.executemany("INSERT INTO steps VALUES (?, ?, ?, ?, ?)", rows)
    con.commit()
    con.close()

    events = reader.parse_activity(db, {"agy_idx::0"})
    steps = [e.entries for e in events]

    assert steps[0] == [{"kind": "text", "text": "Checking."},
                        tool_call_entry("c1", "run_command", {"CommandLine": "ls"})]
    assert steps[1] == [tool_result_entry("c1", "a.py\nb.py")]
    assert steps[2] == [tool_call_entry("c2", "view_file", {"Path": "x"}),
                        tool_call_entry("c3", "call_mcp_tool", {"name": "shot"})]
    assert steps[3] == [tool_result_entry("c2", "file not found", is_error=True)]
    assert steps[4][0] == tool_result_entry("c3", "ok")
    _cached_png(steps[4][1])
    # An unfinished step is read again once done; its steps wait for that.
    assert steps[5] == []
    assert events[6].event_type == "turn_complete" and steps[6] == []


# ── aider ───────────────────────────────────────────────────────────────────

def test_aider_records_the_tool_lines_its_history_carries(tmp_path: Path) -> None:
    path = tmp_path / ".aider.chat.history.md"
    path.write_text(
        "\n# aider chat started at 2026-08-01 10:00:00\n\n"
        "#### /add shot.png  \n"
        "> Added shot.png to the chat  \n\n"
        "#### /paste  \n"
        "> Added clipboard image to the chat: /tmp/clip/clipboard_image.png  \n\n"
        "#### fix it  \n\n"
        "Here is the edit.\n\n"
        "> Tokens: 1.2k sent, 80 received.  \n"
        "> Applied edit to app.py  \n"
        "> Commit 1a2b3c fix: it  \n"
        "> Run shell command? (Y)es/(N)o/(D)on't ask again [Yes]: y  \n"
        "> Running python app.py  \n"
        "> Added 3 lines of output to the chat.  \n",
        encoding="utf-8",
    )
    events = AiderLogReader().parse_activity(path, set())
    outputs = [e for e in events if e.detail == "output"]

    # One output event per batch as before; the steps ride it.
    assert len(outputs) == 1
    assert [(e.event_type, e.detail) for e in events] == [
        ("agent_active", "prompt"), ("agent_active", "output"),
        ("agent_active", "prompt"), ("agent_active", "prompt"),
        ("turn_complete", "usage"),
    ]
    steps = outputs[0].entries
    assert steps[0] == {"kind": "image", "label": "[shot.png]", "path": str(tmp_path / "shot.png")}
    assert steps[1] == {"kind": "image", "label": "[Image #1]", "path": "/tmp/clip/clipboard_image.png"}
    assert steps[2:] == [
        tool_call_entry("act:15", "edit", "app.py"),
        tool_result_entry("act:15", "Applied edit to app.py"),
        tool_call_entry("act:18", "shell", "python app.py"),
    ]


def test_muse_marks_a_failed_tool_read_in_an_earlier_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    path = tmp_path / "share" / "muse" / "sessions" / "2026" / "08" / "12" / "m1" / "session.jsonl"
    reader = MuseLogReader()
    seen: set[str] = set()
    _write_jsonl(path, [
        _muse(1, "runtime.session.metadata", {"kind": "metadata", "record": {"workspace_root": "/tmp/demo"}}),
        _muse_run(2, {"kind": "assistant_tool_calls_committed", "tool_calls": [
            {"id": "i1", "call_id": "c1", "name": "shell", "args": "{}"}]}),
        _muse_effect_end(3, "c1", {"kind": "failed"}),
    ])
    reader.parse_activity(path, seen)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(_muse_run(4, {"kind": "tool_result_batch_committed", "results": [
            {"tool_call_index": 0, "tool_call_id": "c1", "text": "boom"}]})) + "\n")

    events = reader.parse_activity(path, seen)

    assert events[0].entries == [tool_result_entry("c1", "boom", is_error=True)]
    # Answered, so it is not carried any further.
    assert not any(k.startswith("muse_failed::") for k in seen)
