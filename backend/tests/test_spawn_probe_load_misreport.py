"""A startup probe under load must not report an installed CLI as missing.

2026-12-05, Windows: CPU at 100%, a pane that had probed claude.cmd fine twice
(v2.1.336, 140ms and 297ms) failed its third spawn with "executable not
found (claude)" while %APPDATA%\\npm\\claude.cmd was on disk. shutil.which reads
any failed stat as "no such file", so a file-system call that errored under
load became a verdict that blocked the spawn.

Now a PATH miss is re-checked on disk: only "no such file" everywhere is
not_found; anything else is retried with a 1s/3s/9s backoff and, if it never
clears, reported as busy. A probe spawn that timed out, was refused for lack
of resources, or was killed from outside is retried the same way.
"""

import errno
import os
import subprocess
from types import SimpleNamespace

import pytest

from agent_team_backend import app
from agent_team_backend.osplat import _windows

NPM_DIR = r"C:\Users\a\AppData\Roaming\npm"
CLAUDE_CMD = NPM_DIR + "\\claude.cmd"
# The Windows agent pane's command: no shell in between, so a miss blocks.
DIRECT_COMMAND = "claude --dangerously-skip-permissions"


@pytest.fixture
def sleeps(monkeypatch):
    waited: list[float] = []
    monkeypatch.setattr(app, "_sleep_before_probe_retry", waited.append)
    return waited


@pytest.fixture
def windows_paths(monkeypatch):
    """The Windows path layout, run on any host."""
    monkeypatch.setattr(app.osplat, "paths", _windows.paths)
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    monkeypatch.setenv("PATH", NPM_DIR)
    return _windows.paths


def _stat_fails_for_claude(monkeypatch, err: OSError):
    """os.stat errors for claude's candidates the way a loaded box's does."""
    real_stat = os.stat

    def stat(path, *args, **kwargs):
        if "claude" in os.fspath(path).lower():
            raise err
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(app.os, "stat", stat)


def _healthy_run(monkeypatch):
    monkeypatch.setattr(
        app, "_run_spawn_probe",
        lambda command: SimpleNamespace(returncode=0, stdout="2.1.336 (Claude Code)\n", stderr=""),
    )


# ---- the PATH lookup -------------------------------------------------------


def test_windows_cmd_shim_found_once_the_lookup_recovers(windows_paths, monkeypatch, sleeps):
    """The incident: which() misses claude.cmd while the file system is
    failing; the next look after the backoff finds it and the spawn goes on."""
    _stat_fails_for_claude(monkeypatch, OSError(errno.ENOMEM, "Not enough memory"))
    monkeypatch.setattr(
        windows_paths, "resolve_program",
        lambda _name, *, path=None: CLAUDE_CMD if sleeps else None,
    )
    _healthy_run(monkeypatch)

    result = app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == [1.0]
    assert result is not None
    assert result["binary_path"] == CLAUDE_CMD
    assert result["probe_command"] == ["cmd.exe", "/d", "/c", CLAUDE_CMD, "--version"]
    assert result["version"] == "2.1.336"


def test_lookup_that_keeps_failing_reports_busy_not_missing(windows_paths, monkeypatch, sleeps):
    err = OSError(errno.EAGAIN, "Resource temporarily unavailable")
    err.winerror = 1450  # ERROR_NO_SYSTEM_RESOURCES
    _stat_fails_for_claude(monkeypatch, err)
    monkeypatch.setattr(windows_paths, "resolve_program", lambda _name, *, path=None: None)

    with pytest.raises(app.AgentCliProbeError) as caught:
        app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == [1.0, 3.0, 9.0]
    assert caught.value.details["reason"] == "busy"
    assert "not found" not in str(caught.value)
    assert "busy" in str(caught.value)


def test_a_cli_that_really_is_absent_is_not_found_at_once(windows_paths, monkeypatch, sleeps, tmp_path):
    """Only "no such file" at every place the lookup tried is a verdict — and
    it needs no waiting, so the guided install opens straight away."""
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(windows_paths, "resolve_program", lambda _name, *, path=None: None)

    with pytest.raises(app.AgentCliProbeError) as caught:
        app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == []
    assert caught.value.details["reason"] == "not_found"


def test_a_file_on_disk_that_which_missed_is_not_a_verdict(monkeypatch, sleeps, tmp_path):
    """which() said no but the runnable file is there (os.access failed
    transiently): retry, never report it missing."""
    cli = tmp_path / app.osplat.paths.executable_candidates("claude")[0]
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(
        app.osplat.paths, "resolve_program",
        lambda _name, *, path=None: str(cli) if sleeps else None,
    )
    _healthy_run(monkeypatch)

    result = app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == [1.0]
    assert result is not None and result["binary_path"] == str(cli)


def test_a_vscode_shim_is_still_skipped_not_retried(monkeypatch, sleeps, tmp_path):
    """The resolver skips VS Code's stand-in on purpose; its presence must
    not read as a lookup that failed."""
    dep = app.onboarding_deps.DEPS_BY_ID["claude"]
    if not dep.shim_dirs:
        pytest.skip("claude declares no shim dirs")
    shim_dir = tmp_path / dep.shim_dirs[0]
    shim_dir.mkdir()
    shim = shim_dir / app.osplat.paths.executable_candidates("claude")[0]
    shim.write_text("#!/bin/sh\n")
    shim.chmod(0o755)
    monkeypatch.setenv("PATH", str(shim_dir))
    monkeypatch.setattr(app.osplat.paths, "resolve_program", lambda _name, *, path=None: None)

    with pytest.raises(app.AgentCliProbeError) as caught:
        app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == []
    assert caught.value.details["reason"] == "not_found"


