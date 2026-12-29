"""read_jsonl_tail: the byte-offset resume shared by every JSONL reader."""

from __future__ import annotations

import json
from pathlib import Path

from agent_team_backend.log_readers.base import read_jsonl_tail


def _write(path: Path, records: list[dict]) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def test_replacement_on_a_reused_inode_restarts_from_zero(tmp_path: Path) -> None:
    # Linux hands a freed inode number to the next file created in its place,
    # so a replacement no shorter than the offset used to pass the identity
    # and shrink checks and be read from the stale offset.
    log = tmp_path / "session.jsonl"
    _write(log, [{"n": 1}, {"n": 2}])
    _, checkpoint, _ = read_jsonl_tail(log, {})

    _write(log, [{"n": 10, "pad": "x" * 40}, {"n": 11}])
    stat = log.stat()
    same_inode = {**checkpoint, "identity": f"{stat.st_dev}:{stat.st_ino}"}
    records, after, rotated = read_jsonl_tail(log, same_inode)

    assert rotated is True
    assert [rec["n"] for _end, rec in records] == [10, 11]
    # The new generation is now the tracked one: nothing is credited twice.
    assert read_jsonl_tail(log, after)[0] == []


def test_a_checkpoint_without_an_anchor_resumes_as_before(tmp_path: Path) -> None:
    # Persisted before the anchor existed: trusted on identity and size alone,
    # so an upgrade does not re-read every tracked log.
    log = tmp_path / "session.jsonl"
    _write(log, [{"n": 1}])
    _, checkpoint, _ = read_jsonl_tail(log, {})
    del checkpoint["anchor"]
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"n": 2}) + "\n")

    records, after, rotated = read_jsonl_tail(log, checkpoint)

    assert rotated is False
    assert [rec["n"] for _end, rec in records] == [2]
    assert after["anchor"]


# ── the disk gets another device number (macOS at boot) ─────────────────────


def _other_device(checkpoint: dict) -> dict:
    """The checkpoint as it would read had the disk had another number then."""
    dev, ino = checkpoint["identity"].split(":")
    return {**checkpoint, "identity": f"{int(dev) + 1}:{ino}"}


def test_the_same_file_under_another_device_number_is_read_on(tmp_path: Path) -> None:
    log = tmp_path / "session.jsonl"
    _write(log, [{"n": 1}, {"n": 2}])
    before = _other_device(read_jsonl_tail(log, {})[1])

    records, after, rotated = read_jsonl_tail(log, before)
    assert (records, rotated) == ([], False)
    # Unchanged, so whatever is keyed on it (event dedup) still matches.
    assert after["identity"] == before["identity"]

    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"n": 3}) + "\n")
    records, _after, rotated = read_jsonl_tail(log, after)
    assert rotated is False
    assert [rec["n"] for _end, rec in records] == [3]


def test_another_file_under_another_device_number_starts_over(tmp_path: Path) -> None:
    log = tmp_path / "session.jsonl"
    _write(log, [{"n": 1}, {"n": 2}])
    before = _other_device(read_jsonl_tail(log, {})[1])

    # Same path and inode number, other content, long enough to hold the offset.
    _write(log, [{"n": 10, "pad": "x" * 40}, {"n": 11}])
    records, after, rotated = read_jsonl_tail(log, before)
    assert rotated is True
    assert [rec["n"] for _end, rec in records] == [10, 11]
    stat = log.stat()
    assert after["identity"] == f"{stat.st_dev}:{stat.st_ino}"

    # Another inode: a new file, whatever it holds.
    dev, ino = before["identity"].split(":")
    _records, _after, rotated = read_jsonl_tail(log, {**after, "identity": f"{dev}:{int(ino) + 1}"})
    assert rotated is True


def test_a_truncated_file_under_another_device_number_starts_over(tmp_path: Path) -> None:
    log = tmp_path / "session.jsonl"
    _write(log, [{"n": 1}, {"n": 2}, {"n": 3}])
    before = _other_device(read_jsonl_tail(log, {})[1])
    _write(log, [{"n": 1}])
    records, _after, rotated = read_jsonl_tail(log, before)
    assert rotated is True
    assert [rec["n"] for _end, rec in records] == [1]


def test_without_an_anchor_another_device_number_needs_a_line_end(tmp_path: Path) -> None:
    log = tmp_path / "session.jsonl"
    _write(log, [{"n": 1}, {"n": 2}])
    before = _other_device(read_jsonl_tail(log, {})[1])
    del before["anchor"]
    assert read_jsonl_tail(log, before)[2] is False
    assert read_jsonl_tail(log, {**before, "offset": before["offset"] - 3})[2] is True
