"""The detached Windows runner must fail closed when job setup is unavailable."""
import importlib.util
import types
from pathlib import Path

import pytest

_MODULE_SPEC = importlib.util.spec_from_file_location(
    "ci_windows_tests", Path(__file__).resolve().parents[1] / "ci_windows_tests.py"
)
assert _MODULE_SPEC is not None and _MODULE_SPEC.loader is not None
ci_windows_tests = importlib.util.module_from_spec(_MODULE_SPEC)
_MODULE_SPEC.loader.exec_module(ci_windows_tests)


class _Kernel32:
    def __init__(self, failure: str):
        self.failure = failure
        self.closed: list[int] = []

    def CreateJobObjectW(self, *_args):
        return 0 if self.failure == "create" else 123

    def SetInformationJobObject(self, *_args):
        return self.failure != "configure"

    def AssignProcessToJobObject(self, *_args):
        return self.failure != "assign"

    def GetCurrentProcess(self):
        return 456

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return True


@pytest.mark.parametrize("failure", ["create", "configure", "assign"])
def test_join_job_reports_setup_failure_and_closes_partial_job(monkeypatch, failure):
    kernel32 = _Kernel32(failure)
    monkeypatch.setattr(ci_windows_tests, "_kernel32", lambda: kernel32)
    monkeypatch.setattr(ci_windows_tests.ctypes, "get_last_error", lambda: 5, raising=False)

    assert ci_windows_tests._join_job() is None
    assert kernel32.closed == ([] if failure == "create" else [123])


def test_join_job_sets_limits_and_assigns_current_process(monkeypatch):
    class _SuccessfulKernel32(_Kernel32):
        def __init__(self):
            super().__init__("")
            self.calls = []
            self.limits = None

        def CreateJobObjectW(self, *_args):
            self.calls.append("create")
            return 123

        def SetInformationJobObject(self, handle, kind, info_ptr, size):
            self.calls.append("configure")
            assert handle == 123
            assert kind == ci_windows_tests.JobObjectExtendedLimitInformation
            assert size == ci_windows_tests.ctypes.sizeof(
                ci_windows_tests._JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            )
            info = ci_windows_tests.ctypes.cast(
                info_ptr,
                ci_windows_tests.ctypes.POINTER(
                    ci_windows_tests._JOBOBJECT_EXTENDED_LIMIT_INFORMATION
                ),
            ).contents
            self.limits = (
                info.BasicLimitInformation.LimitFlags,
                info.BasicLimitInformation.ActiveProcessLimit,
                info.JobMemoryLimit,
            )
            return True

        def AssignProcessToJobObject(self, handle, process):
            self.calls.append("assign")
            assert (handle, process) == (123, 456)
            return True

    kernel32 = _SuccessfulKernel32()
    monkeypatch.setattr(ci_windows_tests, "_kernel32", lambda: kernel32)

    assert ci_windows_tests._join_job() == (kernel32, 123)
    assert kernel32.calls == ["create", "configure", "assign"]
    assert kernel32.limits == (
        ci_windows_tests.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        | ci_windows_tests.JOB_OBJECT_LIMIT_ACTIVE_PROCESS
        | ci_windows_tests.JOB_OBJECT_LIMIT_JOB_MEMORY,
        ci_windows_tests.MAX_PROCESSES,
        ci_windows_tests.MAX_JOB_MEMORY,
    )
    assert kernel32.closed == []


def test_main_writes_failure_verdict_without_starting_pytest(tmp_path, monkeypatch):
    class _Output:
        value = ""

        def reconfigure(self, **_kwargs):
            pass

        def write(self, text):
            self.value += text
            return len(text)

        def flush(self):
            pass

    output = _Output()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ci_windows_tests.sys, "argv", ["ci_windows_tests.py"])
    monkeypatch.setattr(ci_windows_tests.sys, "stdout", output)
    monkeypatch.setattr(ci_windows_tests, "_join_job", lambda: None)

    def unexpected_pytest_spawn(*_args, **_kwargs):
        raise AssertionError("pytest must not start without the Job Object")

    monkeypatch.setattr(ci_windows_tests.subprocess, "Popen", unexpected_pytest_spawn)

    assert ci_windows_tests.main() == 1
    assert Path(ci_windows_tests.DONE).read_text(encoding="ascii") == "1"
    assert "pytest not started" in output.value


