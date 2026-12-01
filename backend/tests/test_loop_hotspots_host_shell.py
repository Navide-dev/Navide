"""host_shell resolves the program on PATH off the event loop.

shutil.which stats every PATH entry; under swap pressure those stats sat in
the loop's stall stacks (osplat/_posix_paths.resolve_program) on every git
and gh call. The answer is unchanged: a name nothing on PATH answers to is
still rc 127, and the resolved file is what gets started.
"""

from __future__ import annotations

import sys
import threading

import pytest

from agent_team_backend import host_shell


def _recording_resolver(monkeypatch, answer):
    threads: list[int] = []

    def resolve(name, *, path=None):
        threads.append(threading.get_ident())
        return answer(name)

    monkeypatch.setattr(host_shell.paths, "resolve_program", resolve)
    return threads


async def test_unknown_program_is_still_127_and_resolved_off_the_loop(monkeypatch) -> None:
    threads = _recording_resolver(monkeypatch, lambda name: None)
    assert await host_shell.run_allowlisted(["git", "--version"], None) == (127, b"", b"git not found")
    assert await host_shell.run_allowlisted_capped(["git", "--version"], None, max_stdout_bytes=10) == (
        127, b"", b"git not found", False,
    )
    assert len(threads) == 2 and threading.get_ident() not in threads


@pytest.mark.skipif(sys.platform == "win32", reason="runs a POSIX interpreter as the resolved program")
async def test_resolved_program_is_what_runs(monkeypatch) -> None:
    threads = _recording_resolver(monkeypatch, lambda name: sys.executable)
    seen: list[list[str]] = []
    real = host_shell.asyncio.create_subprocess_exec

    async def spawn(*argv, **kwargs):
        seen.append(list(argv))
        return await real(sys.executable, "-c", "print('ok')", **kwargs)

    monkeypatch.setattr(host_shell.asyncio, "create_subprocess_exec", spawn)
    rc, out, _ = await host_shell.run_allowlisted(["git", "--version"], None)
    assert rc == 0 and out.strip() == b"ok"
    assert seen == [[sys.executable, "--version"]]
    assert threads and threading.get_ident() not in threads
