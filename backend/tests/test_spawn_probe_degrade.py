"""Spawn probe degrades transient failures instead of blocking every CLI.

The pre-spawn `claude --version` probe used a 3s timeout and RAISED on timeout,
so a momentarily overloaded machine (swap storm) made every CLI unlaunchable
even though the binary was fine (a `--version` probe is ~40ms when idle). Now
timeout / exec-error degrade to a warning and let the spawn proceed; only
definitive failures (missing binary, nonzero exit) still block.

The probe also has to survive a CLI (or a descendant it leaves behind) that
never closes its output pipes. `subprocess.run(capture_output=True, timeout=…)`
does not: on Windows its timeout branch drains the pipes again with no
deadline, wedging the probe's executor worker forever. `_run_spawn_probe`
bounds both the reads and the reap, and kills the process tree on every exit
path.
"""

import logging
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

from agent_team_backend import app
from agent_team_backend.osplat import _windows
# AgentCliProbeError is referenced as app.AgentCliProbeError (not a bare import)
# so pytest.raises resolves the class through the live module: other tests
# importlib.reload agent_team_backend.app, which rebinds the class to a new
# identity, and a name bound here at import time would no longer match.
from agent_team_backend.app import (
    _SPAWN_PROBE_TIMEOUT_S,
    _probe_agent_cli_for_spawn,
)

#: A budget small enough to keep the suite fast, long enough for a python shim
#: to start on a loaded CI runner.
_PROBE_TEST_BUDGET_S = 0.5
#: The probe must return well under this even when its tree kill is sabotaged.
_PROBE_TEST_CEILING_S = 5.0


@pytest.fixture(autouse=True)
def _no_probe_retry_wait(monkeypatch):
    """A failed probe now retries after a backoff; these tests are about what
    the final attempt reports, not about waiting for it."""
    monkeypatch.setattr(app, "_sleep_before_probe_retry", lambda _delay: None)


@pytest.fixture
def fake_claude(monkeypatch):
    """Make the launch seam resolve claude to a fake path so the probe runs."""
    monkeypatch.setattr(
        app.osplat.paths, "resolve_program", lambda _name, *, path=None: "/fake/bin/claude"
    )


def _run_returns(monkeypatch, *, returncode=0, stdout="2.1.205 (Claude Code)"):
    def run(command):
        return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr="")
    monkeypatch.setattr(app, "_run_spawn_probe", run)


def _run_raises(monkeypatch, exc):
    def run(_command):
        raise exc
    monkeypatch.setattr(app, "_run_spawn_probe", run)


def _point_probe_at_shim(monkeypatch, shim: list[str]) -> None:
    """Run the probe's resolved CLI through a python shim instead."""
    monkeypatch.setattr(
        app.osplat.paths, "resolve_program", lambda _name, *, path=None: sys.executable
    )
    monkeypatch.setattr(app.osplat.paths, "launch_argv", lambda _exe, _args: shim)
    monkeypatch.setattr(app, "_SPAWN_PROBE_TIMEOUT_S", _PROBE_TEST_BUDGET_S)
    # One attempt: these tests bound a single probe run. Each retry of a timed
    # out shim would add its full cost to the elapsed time they measure (and
    # leave another descendant behind); the retry itself has its own tests in
    # test_spawn_probe_load_misreport.py.
    monkeypatch.setattr(app, "_SPAWN_PROBE_RETRY_DELAYS_S", ())