def test_main_takes_the_verdict_of_a_pytest_that_ended_at_the_cap(tmp_path, monkeypatch):
    """pytest ends during the last report interval: the loop leaves at the cap
    without polling again, so the verdict has to come from one more poll."""
    class _Output:
        value = ""

        def reconfigure(self, **_kwargs):
            pass

        def write(self, text):
            self.value += text
            return len(text)

        def flush(self):
            pass

    clock = [0.0]

    class _Child:
        pid = 789

        def poll(self):
            # Still running until the clock reaches the cap, done from then on.
            return 0 if clock[0] >= ci_windows_tests.CAP_SECONDS else None

    def sleep(seconds):
        clock[0] += seconds

    output = _Output()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ci_windows_tests.sys, "argv", ["ci_windows_tests.py"])
    monkeypatch.setattr(ci_windows_tests.sys, "stdout", output)
    monkeypatch.setattr(ci_windows_tests, "_join_job", lambda: object())
    monkeypatch.setattr(ci_windows_tests, "_job_pids", lambda _job: [])
    monkeypatch.setattr(ci_windows_tests, "_runner_procs", lambda: "(none)")
    monkeypatch.setattr(ci_windows_tests.subprocess, "Popen", lambda *_args, **_kwargs: _Child())
    monkeypatch.setattr(ci_windows_tests.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(ci_windows_tests.time, "sleep", sleep)
    monkeypatch.setattr(ci_windows_tests.psutil, "virtual_memory", lambda: types.SimpleNamespace(percent=1, total=1 << 30))
    monkeypatch.setattr(ci_windows_tests.psutil, "cpu_percent", lambda: 1)
    monkeypatch.setattr(ci_windows_tests.psutil, "pids", lambda: [])
    monkeypatch.setattr(ci_windows_tests, "_stall_diagnostics", lambda _job: "")

    assert ci_windows_tests.main() == 0
    assert Path(ci_windows_tests.DONE).read_text() == "0"
    assert "pytest exit: 0" in output.value
    assert "still running at cap" not in output.value


class _Output:
    value = ""

    def reconfigure(self, **_kwargs):
        pass

    def write(self, text):
        self.value += text
        return len(text)

    def flush(self):
        pass


def _run_main_with_progress(monkeypatch, tmp_path, progress_at, ends_at, report_cost=0.0, diagnostics_error=None):
    """main() on a fake clock; `progress_at(t)` is the progress line at t.
    `report_cost` is how long each 60 s report takes."""
    clock = [0.0]
    diagnosed: list[str] = []

    class _Child:
        pid = 789

        def poll(self):
            return 0 if clock[0] >= ends_at else None

    def sleep(seconds):
        clock[0] += seconds

    output = _Output()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ci_windows_tests.sys, "argv", ["ci_windows_tests.py"])
    monkeypatch.setattr(ci_windows_tests.sys, "stdout", output)
    monkeypatch.setattr(ci_windows_tests, "_join_job", lambda: object())
    monkeypatch.setattr(ci_windows_tests, "_job_pids", lambda _job: [])
    monkeypatch.setattr(ci_windows_tests, "_runner_procs", lambda: "(none)")
    monkeypatch.setattr(ci_windows_tests.subprocess, "Popen", lambda *_args, **_kwargs: _Child())
    monkeypatch.setattr(ci_windows_tests.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(ci_windows_tests.time, "sleep", sleep)
    monkeypatch.setattr(ci_windows_tests.psutil, "virtual_memory", lambda: types.SimpleNamespace(percent=1, total=1 << 30))
    monkeypatch.setattr(ci_windows_tests.psutil, "cpu_percent", lambda: sleep(report_cost) or 1)
    monkeypatch.setattr(ci_windows_tests.psutil, "pids", lambda: [])
    monkeypatch.setattr(ci_windows_tests, "_progress", lambda: progress_at(clock[0]))

    def stall_diagnostics(_job):
        diagnosed.append(progress_at(clock[0]))
        if diagnostics_error is not None:
            raise diagnostics_error
        return "    host state"

    monkeypatch.setattr(ci_windows_tests, "_stall_diagnostics", stall_diagnostics)
    assert ci_windows_tests.main() == 0
    return diagnosed, output.value


def test_a_stuck_test_is_diagnosed_once_while_it_is_still_stuck(tmp_path, monkeypatch):
    """pytest-timeout exits right after its dump, so the host has to be read
    during the stall, not at the next 60 s report; and once per stuck test."""
    def progress_at(t):
        return "10 results; last: a.py::stuck" if t < 100 else "11 results; last: b.py::stuck"

    diagnosed, output = _run_main_with_progress(monkeypatch, tmp_path, progress_at, ends_at=300)

    assert diagnosed == ["10 results; last: a.py::stuck", "11 results; last: b.py::stuck"]
    assert "--- stalled 45s at: 10 results; last: a.py::stuck\n    host state" in output


def test_a_suite_that_keeps_moving_is_never_diagnosed(tmp_path, monkeypatch):
    diagnosed, _ = _run_main_with_progress(
        monkeypatch, tmp_path, lambda t: f"{int(t // 20)} results", ends_at=300
    )
    assert diagnosed == []


def test_timeout_dumps_come_out_whole_however_long():
    """The console used to show the last 200 lines, which cut the dump short
    and dropped the stuck threads (a writer inside sqlite COMMIT)."""
    marker = "+" * 35 + " Timeout " + "+" * 35 + "\n"
    stacks = [f"  frame {i}\n" for i in range(250)]
    lines = (
        [f"t{i} PASSED\n" for i in range(300)]
        + ["tests/test_db.py::test_writers " + marker]
        + stacks
        + [marker]
        + [f"after {i}\n" for i in range(10)]
    )

    dumps = ci_windows_tests._timeout_dumps(lines)

    assert dumps == ["tests/test_db.py::test_writers " + marker, *stacks, marker]
    assert ci_windows_tests._timeout_dumps(["t PASSED\n"]) == []


def test_diagnostics_that_raise_are_printed_and_never_decide_the_verdict(tmp_path, monkeypatch):
    diagnosed, output = _run_main_with_progress(
        monkeypatch, tmp_path, lambda t: "10 results; last: a.py::stuck", ends_at=300,
        diagnostics_error=RuntimeError("probe broke"),
    )

    assert len(diagnosed) == 1
    assert "diagnostics raised RuntimeError: probe broke" in output
    assert Path(ci_windows_tests.DONE).read_text() == "0"


def test_the_cap_is_judged_at_report_ticks_spaced_as_before(tmp_path, monkeypatch):
    """With the 60 s sleep, each report's own time pushed the next one later,
    so the last cap check fell past 1800 s. A suite ending in that slack
    passed then and has to pass now; the 5 s poll must not judge it sooner."""
    _, output = _run_main_with_progress(
        monkeypatch, tmp_path, lambda t: f"{int(t // 20)} results",
        ends_at=ci_windows_tests.CAP_SECONDS + 30, report_cost=2.0,
    )

    assert "pytest exit: 0" in output
    assert "still running at cap" not in output


@pytest.mark.parametrize("reaped", [True, False])
def test_a_probe_past_its_time_is_ended_with_its_children_and_never_waited_on_unbounded(monkeypatch, reaped):
    waits: list = []
    killed: list = []

    class _Probe:
        pid = 4321

        def communicate(self, timeout=None):
            waits.append(timeout)
            if len(waits) == 1 or not reaped:
                raise ci_windows_tests.subprocess.TimeoutExpired("powershell", timeout)
            return "partial\n", ""

        def kill(self):
            killed.append("powershell")

    class _Child:
        def kill(self):
            killed.append("child")

    monkeypatch.setattr(ci_windows_tests.subprocess, "Popen", lambda *_args, **_kwargs: _Probe())
    monkeypatch.setattr(
        ci_windows_tests.psutil, "Process",
        lambda pid: types.SimpleNamespace(children=lambda recursive: [_Child()]),
    )

    out = ci_windows_tests._host_probe()

    assert waits == [ci_windows_tests.PROBE_SECONDS, ci_windows_tests.PROBE_REAP_SECONDS]
    assert killed == ["child", "powershell"]
    assert out.startswith(f"host probe timed out after {ci_windows_tests.PROBE_SECONDS}s")
    assert ("partial" in out) is reaped


def test_a_stall_saves_py_spy_native_stacks_of_each_python(tmp_path, monkeypatch):
    """Neither watchdog speaks while another thread holds the GIL between two
    tests (2026-11-14), so a stall also reads py-spy's stacks from outside."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(ci_windows_tests.PY_SPY_ENV, "py-spy.exe")
    monkeypatch.delenv(ci_windows_tests.CDB_ENV, raising=False)
    names = {11: "python.exe", 12: "conhost.exe"}
    monkeypatch.setattr(ci_windows_tests.psutil, "Process", lambda pid: types.SimpleNamespace(name=lambda: names[pid]))
    calls = []

    class _Spy:
        def __init__(self, args, stdout, **_kwargs):
            calls.append(args)
            stdout.write(b"Thread 0x1 (idle): native frames\n")

        def wait(self, timeout=None):
            assert timeout == ci_windows_tests.STACK_SECONDS
            return 0

    monkeypatch.setattr(ci_windows_tests.subprocess, "Popen", _Spy)

    rows = ci_windows_tests._stack_dumps([11, 12])

    assert calls == [["py-spy.exe", "dump", "--pid", "11", "--native"]]
    assert len(rows) == 1 and rows[0].startswith("    py-spy 11: exit 0, stacks in ")
    saved = list((tmp_path / "test-results" / "ci").glob("py-spy-11-*.txt"))
    assert [p.read_text() for p in saved] == ["Thread 0x1 (idle): native frames\n"]


def test_without_py_spy_a_stall_reads_no_stacks(monkeypatch):
    monkeypatch.delenv(ci_windows_tests.PY_SPY_ENV, raising=False)
    monkeypatch.delenv(ci_windows_tests.CDB_ENV, raising=False)
    assert ci_windows_tests._stack_dumps([11]) == []


def test_a_stall_also_saves_cdb_stacks_of_every_native_thread(tmp_path, monkeypatch):
    """py-spy lists only threads with a Python thread state; the thread the
    stalled join waited on had none, so cdb walks the native ones too."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(ci_windows_tests.PY_SPY_ENV, raising=False)
    monkeypatch.setenv(ci_windows_tests.CDB_ENV, "cdb.exe")
    monkeypatch.setattr(ci_windows_tests.psutil, "Process", lambda pid: types.SimpleNamespace(name=lambda: "python.exe"))
    calls = []

    class _Cdb:
        def __init__(self, args, stdout, **_kwargs):
            calls.append(args)

        def wait(self, timeout=None):
            assert timeout == ci_windows_tests.CDB_SECONDS
            raise ci_windows_tests.subprocess.TimeoutExpired("cdb", timeout)

        def kill(self):
            calls.append("killed")

    monkeypatch.setattr(ci_windows_tests.subprocess, "Popen", _Cdb)

    rows = ci_windows_tests._stack_dumps([21])

    assert calls == [["cdb.exe", "-pv", "-p", "21", "-c", ci_windows_tests.CDB_COMMANDS], "killed"]
    assert rows[0].startswith(f"    cdb 21: exit killed after {ci_windows_tests.CDB_SECONDS}s, stacks in ")


def test_pytest_runs_with_its_temp_dir_on_the_runner_work_disk(tmp_path, monkeypatch):
    """TEMP stays on the runner's slow OS disk unless pytest is given RUNNER_TEMP's."""
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path / "runner-temp"))
    env = ci_windows_tests._pytest_env()
    expected = str(tmp_path / "runner-temp" / "pytest-temp")
    assert env["TEMP"] == env["TMP"] == expected
    assert Path(expected).is_dir()
    monkeypatch.delenv("RUNNER_TEMP")
    assert ci_windows_tests._pytest_env() is None


