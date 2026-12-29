"""What a one-shot command hands to a program that is a batch file on Windows.

The Windows layout runs here on any host. What cmd.exe itself makes of the
line can only be seen on Windows.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

from agent_team_backend import ai_chat_cli_engine, git_service, host_shell, osplat
from agent_team_backend.osplat import _windows

_NPM_HEAD = (
    "@ECHO off\r\nGOTO start\r\n:find_dp0\r\nSET dp0=%~dp0\r\nEXIT /b\r\n"
    ":start\r\nSETLOCAL\r\nCALL :find_dp0\r\n"
)


class Started:
    """The processes that were started; each ends at once."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, program: str) -> None:
        self.argv: list[tuple[str, ...]] = []

        async def fake_exec(*argv: str, **_kwargs: object) -> object:
            self.argv.append(argv)
            return _Ended()

        monkeypatch.setattr(host_shell, "paths", _windows.paths)
        monkeypatch.setattr(_windows.paths, "resolve_program", lambda name, *, path=None: program)
        monkeypatch.setattr(host_shell.process_tree, "start_own_group", lambda pid: None)
        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    @property
    def lines(self) -> list[str]:
        """The command lines, as subprocess writes them on Windows."""
        return [subprocess.list2cmdline(argv) for argv in self.argv]


class _Ended:
    returncode = 0
    pid = 4_194_311  # only the stubbed process tree ever sees it

    async def communicate(self, *_a: object) -> tuple[bytes, bytes]:
        return b"", b""


@pytest.mark.asyncio
@pytest.mark.parametrize("mark", list("&|<>^()"))
async def test_an_argument_without_a_space_is_quoted_too(monkeypatch: pytest.MonkeyPatch, mark: str) -> None:
    started = Started(monkeypatch, r"C:\tools\git.cmd")
    await host_shell.run_allowlisted(["git", "add", "--", f"x{mark}y.txt"])
    assert started.lines[-1].endswith(f'git.cmd add -- "x{mark}y.txt"')


@pytest.mark.asyncio
async def test_plain_arguments_are_the_command_they_were(monkeypatch: pytest.MonkeyPatch) -> None:
    started = Started(monkeypatch, r"C:\tools\git.cmd")
    await host_shell.run_allowlisted(["git", "log", "-1", "--format=%H%x00%s", "a b"])
    assert started.lines == [r'cmd.exe /d /c C:\tools\git.cmd log -1 --format=%H%x00%s "a b"']


@pytest.mark.asyncio
async def test_a_program_that_is_no_batch_file_gets_its_arguments_as_they_are(monkeypatch: pytest.MonkeyPatch) -> None:
    started = Started(monkeypatch, r"C:\Git\git.exe")
    await host_shell.run_allowlisted(["git", "add", "--", "x&y", '%PATH% "z"\n'])
    assert started.argv == [(r"C:\Git\git.exe", "add", "--", "x&y", '%PATH% "z"\n')]
    assert started.lines[0].startswith(r"C:\Git\git.exe add -- x&y ")


@pytest.mark.asyncio
async def test_a_program_whose_name_ends_like_cmd_is_started_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    started = Started(monkeypatch, r"C:\Git\git-cmd.exe")
    rc, _, _ = await host_shell.run_allowlisted(["git", "x&y%PATH%"])
    assert rc == 0 and started.argv == [(r"C:\Git\git-cmd.exe", "x&y%PATH%")]


#: What quotes do not keep from cmd.exe.
MISREAD = ["100%PATH%.txt", 'a"b&c.txt', 'Fix "a & b"', "a\nb.txt"]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", MISREAD)
@pytest.mark.parametrize("program", ["git", "gh"])
async def test_what_cannot_arrive_whole_is_not_started(
    monkeypatch: pytest.MonkeyPatch, program: str, name: str,
) -> None:
    monkeypatch.setenv("PATH", "/bin")
    started = Started(monkeypatch, rf"C:\tools\{program}.cmd")
    rc, _, err = await host_shell.run_allowlisted([program, "add", "--", name])
    capped = await host_shell.run_allowlisted_capped([program, "add", "--", name], max_stdout_bytes=10)
    assert rc == capped[0] == 126 and started.argv == []
    assert err == capped[2] and err.startswith(f"{program} was not started: ".encode())


@pytest.mark.asyncio
@pytest.mark.parametrize("args", [["%PATH:a", "b%"], ["x%PATH:a=", "two words", "&%"], ["%A", "B%"]])
async def test_a_variable_spread_over_two_arguments_is_seen(monkeypatch: pytest.MonkeyPatch, args: list[str]) -> None:
    """cmd.exe looks for one in the whole line."""
    monkeypatch.setenv("PATH", "/bin")
    monkeypatch.setenv("A B", "x")
    started = Started(monkeypatch, r"C:\tools\git.cmd")
    rc, _, _ = await host_shell.run_allowlisted(["git", "add", "--", *args])
    capped = await host_shell.run_allowlisted_capped(["git", "add", "--", *args], max_stdout_bytes=10)
    assert rc == capped[0] == 126 and started.argv == []


