"""A pane's output log is readable by its owner only (Windows has no such mode)."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from agent_team_backend import terminals
from agent_team_backend.terminals import TerminalService

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@posix_only
def test_a_new_log_is_owner_only_whatever_the_umask(tmp_path: Path) -> None:
    path = tmp_path / "new.log"
    before = os.umask(0)
    try:
        terminals._open_pane_log(str(path)).close()
    finally:
        os.umask(before)
    assert _mode(path) == 0o600


@posix_only
@pytest.mark.asyncio
async def test_an_existing_log_is_tightened_when_it_is_opened_again(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "old.log"
    path.parent.mkdir()
    path.parent.chmod(0o755)
    path.write_text("earlier\n", encoding="utf-8")
    path.chmod(0o644)

    async def emit(_event: object) -> None:
        return None

    service = TerminalService(emit)
    service.create(
        pane_id="p1", agent_key=None, cwd=str(tmp_path), output_log_file=str(path),
        command=[sys.executable, "-c", "import time; time.sleep(30)"],
    )
    try:
        assert _mode(path) == 0o600
        assert _mode(path.parent) == 0o755
        assert path.read_text(encoding="utf-8").startswith("earlier\n")
    finally:
        await service.kill_all(grace=0.2)


@posix_only
def test_a_mode_that_cannot_be_set_costs_no_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(_fd: int, _mode: int) -> None:
        raise PermissionError("not the owner")

    monkeypatch.setattr(os, "fchmod", refuse)
    path = tmp_path / "shared.log"
    with terminals._open_pane_log(str(path)) as fp:
        fp.write("kept\n")
    assert path.read_text(encoding="utf-8") == "kept\n"


def test_what_is_written_is_what_a_plain_append_writes(tmp_path: Path) -> None:
    """Every platform: same bytes, line ends included, and flushed per line."""
    ours, plain = tmp_path / "ours.log", tmp_path / "plain.log"
    for path in (ours, plain):
        path.write_bytes(b"earlier\n")
    text = "one\n\u4e2d\u6587\r\nlast\n"
    with terminals._open_pane_log(str(ours)) as a, open(plain, "a", encoding="utf-8", buffering=1) as b:
        a.write(text)
        b.write(text)
        assert ours.read_bytes() == plain.read_bytes()
    assert ours.read_bytes() == plain.read_bytes()
    assert ours.read_bytes().startswith(b"earlier\n")
