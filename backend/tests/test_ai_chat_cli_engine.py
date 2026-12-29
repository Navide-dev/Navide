"""Tests for ai_chat_cli_engine — run_cli_text without a real CLI."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from agent_team_backend import ai_chat_cli_engine as eng


# ── Fakes ─────────────────────────────────────────────────────────────────────

class FakeTextProc:
    def __init__(self, stdout: bytes = b"", stderr: bytes = b"", returncode: int = 0) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode
        self.killed = False

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout, self._stderr

    def kill(self) -> None:
        self.killed = True


def _spawner(monkeypatch: pytest.MonkeyPatch, procs: list[Any]) -> list[list[str]]:
    """Patch subprocess creation; returns the list of captured argv lists."""
    calls: list[list[str]] = []
    queue = list(procs)

    async def fake_exec(*args: str, **kwargs: Any) -> Any:
        calls.append(list(args))
        return queue.pop(0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    return calls


@pytest.fixture(autouse=True)
def _fake_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eng, "resolve_cli_binary", lambda engine="claude": "/fake/claude")


@pytest.fixture(autouse=True)
def killpg_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, bool]]:
    """Never let _terminate_proc_tree touch real process groups in tests.

    The product goes through `osplat.process_tree` (`os.getpgid`/`os.killpg`
    do not exist on Windows). group_of raises by default (→ per-proc
    terminate()/kill() fallback); kill_group records instead of signalling.
    Tests that want the kill_group path override group_of and read the
    recorded (pgid, force) calls.
    """
    calls: list[tuple[int, bool]] = []

    def fake_group_of(pid: int) -> int:
        raise ProcessLookupError(pid)

    monkeypatch.setattr(eng.osplat.process_tree, "group_of", fake_group_of)
    monkeypatch.setattr(
        eng.osplat.process_tree,
        "kill_group",
        lambda pgid, *, force: calls.append((pgid, force)),
    )
    return calls


# ── run_cli_text ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_run_cli_text_returns_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _spawner(monkeypatch, [FakeTextProc(stdout=b"plain answer\n")])

    result = await eng.run_cli_text("question", system_prompt="sys")

    assert result == "plain answer"
    args = calls[0]
    assert args[args.index("-p") + 1] == "question"
    assert "--output-format" in args and "text" in args
    assert "--append-system-prompt" in args and "sys" in args


@pytest.mark.asyncio
async def test_run_cli_text_starts_a_windows_shim_through_cmd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The editor's rewrite/complete path: the binary it resolves on Windows
    is npm's `claude.cmd`, which CreateProcess refuses to start."""
    from agent_team_backend.osplat import _windows

    monkeypatch.setattr(eng.osplat, "paths", _windows.paths)
    monkeypatch.setattr(eng, "resolve_cli_binary", lambda engine="claude": r"C:\npm\claude.cmd")
    said = [
        {"type": "user", "isReplay": True, "message": {"role": "user", "content": "question"}},
        {"type": "result", "is_error": False, "result": "plain answer"},
    ]
    proc = FakeTextProc(stdout="\n".join(json.dumps(one) for one in said).encode())
    given: list[bytes] = []

    async def communicate(text: bytes) -> tuple[bytes, bytes]:
        given.append(text)
        return proc._stdout, b""

    proc.communicate = communicate  # type: ignore[method-assign]
    calls = _spawner(monkeypatch, [proc])

    assert await eng.run_cli_text("question") == "plain answer"
    assert calls[0][:4] == ["cmd.exe", "/d", "/c", r"C:\npm\claude.cmd"]
    # Not on the command line: cmd.exe would read it.
    assert "question" not in calls[0] and json.loads(given[0])["message"]["content"] == "question"


@pytest.mark.asyncio
async def test_run_cli_text_raises_on_nonzero_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    _spawner(monkeypatch, [FakeTextProc(stderr=b"broken pipes", returncode=2)])

    with pytest.raises(RuntimeError, match="broken pipes"):
        await eng.run_cli_text("question")


@pytest.mark.asyncio
async def test_an_empty_answer_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """On macOS and Linux too, where a review that said nothing looked like a clean one."""
    from agent_team_backend.osplat import _darwin

    monkeypatch.setattr(eng.osplat, "paths", _darwin.paths)
    monkeypatch.setattr(eng.review_project, "_language", lambda: "zh-TW")
    _spawner(monkeypatch, [FakeTextProc(stdout=b" \n"), FakeTextProc(stdout=b"")])

    with pytest.raises(eng.review_project.NoAnswer, match="^AI 沒有回答，這次沒有改寫。請再試一次。$"):
        await eng.run_cli_text("question")
    with pytest.raises(eng.review_project.NoAnswer, match="^AI 沒有回答，這次沒有審查。請再試一次。$"):
        await eng.run_cli_text("question", refused=[])


@pytest.mark.asyncio
async def test_run_cli_text_raises_when_binary_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eng, "resolve_cli_binary", lambda engine="claude": "")

    with pytest.raises(RuntimeError, match="not found"):
        await eng.run_cli_text("question")