@pytest.mark.asyncio
async def test_a_caret_that_would_become_two_does_not_name_another_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Behind `call`, which a path with a space needs, cmd.exe doubles a quoted
    ^, and HEAD^^{commit} is the commit before."""
    argv = ["git", "rev-parse", "--verify", "HEAD^{commit}"]
    started = Started(monkeypatch, r"C:\my tools\git.cmd")
    rc, _, err = await host_shell.run_allowlisted(argv)
    assert rc == 126 and b"was not started" in err and started.argv == []
    started = Started(monkeypatch, r"C:\tools\git.cmd")
    rc, _, _ = await host_shell.run_allowlisted(argv)
    assert rc == 0 and started.lines[0].endswith('"HEAD^{commit}"')


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["100%", "%NOT_A_NAME_HERE%", 'say "hi"', "wow!", "it's"])
async def test_what_may_well_arrive_is_still_started(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    started = Started(monkeypatch, r"C:\tools\git.cmd")
    rc, _, _ = await host_shell.run_allowlisted(["git", "add", "--", name])
    assert rc == 0 and started.argv == [("cmd.exe", "/d", "/c", r"C:\tools\git.cmd", "add", "--", name)]


@pytest.mark.asyncio
@pytest.mark.parametrize("args", [['Fix "foo" & bar'], ['say "hi"', "x&y"]])
async def test_a_mark_between_quotes_is_still_started(monkeypatch: pytest.MonkeyPatch, args: list[str]) -> None:
    """Every quote turns quoting on or off for cmd.exe, one in the text too."""
    started = Started(monkeypatch, r"C:\tools\git.cmd")
    rc, _, _ = await host_shell.run_allowlisted(["git", "log", "--grep", *args])
    assert rc == 0 and started.argv == [("cmd.exe", "/d", "/c", r"C:\tools\git.cmd", "log", "--grep", *args)]


@pytest.mark.asyncio
async def test_a_file_name_reaches_git_from_the_file_list(monkeypatch: pytest.MonkeyPatch) -> None:
    started = Started(monkeypatch, r"C:\tools\git.cmd")
    await git_service._run(["git", "add", "--", "R&D.txt"], "/ws")
    assert started.lines[-1].endswith('add -- "R&D.txt"')


def _batch(root: Path, text: str) -> str:
    (root / "real").mkdir()
    (root / "real" / "gh.exe").write_text("")
    (root / "bin").mkdir()
    batch = root / "bin" / "gh.cmd"
    batch.write_bytes(text.encode())
    return str(batch)


@pytest.mark.parametrize("text", [
    _NPM_HEAD + '"%dp0%\\..\\real\\gh.exe"   %*\r\n',
    '@"%~dp0..\\real\\gh.exe" %*\r\n',
    '@echo off\r\nrem mine\r\n"%~dp0\\..\\real\\gh.exe" %*\r\nexit /b %errorlevel%\r\n',
])
def test_the_program_a_plain_batch_file_starts_is_started_itself(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str,
) -> None:
    Started(monkeypatch, batch := _batch(tmp_path, text))
    argv = host_shell._launch_argv(["gh", "issue", "view", "%PATH%&x"], None)
    assert argv == [str(tmp_path / "real" / "gh.exe"), "issue", "view", "%PATH%&x"]
    # Opening a pane goes on as it did.
    assert _windows.paths.pty_launch_parts(batch)[0] == "cmd.exe"


@pytest.mark.parametrize("text", [
    '@"%~dp0..\\real\\gh.exe" --flag %*\r\n',
    '@set GH_HOST=example.test\r\n@"%~dp0..\\real\\gh.exe" %*\r\n',
    '@"%~dp0..\\real\\gone.exe" %*\r\n',
    '@"%ROOT%\\gh.exe" %*\r\n',
    "@gh.exe %*\r\n",
    '@echo off "%~dp0..\\real\\gh.exe" %*\r\n',
    '@"%~dp0..\\real\\gh.exe" %*\r\n@echo done\r\n',
])
def test_a_batch_file_that_does_more_stays_in_charge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str,
) -> None:
    Started(monkeypatch, _batch(tmp_path, text))
    argv = host_shell._launch_argv(["gh", "--version"], None)
    assert argv and argv[0] == "cmd.exe" and argv[-1] == "--version"


@pytest.mark.asyncio
async def test_a_rewrite_past_a_batch_file_quotes_the_paths_it_names(monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = []

    async def run_once(argv: list[str], text: bytes, **_kwargs: object) -> tuple[int, str, str]:
        lines.append(subprocess.list2cmdline(argv))
        return 1, "", "stopped here"

    def split(argv: list[str]) -> tuple[str, list[str]]:
        return argv[0], argv[1:]

    kind = type(osplat.paths)
    monkeypatch.setattr(kind, "prompts_through_stdin", lambda self: True)
    monkeypatch.setattr(kind, "pty_launch_parts",
                        lambda self, name, args=(), *, path=None: split(_windows.paths.launch_argv(name, args)))
    monkeypatch.setattr(ai_chat_cli_engine, "_run_once", run_once)
    monkeypatch.setattr(ai_chat_cli_engine, "resolve_cli_binary", lambda engine: r"C:\tools\claude.cmd")
    monkeypatch.setattr(ai_chat_cli_engine.cli_stdin_prompt, "_for_the_cli", lambda name: r"C:\R&D\prompt.txt")
    with pytest.raises(RuntimeError, match="stopped here"):
        await ai_chat_cli_engine.run_cli_text("hello", system_prompt="be brief")
    assert lines and r'"C:\R&D\prompt.txt"' in lines[0]