def _wait_for_pid_file(monkeypatch, pid_file: Path) -> None:
    """Start the probe's timeout only once the shim reported its descendant.

    The probe clock starts after `Popen` returns, so if the shim has not yet
    spawned the process whose pipe it holds, the probe could time out before
    the scenario it is meant to exercise even exists.
    """
    real_popen = app.subprocess.Popen

    def popen_and_wait(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        command = args[0] if args else kwargs.get("args")
        if not isinstance(command, (list, tuple)) or str(pid_file) not in command:
            return proc  # not the shim: never delay some other spawn
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                int(pid_file.read_text(encoding="utf-8"))
                return proc
            except (OSError, ValueError):
                time.sleep(0.01)
        proc.kill()
        proc.wait(timeout=5)
        raise AssertionError("probe shim did not report its descendant pid")

    monkeypatch.setattr(app.subprocess, "Popen", popen_and_wait)


def _process(pid_file: Path) -> psutil.Process | None:
    try:
        return psutil.Process(int(pid_file.read_text(encoding="utf-8")))
    except (psutil.NoSuchProcess, OSError, ValueError):
        return None


def _assert_dead(process: psutil.Process | None, timeout: float = 5.0) -> None:
    if process is None:
        return
    try:
        process.wait(timeout=timeout)
    except psutil.TimeoutExpired:
        pytest.fail(f"probe left process {process.pid} running")
    except psutil.NoSuchProcess:
        pass


def _reap(process: psutil.Process | None) -> None:
    """Test-side cleanup, so a failing assertion cannot strand a process."""
    if process is None:
        return
    try:
        if process.is_running():
            process.kill()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return
    try:
        psutil.wait_procs([process], timeout=5)
    except psutil.Error:
        pass


def test_timeout_degrades_and_lets_spawn_proceed(fake_claude, monkeypatch):
    _run_raises(monkeypatch, subprocess.TimeoutExpired(cmd="claude", timeout=8))
    result = _probe_agent_cli_for_spawn("claude", "claude --resume abc")
    assert result is not None
    assert result["reason"] == "timeout"
    assert result["degraded"] is True  # no raise → terminal.create keeps going


def test_probe_returns_when_a_descendant_holds_the_pipe_open(tmp_path, monkeypatch):
    """A CLI that leaves a helper inheriting its stdout must not wedge the probe.

    This is the shape that hangs `subprocess.run` on Windows: the direct child
    exits (or is killed), but the helper keeps the pipe write end open, so the
    timeout branch's un-deadlined second `communicate()` never returns. The
    bounded runner kills the tree — which closes the pipe — and returns.
    """
    descendant_pid = tmp_path / "descendant.pid"
    shim = [
        sys.executable, "-u", "-c",
        "import subprocess, sys, time\n"
        "helper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "open(sys.argv[1], 'w').write(str(helper.pid))\n"
        "time.sleep(30)\n",
        str(descendant_pid),
    ]
    _point_probe_at_shim(monkeypatch, shim)
    _wait_for_pid_file(monkeypatch, descendant_pid)

    started = time.monotonic()
    result = _probe_agent_cli_for_spawn("claude")
    elapsed = time.monotonic() - started

    descendant = _process(descendant_pid)
    try:
        assert result is not None and result["reason"] == "timeout"
        assert result["degraded"] is True
        assert elapsed < _PROBE_TEST_CEILING_S, "probe waited on a pipe a descendant held open"
        _assert_dead(descendant)
    finally:
        _reap(descendant)


def test_probe_kills_a_child_that_ignores_termination(tmp_path, monkeypatch):
    """A CLI that ignores the graceful signal must still be killed and reaped."""
    child_pid = tmp_path / "child.pid"
    shim = [
        sys.executable, "-u", "-c",
        "import os, signal, sys, time\n"
        "if hasattr(signal, 'SIGTERM'):\n"
        "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
        "time.sleep(30)\n",
        str(child_pid),
    ]
    _point_probe_at_shim(monkeypatch, shim)
    _wait_for_pid_file(monkeypatch, child_pid)

    started = time.monotonic()
    result = _probe_agent_cli_for_spawn("claude")
    elapsed = time.monotonic() - started

    child = _process(child_pid)
    try:
        assert result is not None and result["reason"] == "timeout"
        assert elapsed < _PROBE_TEST_CEILING_S, "a SIGTERM-ignoring child pinned the probe"
        _assert_dead(child)
    finally:
        _reap(child)


def test_probe_still_returns_when_tree_cleanup_fails(tmp_path, monkeypatch, caplog):
    """A failed tree kill must not turn the probe into an unbounded wait."""
    descendant_pid = tmp_path / "descendant.pid"
    shim = [
        sys.executable, "-u", "-c",
        "import subprocess, sys, time\n"
        "helper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "open(sys.argv[1], 'w').write(str(helper.pid))\n"
        "time.sleep(30)\n",
        str(descendant_pid),
    ]
    _point_probe_at_shim(monkeypatch, shim)
    monkeypatch.setattr(app, "_SPAWN_PROBE_CLEANUP_TIMEOUT_S", 0.25)

    def fail_tree_cleanup(_pid, *, force):
        raise OSError("simulated tree cleanup failure")

    monkeypatch.setattr(app.osplat.process_tree, "kill_group", fail_tree_cleanup)
    _wait_for_pid_file(monkeypatch, descendant_pid)

    # The descendant survives the failed kill and holds both pipes, so the
    # reader joins after the kill are where a failed cleanup costs time.
    # Record what they are allowed to wait, not only the wall clock.
    join_timeouts: list[float] = []
    real_thread = app.threading.Thread

    class _RecordingThread(real_thread):
        def join(self, timeout=None):
            if self.name.startswith("spawn-probe-"):
                join_timeouts.append(timeout)
            return super().join(timeout)

    monkeypatch.setattr(app.threading, "Thread", _RecordingThread)

    started = time.monotonic()
    with caplog.at_level(logging.WARNING):
        result = _probe_agent_cli_for_spawn("claude")
    elapsed = time.monotonic() - started

    descendant = _process(descendant_pid)
    try:
        assert result is not None and result["reason"] == "timeout"
        assert elapsed < _PROBE_TEST_CEILING_S, "failed tree cleanup delayed the timed probe"
        assert "simulated tree cleanup failure" in caplog.text
        # After the kill both readers share one cleanup window: the second
        # join gets only what the first left of it.
        cleanup_joins = join_timeouts[-2:]
        assert len(cleanup_joins) == 2
        assert sum(cleanup_joins) <= app._SPAWN_PROBE_CLEANUP_TIMEOUT_S + 0.05, (
            f"the reader joins after a failed cleanup may wait {cleanup_joins}"
        )
    finally:
        # The fallback killed the direct child; the helper is the test's to reap.
        _reap(descendant)


def _orphaning_shim(pid_dir: Path, secret: str) -> list[str]:
    """A CLI whose every run leaves a helper holding the pipes, its pid in a
    file of its own; the helper's command line carries a credential."""
    return [
        sys.executable, "-u", "-c",
        "import os, subprocess, sys, time\n"
        "helper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)',"
        " '--api-key', sys.argv[2]])\n"
        "open(os.path.join(sys.argv[1], f'{os.getpid()}.pid'), 'w').write(str(helper.pid))\n"
        "time.sleep(30)\n",
        str(pid_dir),
        secret,
    ]


def _via_launcher(argv: list[str]) -> list[str]:
    """Run argv under a process that only starts it and waits, the way a
    Windows venv's python.exe (a launcher) starts the real interpreter: the
    pid the probe gets is the launcher's, not the shim's own."""
    return [
        sys.executable, "-c",
        "import subprocess, sys; sys.exit(subprocess.call(sys.argv[1:]))",
        *argv,
    ]


def _wait_for_each_run(monkeypatch, pid_dir: Path) -> None:
    """Like _wait_for_pid_file, once per attempt: each run adds one file.

    Counted, not looked up by `proc.pid`: the file is named after the shim's
    own pid, which is not the pid `Popen` returns when the interpreter is a
    launcher (a Windows venv's python.exe; see _via_launcher)."""
    real_popen = app.subprocess.Popen

    def reported() -> int:
        count = 0
        for pid_file in pid_dir.glob("*.pid"):
            try:
                int(pid_file.read_text(encoding="utf-8"))
                count += 1
            except (OSError, ValueError):
                pass  # created, not written yet
        return count

    def popen_and_wait(*args, **kwargs):
        command = args[0] if args else kwargs.get("args")
        if not isinstance(command, (list, tuple)) or str(pid_dir) not in command:
            return real_popen(*args, **kwargs)
        before = reported()
        proc = real_popen(*args, **kwargs)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if reported() > before:
                return proc
            time.sleep(0.01)
        proc.kill()
        proc.wait(timeout=5)
        raise AssertionError("probe shim did not report its helper pid")

    monkeypatch.setattr(app.subprocess, "Popen", popen_and_wait)


def _helpers(pid_dir: Path) -> list[psutil.Process | None]:
    return [_process(f) for f in sorted(pid_dir.glob("*.pid"))]


def _reap_runs(pid_dir: Path, helpers: list[psutil.Process | None]) -> None:
    """Each shim first, by the pid its file is named after: under a launcher
    the shim outlives the killed probe root, and its helper is not reaped
    while the shim that started it still runs."""
    for pid_file in pid_dir.glob("*.pid"):
        try:
            _reap(psutil.Process(int(pid_file.stem)))
        except (psutil.Error, ValueError):
            pass
    for helper in helpers:
        _reap(helper)


def _reaper() -> threading.Thread | None:
    return next((t for t in threading.enumerate() if t.name == "spawn-probe-reaper"), None)


def _record_final_cleanup(monkeypatch) -> dict:
    """Record the probe's final cleanup as it runs, and when it has finished.

    Looking the reaper thread up after the probe returned is a race: it may
    already have killed everything and exited by then, which a loaded runner's
    scheduling makes likely. Recorded from inside the cleanup, the test sees
    that it ran, on which thread, and can wait for it to finish."""
    record: dict = {"done": threading.Event()}
    real_reap = app._reap_probe_survivors

    def recording_reap(survivors):
        record["thread"] = threading.current_thread().name
        record["survivors"] = list(survivors)
        try:
            real_reap(survivors)
        finally:
            record["done"].set()

    monkeypatch.setattr(app, "_reap_probe_survivors", recording_reap)
    return record


@pytest.fixture(params=["direct", "launcher"])
def probe_root(request):
    """The probe's root is the shim itself, or a launcher that started it."""
    return request.param


def _retrying_probe_with_failed_tree_kills(
    tmp_path, monkeypatch, probe_root: str
) -> tuple[Path, str]:
    pid_dir = tmp_path / "helpers"
    pid_dir.mkdir()
    secret = "sk-" + "probe" * 6  # built at run time, never a real key
    shim = _orphaning_shim(pid_dir, secret)
    _point_probe_at_shim(monkeypatch, _via_launcher(shim) if probe_root == "launcher" else shim)
    monkeypatch.setattr(app, "_SPAWN_PROBE_RETRY_DELAYS_S", (0.0,))  # two attempts
    monkeypatch.setattr(app, "_SPAWN_PROBE_CLEANUP_TIMEOUT_S", 0.25)

    def fail_tree_cleanup(_pid, *, force):
        raise OSError("simulated tree cleanup failure")

    monkeypatch.setattr(app.osplat.process_tree, "kill_group", fail_tree_cleanup)
    _wait_for_each_run(monkeypatch, pid_dir)
    return pid_dir, secret


def test_a_retried_probe_kills_what_each_failed_tree_kill_left(
    tmp_path, monkeypatch, caplog, probe_root
):
    """Every attempt whose tree kill failed leaves a helper; the probe's final
    cleanup kills all of them, not only the last attempt's."""
    pid_dir, _secret = _retrying_probe_with_failed_tree_kills(tmp_path, monkeypatch, probe_root)
    cleanup = _record_final_cleanup(monkeypatch)
    with caplog.at_level(logging.WARNING):
        result = _probe_agent_cli_for_spawn("claude")
        finished = cleanup["done"].wait(timeout=5)
    helpers = _helpers(pid_dir)
    try:
        assert finished, "the final cleanup did not run, or did not finish"
        assert cleanup["thread"] == "spawn-probe-reaper"
        assert result is not None and result["reason"] == "timeout"
        assert result is not None and len(helpers) == 2
        for helper in helpers:
            _assert_dead(helper, timeout=1.0)
        assert "running after its final cleanup" not in caplog.text
    finally:
        _reap_runs(pid_dir, helpers)


def test_a_helper_the_final_cleanup_cannot_kill_is_logged_without_holding_the_probe(
    tmp_path, monkeypatch, caplog, probe_root
):
    """The final cleanup runs after the probe has returned, and what it
    cannot kill is logged with its pid and a masked command line."""
    pid_dir, secret = _retrying_probe_with_failed_tree_kills(tmp_path, monkeypatch, probe_root)
    release = threading.Event()

    def stuck_kill(_process):
        release.wait(10)  # a kill that does not land; held until the probe returned

    monkeypatch.setattr(app, "_kill_probe_survivor", stuck_kill)
    with caplog.at_level(logging.WARNING):
        started = time.monotonic()
        result = _probe_agent_cli_for_spawn("claude")
        elapsed = time.monotonic() - started
        reaper = _reaper()
        reaper_was_running = reaper is not None and reaper.is_alive()
        release.set()
        if reaper is not None:
            reaper.join(timeout=5)
    helpers = _helpers(pid_dir)
    try:
        assert result is not None and result["reason"] == "timeout"
        assert reaper_was_running, "the probe waited for its final cleanup"
        assert elapsed < _PROBE_TEST_CEILING_S
        assert len(helpers) == 2
        for helper in helpers:
            assert helper is not None
            assert f"left pid {helper.pid} running after its final cleanup" in caplog.text
        assert "--api-key" in caplog.text
        assert secret not in caplog.text
    finally:
        _reap_runs(pid_dir, helpers)


def test_windows_kills_a_helper_whose_probe_root_already_exited(tmp_path, monkeypatch, caplog):
    """Windows: the probe runs in no job, and a root that has exited cannot be
    walked for its subtree, so the tree kill fails. Nothing reparents there:
    the helper still names the dead root as its parent, and the final
    cleanup has to find it by that."""
    helper_pid = tmp_path / "helper.pid"
    shim = [
        sys.executable, "-u", "-c",
        "import subprocess, sys, time\n"
        "helper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "open(sys.argv[1], 'w').write(str(helper.pid))\n"
        "time.sleep(0.2)\n",  # the CLI exits; its helper keeps the pipes
        str(helper_pid),
    ]
    monkeypatch.setattr(app.osplat, "platform_id", "win32")
    monkeypatch.setattr(app.osplat, "paths", _windows.paths)
    monkeypatch.setattr(app.osplat, "process_tree", _windows.WindowsProcessTree())
    _point_probe_at_shim(monkeypatch, shim)
    monkeypatch.setattr(app, "_SPAWN_PROBE_CLEANUP_TIMEOUT_S", 0.25)
    _wait_for_pid_file(monkeypatch, helper_pid)

    roots: list[int] = []
    real_popen = app.subprocess.Popen

    def recording_popen(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        roots.append(proc.pid)
        return proc

    monkeypatch.setattr(app.subprocess, "Popen", recording_popen)
    real_process_iter = psutil.process_iter

    def windows_process_iter(*args, **kwargs):
        # POSIX hands the orphaned helper to init; Windows keeps the stale ppid.
        helper = _process(helper_pid)
        for proc in real_process_iter(*args, **kwargs):
            if helper is not None and roots and proc.pid == helper.pid:
                proc.info = {**proc.info, "ppid": roots[-1]}
            yield proc

    monkeypatch.setattr(psutil, "process_iter", windows_process_iter)
    cleanup = _record_final_cleanup(monkeypatch)

    with caplog.at_level(logging.WARNING):
        result = _probe_agent_cli_for_spawn("claude")
        finished = cleanup["done"].wait(timeout=5)
    helper = _process(helper_pid)
    try:
        assert result is not None and result["reason"] == "timeout"
        assert "process-tree cleanup failed" in caplog.text
        assert finished, "nothing was recorded for the final cleanup"
        _assert_dead(helper, timeout=1.0)
    finally:
        _reap(helper)


def test_spawn_probe_isolates_stdin_and_its_own_session(monkeypatch):
    """The probe must not inherit the backend's stdin, nor its process group."""
    captured: dict[str, object] = {}

    class _FakePipe:
        def read(self, _n: int) -> str:
            return ""

        def close(self) -> None:
            pass

    class _FakeProc:
        pid = 4242
        returncode = 0
        stdout = _FakePipe()
        stderr = _FakePipe()

        def wait(self, timeout=None):
            return 0

        def kill(self) -> None:
            pass

    def popen(command, **kwargs):
        captured["command"] = command
        captured.update(kwargs)
        return _FakeProc()

    monkeypatch.setattr(app.subprocess, "Popen", popen)
    result = app._run_spawn_probe(["claude", "--version"])

    assert captured["stdin"] is subprocess.DEVNULL
    assert captured["stdout"] is subprocess.PIPE
    assert captured["stderr"] is subprocess.PIPE
    # POSIX: kill_group on the probe can never reach the backend's group.
    assert captured["start_new_session"] is True
    assert result.returncode == 0 and result.stdout == ""


def test_spawn_probe_reads_a_real_command():
    """The bounded runner still returns a normal command's exit and output."""
    result = app._run_spawn_probe(
        [sys.executable, "-c", "print('2.1.205 (Claude Code)')"]
    )
    assert result.returncode == 0
    assert "2.1.205 (Claude Code)" in result.stdout


def test_exec_error_degrades(fake_claude, monkeypatch):
    _run_raises(monkeypatch, OSError("Resource temporarily unavailable"))
    result = _probe_agent_cli_for_spawn("claude")
    assert result is not None
    assert result["reason"] == "exec_error"
    assert result["degraded"] is True


def test_missing_binary_degrades_and_lets_the_shell_try(monkeypatch):
    """The probe reads the backend's PATH; the pane runs an interactive login
    shell, which reads the rc files that put nvm/volta/npm-global on PATH. A
    miss here is a hint, not a verdict — blocking made every `npm install -g`
    CLI unlaunchable on a macOS box whose login-shell probe had timed out."""
    monkeypatch.setattr(
        app.osplat.paths, "resolve_program", lambda _name, *, path=None: None
    )
    result = _probe_agent_cli_for_spawn("claude")
    assert result is not None
    assert result["reason"] == "not_found"
    assert result["degraded"] is True
    assert result["binary_path"] == ""  # nothing resolved, so nothing to report


@pytest.mark.parametrize("command", [
    ["/bin/zsh", "-ilc", "claude --version"],   # AiCliDock, POSIX agent pane
    ["/bin/bash", "-lc", "claude resume abc"],  # same, non-zsh login shell
])
def test_shell_wrapped_spawns_degrade(monkeypatch, command):
    """argv[0] is the shell, which resolves the name again against rc files
    this process never read — so the miss is a hint, not a verdict."""
    monkeypatch.setattr(
        app.osplat.paths, "resolve_program", lambda _name, *, path=None: None
    )
    result = _probe_agent_cli_for_spawn("claude", command)
    assert result is not None and result["degraded"] is True


@pytest.mark.parametrize("command", [
    ["claude", "--dangerously-skip-permissions"],  # plugin ai.cli.start argv
    "claude --dangerously-skip-permissions",       # Windows agent pane string
])
def test_direct_exec_spawns_still_block(monkeypatch, tmp_path, command):
    """No shell stands between the spawn and the CLI on these two paths, so
    nothing will re-resolve the name — the miss IS the verdict. Degrading here
    would only hand the user terminals.create's bare FileNotFoundError in
    place of an error naming the CLI and the probe command."""
    # A PATH that really holds no claude: the miss is re-checked on disk.
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(
        app.osplat.paths, "resolve_program", lambda _name, *, path=None: None
    )
    with pytest.raises(app.AgentCliProbeError) as ei:
        _probe_agent_cli_for_spawn("claude", command)
    assert ei.value.details["reason"] == "not_found"
    assert ei.value.details["probe_command"] == ["claude", "--version"]


def test_nonzero_exit_still_blocks(fake_claude, monkeypatch):
    _run_returns(monkeypatch, returncode=1, stdout="boom")
    with pytest.raises(app.AgentCliProbeError) as ei:
        _probe_agent_cli_for_spawn("claude")
    assert ei.value.details["reason"] == "nonzero_exit"


def test_healthy_probe_returns_version(fake_claude, monkeypatch):
    _run_returns(monkeypatch, returncode=0, stdout="2.1.205 (Claude Code)")
    result = _probe_agent_cli_for_spawn("claude")
    assert result is not None
    assert result.get("degraded") is not True
    assert result["version"] == "2.1.205"


def test_probe_timeout_is_aligned_to_eight_seconds():
    assert _SPAWN_PROBE_TIMEOUT_S == 8


@pytest.mark.skipif(sys.platform == "win32", reason="zombies are POSIX")
def test_an_unreaped_probe_root_still_counts_as_the_probes_own():
    """A root that exited but was not waited for is a zombie holding its own
    pid: its children must still be walked, not skipped as a reused pid."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        created = psutil.Process(proc.pid).create_time()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                if psutil.Process(proc.pid).status() == psutil.STATUS_ZOMBIE:
                    break
            except psutil.ZombieProcess:
                break
            time.sleep(0.02)
        assert not app._pid_held_by_another(proc.pid, created)
        assert app._pid_held_by_another(proc.pid, created - 1.0)
    finally:
        proc.wait()
    assert not app._pid_held_by_another(proc.pid, created)