def test_main_starts_pytest_with_that_temp_dir(tmp_path, monkeypatch):
    seen = {}

    class _Child:
        pid = 789

        def poll(self):
            return 0

    def popen(*_args, **kwargs):
        seen.update(kwargs)
        return _Child()

    class _Output:
        def reconfigure(self, **_kwargs):
            pass

        def write(self, text):
            return len(text)

        def flush(self):
            pass

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path / "runner-temp"))
    monkeypatch.setattr(ci_windows_tests.sys, "argv", ["ci_windows_tests.py"])
    monkeypatch.setattr(ci_windows_tests.sys, "stdout", _Output())
    monkeypatch.setattr(ci_windows_tests, "_join_job", lambda: object())
    monkeypatch.setattr(ci_windows_tests, "_job_pids", lambda _job: [])
    monkeypatch.setattr(ci_windows_tests, "_runner_procs", lambda: "(none)")
    monkeypatch.setattr(ci_windows_tests.subprocess, "Popen", popen)
    monkeypatch.setattr(ci_windows_tests.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(ci_windows_tests.psutil, "virtual_memory", lambda: types.SimpleNamespace(percent=1, total=1 << 30))
    monkeypatch.setattr(ci_windows_tests.psutil, "cpu_percent", lambda: 1)
    monkeypatch.setattr(ci_windows_tests.psutil, "pids", lambda: [])
    monkeypatch.setattr(ci_windows_tests, "_stall_diagnostics", lambda _job: "")

    assert ci_windows_tests.main() == 0
    assert seen["env"]["TEMP"] == str(tmp_path / "runner-temp" / "pytest-temp")