@pytest.mark.parametrize("make_error", [
    lambda: OSError(errno.EACCES, "Permission denied"),
    lambda: OSError(errno.EINVAL, "The filename, directory name, or volume label syntax is incorrect"),
])
def test_a_lookup_error_load_does_not_explain_is_still_not_found(
    windows_paths, monkeypatch, sleeps, make_error,
):
    """A quoted PATH entry (WinError 123) or an unreadable dir fails the same
    way on every look: no file there, and no reason to wait or say busy."""
    _stat_fails_for_claude(monkeypatch, make_error())
    monkeypatch.setattr(windows_paths, "resolve_program", lambda _name, *, path=None: None)

    with pytest.raises(app.AgentCliProbeError) as caught:
        app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == []
    assert caught.value.details["reason"] == "not_found"


def test_a_shim_held_open_by_another_process_is_retried(windows_paths, monkeypatch, sleeps):
    err = OSError(errno.EACCES, "The process cannot access the file because it is being used by another process")
    err.winerror = 32  # ERROR_SHARING_VIOLATION
    _stat_fails_for_claude(monkeypatch, err)
    monkeypatch.setattr(
        windows_paths, "resolve_program",
        lambda _name, *, path=None: CLAUDE_CMD if sleeps else None,
    )
    _healthy_run(monkeypatch)

    result = app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == [1.0] and result is not None and result["binary_path"] == CLAUDE_CMD


# ---- the version probe -----------------------------------------------------


@pytest.fixture
def resolved_cmd(windows_paths, monkeypatch):
    monkeypatch.setattr(windows_paths, "resolve_program", lambda _name, *, path=None: CLAUDE_CMD)


def _runs(monkeypatch, outcomes):
    """Each probe attempt takes the next outcome: an exception or a result."""
    pending = list(outcomes)
    calls: list[list[str]] = []

    def run(command):
        calls.append(command)
        outcome = pending.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(app, "_run_spawn_probe", run)
    return calls


def test_spawn_timeout_is_retried_then_succeeds(resolved_cmd, monkeypatch, sleeps):
    calls = _runs(monkeypatch, [
        subprocess.TimeoutExpired(cmd="claude", timeout=8),
        SimpleNamespace(returncode=0, stdout="2.1.336 (Claude Code)\n", stderr=""),
    ])

    result = app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert len(calls) == 2 and sleeps == [1.0]
    assert result is not None and result["version"] == "2.1.336"
    assert "degraded" not in result


def test_spawn_timeouts_back_off_then_degrade_not_block(resolved_cmd, monkeypatch, sleeps):
    _runs(monkeypatch, [subprocess.TimeoutExpired(cmd="claude", timeout=8)] * 4)

    result = app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == [1.0, 3.0, 9.0]
    assert result is not None
    assert result["reason"] == "timeout" and result["degraded"] is True
    assert result["attempts"] == 4


def test_retries_stop_at_the_budget(resolved_cmd, monkeypatch, sleeps):
    """Every retry has to leave room for a full probe inside the budget, so
    terminal.create is never failed for going quiet."""
    monkeypatch.setattr(app, "_SPAWN_PROBE_RETRY_BUDGET_S", 10.0)
    _runs(monkeypatch, [subprocess.TimeoutExpired(cmd="claude", timeout=8)] * 4)

    result = app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == [1.0]  # 1 + 8 fits in 10; 3 + 8 does not
    assert result is not None and result["attempts"] == 2


@pytest.mark.parametrize("make_error", [
    lambda: OSError(errno.EAGAIN, "Resource temporarily unavailable"),
    lambda: OSError(errno.EMFILE, "Too many open files"),
    lambda: OSError(errno.ENOMEM, "Cannot allocate memory"),
    lambda: OSError(errno.ETIMEDOUT, "Timed out"),
])
def test_resource_spawn_errors_are_retried(resolved_cmd, monkeypatch, sleeps, make_error):
    _runs(monkeypatch, [make_error(), SimpleNamespace(returncode=0, stdout="2.1.336", stderr="")])

    result = app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == [1.0]
    assert result is not None and result["version"] == "2.1.336"


def test_windows_resource_error_is_retried(resolved_cmd, monkeypatch, sleeps):
    err = OSError(0, "Insufficient system resources exist to complete the requested service")
    err.winerror = 1450
    _runs(monkeypatch, [err, SimpleNamespace(returncode=0, stdout="2.1.336", stderr="")])

    result = app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == [1.0] and result is not None and result["version"] == "2.1.336"


def test_a_spawn_error_that_load_does_not_explain_is_not_retried(resolved_cmd, monkeypatch, sleeps):
    _runs(monkeypatch, [OSError(errno.EACCES, "Permission denied")])

    result = app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == []
    assert result is not None and result["reason"] == "exec_error"


@pytest.mark.skipif(not hasattr(__import__("signal"), "SIGKILL"), reason="no POSIX SIGKILL")
def test_a_probe_killed_from_outside_is_retried(resolved_cmd, monkeypatch, sleeps):
    _runs(monkeypatch, [
        SimpleNamespace(returncode=-9, stdout="", stderr=""),
        SimpleNamespace(returncode=0, stdout="2.1.336", stderr=""),
    ])

    result = app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == [1.0] and result is not None and result["version"] == "2.1.336"


def test_a_crashing_probe_is_not_retried(resolved_cmd, monkeypatch, sleeps):
    _runs(monkeypatch, [SimpleNamespace(returncode=-11, stdout="", stderr="")])

    with pytest.raises(app.AgentCliProbeError) as caught:
        app._probe_agent_cli_for_spawn("claude", DIRECT_COMMAND)

    assert sleeps == []
    assert caught.value.details["reason"] == "signal"
