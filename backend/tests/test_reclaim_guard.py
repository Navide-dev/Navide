"""An idle pane's background work keeps it from the automatic reclaims (reclaim_guard).

The process trees below are the shapes measured or expected per platform; the
process table is faked, so every platform's tree runs on any host.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from typing import Any

import psutil
import pytest

from agent_team_backend import auto_reclaim as ar
from agent_team_backend import reclaim_guard as rg
from agent_team_backend.osplat.spec import ProcInfo


class FakeTree:
    """`pid -> (ppid, command)`, served the way osplat.process_tree does."""

    def __init__(self, rows: dict[int, tuple[int, str]]) -> None:
        self.rows = rows
        self.snapshots = 0

    def snapshot(self) -> dict[int, ProcInfo]:
        self.snapshots += 1
        return {pid: ProcInfo(ppid, pid, f"s{pid}") for pid, (ppid, _cmd) in self.rows.items()}

    def command_of(self, pid: int) -> str | None:
        row = self.rows.get(pid)
        return row[1] if row else ""


HOOK = "/bin/sh -c # agent-team-hook kind=rewake\nPORT=; { read -r PORT < '/x/backend-port'; }"

MAC = {
    100: (1, "/Applications/Navide.app/Contents/Resources/bin/Navide Pane.app/Contents/MacOS/navide-pane /bin/zsh -ilc claude"),
    101: (100, "claude --dangerously-skip-permissions --mcp-config /x.json"),
    102: (101, HOOK),
    103: (102, "curl -s http://127.0.0.1:4000/hooks/claude/rewake"),
    104: (101, "caffeinate -i -t 300"),
    105: (101, "/opt/homebrew/bin/python3 -I /Users/u/tools/coms-energy-mcp/server.py"),
    106: (101, "/bin/zsh -c source /Users/u/.claude/shell-snapshots/snapshot-zsh-1.sh && eval 'node perf.js'"),
    107: (106, "node perf.js"),
    108: (107, "/Users/u/Library/Caches/ms-playwright/chrome-headless-shell --headless"),
}

LINUX = {
    200: (1, "/usr/bin/bash -ilc claude"),
    201: (200, "node /usr/lib/node_modules/@anthropic-ai/claude-code/cli.js"),
    202: (201, "npm exec @modelcontextprotocol/server-filesystem /home/u"),
    203: (202, "sh -c server-filesystem /home/u"),
    204: (201, "bash -c 'pnpm test:run' < /dev/null"),
    205: (204, "node vitest"),
}

WINDOWS = {
    300: (4, "C:\\Users\\u\\.local\\bin\\claude.exe --mcp-config C:\\x.json"),
    301: (300, '"C:\\Program Files\\Git\\bin\\bash.exe" -c -l "python record.py"'),
    302: (301, "python.exe record.py"),
    303: (300, "cmd.exe /c npx -y @upstash/context7-mcp"),
    304: (303, "node.exe C:\\npm\\context7\\index.js"),
    305: (300, "powershell.exe -NoProfile -Command # agent-team-hook kind=rewake"),
    # A Codex pane in the same table: node launcher -> native binary -> shell.
    400: (4, "node.exe C:\\npm\\@openai\\codex\\bin\\codex.js"),
    401: (400, "C:\\npm\\@openai\\codex\\vendor\\codex.exe"),
    402: (401, "pwsh.exe -Command pnpm test:run"),
}


def work_of(rows: dict[int, tuple[int, str]], root: int) -> list[int]:
    tree = FakeTree(rows)
    return sorted(rg.work_pids(root, tree.snapshot(), tree.command_of))


def test_macos_background_shell_and_its_children_are_work_resident_processes_are_not() -> None:
    assert work_of(MAC, 100) == [106, 107, 108]


def test_macos_idle_claude_pane_has_no_work() -> None:
    idle = {pid: row for pid, row in MAC.items() if pid < 106}
    assert work_of(idle, 100) == []


def test_linux_login_shell_above_the_cli_and_npx_mcp_server_are_not_work() -> None:
    assert work_of(LINUX, 200) == [204, 205]


def test_windows_git_bash_is_work_cmd_npx_mcp_and_the_hook_are_not() -> None:
    assert work_of(WINDOWS, 300) == [301, 302]


def test_codex_shell_below_its_native_binary_is_work() -> None:
    assert work_of(WINDOWS, 400) == [402]


@pytest.mark.parametrize(("rows", "root", "work", "alive"), [
    (MAC, 100, 3, 8), (LINUX, 200, 2, 5), (WINDOWS, 300, 2, 5),
])
def test_probe_counts_work_and_every_live_descendant(rows, root, work, alive) -> None:
    found = rg.probe([root], process_tree=FakeTree(rows))
    assert found["probe_ok"] is True
    assert (found["work_count"], found["alive_count"]) == (work, alive)
    assert {p["pid"] for p in found["work"]} <= {p["pid"] for p in found["alive"]}


def test_probe_without_a_process_table_or_root_has_no_answer() -> None:
    assert rg.probe([100], process_tree=FakeTree({}))["probe_ok"] is False
    assert rg.probe([999], process_tree=FakeTree(MAC))["probe_ok"] is False


def test_the_report_names_ten_processes_with_secrets_masked_and_long_lines_cut() -> None:
    token = "ghp_" + "a" * 36
    rows = {
        1: (0, "claude"),
        2: (1, f"/bin/zsh -c GITHUB_TOKEN={token} ./run.sh " + "x" * 400),
        **{10 + n: (2, f"node job{n}.js") for n in range(14)},
    }
    found = rg.probe([1], process_tree=FakeTree(rows))
    assert found["work_count"] == 15 and len(found["work"]) == rg.REPORT_LIMIT
    first = found["work"][0]["command"]
    assert token not in first
    assert len(first) <= rg.COMMAND_LIMIT + 1
    assert "(+5 more)" in rg.describe(found["work"], found["work_count"])


class FakeSession:
    def __init__(self, pid: int) -> None:
        self.proc = type("P", (), {"pid": pid})()


class FakeTerminals:
    def __init__(self, panes: dict[str, int]) -> None:
        self.panes = panes

    def live_session_ids_for_pane(self, pane_id: str) -> list[str]:
        return [pane_id] if pane_id in self.panes else []

    def get(self, sid: str) -> FakeSession | None:
        return FakeSession(self.panes[sid]) if sid in self.panes else None

    def live_sessions(self) -> list[Any]:
        return [type("S", (), {"pane_id": p})() for p in self.panes]


def test_probe_pane_reads_the_panes_live_sessions() -> None:
    terminals = FakeTerminals({"p-mac": 100})
    assert rg.probe_pane("p-mac", terminals, process_tree=FakeTree(MAC))["work_count"] == 3

    # No live session under the pane's id or any former id: its CLI has ended,
    # so there is nothing left to keep it for.
    gone = rg.probe_pane("gone", terminals, process_tree=FakeTree(MAC))
    assert gone["probe_ok"] is True and gone["no_session"] is True
    assert gone["work_count"] == 0 and gone["alive_count"] == 0


def test_probe_pane_with_a_session_but_no_readable_tree_is_not_sure() -> None:
    # A live session whose process tree cannot be read is not an empty one:
    # the window keeps the pane for another round.
    terminals = FakeTerminals({"p-mac": 100})
    unreadable = rg.probe_pane("p-mac", terminals, process_tree=FakeTree({}))
    assert unreadable["probe_ok"] is False
    assert not unreadable.get("no_session")


def test_probe_pane_reaches_a_pty_reattached_under_a_former_pane_id(tmp_path) -> None:
    # A window reload gives the pane a fresh id, but the PTY it reattaches keeps
    # the id it was created with; only the alias table links the two. Probing by
    # the new id alone read "process tree unreadable" for every reattached pane.
    from agent_team_backend import agent_messaging

    agent_messaging._reset_for_test()
    try:
        ws = str(tmp_path)
        agent_messaging.register("pane-new", "worker", ws)
        agent_messaging.add_aliases("pane-new", ["p-mac"], ws)
        terminals = FakeTerminals({"p-mac": 100})
        # Every round after the reload, not only the first: the pane stays
        # under its new id for the rest of its life.
        for _ in range(3):
            found = rg.probe_pane("pane-new", terminals, process_tree=FakeTree(MAC))
            assert found["probe_ok"] is True
            assert found["work_count"] == 3
    finally:
        agent_messaging._reset_for_test()


def test_probe_pane_reaches_a_former_id_the_window_names() -> None:
    # The alias table only learns former ids from a pane registered for
    # messaging; the window always knows them and sends them with the probe.
    terminals = FakeTerminals({"p-mac": 100})
    for _ in range(3):
        found = rg.probe_pane("pane-new", terminals, former_pane_ids=["p-mac"], process_tree=FakeTree(MAC))
        assert found["probe_ok"] is True
        assert found["work_count"] == 3


def test_probe_pane_counts_a_session_named_twice_once(tmp_path) -> None:
    from agent_team_backend import agent_messaging

    agent_messaging._reset_for_test()
    try:
        ws = str(tmp_path)
        agent_messaging.register("pane-new", "worker", ws)
        agent_messaging.add_aliases("pane-new", ["p-mac"], ws)
        found = rg.probe_pane("pane-new", FakeTerminals({"p-mac": 100}), former_pane_ids=["p-mac", ""],
                              process_tree=FakeTree(MAC))
        assert found["work_count"] == 3
    finally:
        agent_messaging._reset_for_test()


@pytest.mark.asyncio
async def test_reclaim_probe_handler_passes_the_windows_former_ids(monkeypatch) -> None:
    from agent_team_backend import ws_handlers

    seen: dict[str, Any] = {}

    def fake_probe_pane(pane_id: str, terminals: Any, *, former_pane_ids: Any = ()) -> dict[str, Any]:
        seen["args"] = (pane_id, list(former_pane_ids))
        return {"probe_ok": True, "work": [], "alive": [], "work_count": 0, "alive_count": 0}

    monkeypatch.setattr(rg, "probe_pane", fake_probe_pane)
    sent: list[dict[str, Any]] = []

    class FakeWsSession:
        terminals = object()

        async def send_json(self, payload: dict[str, Any]) -> None:
            sent.append(payload)

    await ws_handlers.pane_reclaim_probe(
        FakeWsSession(), "m1", "pane.reclaim_probe",  # type: ignore[arg-type]
        {"pane_id": "pane-new", "former_pane_ids": ["pane-old", 7]},
    )
    assert seen["args"] == ("pane-new", ["pane-old"])
    assert sent and sent[0]["payload"]["probe_ok"] is True


def test_memory_auto_reclaim_skips_a_pane_with_live_work_and_records_it(monkeypatch) -> None:
    from agent_team_backend import app, error_ledger, osplat

    rows = {**MAC, **{pid: row for pid, row in WINDOWS.items() if pid in (400, 401)}}
    tree = FakeTree(rows)
    monkeypatch.setattr(osplat, "process_tree", tree)
    monkeypatch.setattr(app, "_TERMINALS", FakeTerminals({"busy": 100, "idle": 400}))
    monkeypatch.setattr(ar, "_DEFERRED_LOGGED", {})
    recorded: list[tuple[Any, ...]] = []
    monkeypatch.setattr(error_ledger, "record", lambda *a, **kw: recorded.append((a, kw)))

    held = asyncio.run(ar.panes_with_live_work(["busy", "idle"]))

    assert held == {"busy"}
    assert tree.snapshots == 1  # one table read for every pane
    (args, kw), = recorded
    assert args[2] == "reclaim.deferred" and kw == {"pane_id": "busy"}
    assert "node perf.js" in args[3]


def test_the_memory_check_keeps_the_history_of_a_reloaded_pane(monkeypatch, tmp_path) -> None:
    """R2-5: the live sessions carry the pane's id from before the reload; the
    history is kept under the id it has now, and pruning by the old id alone
    dropped it every round."""
    from agent_team_backend import agent_messaging, app, error_ledger, osplat

    agent_messaging._reset_for_test()
    try:
        ws = str(tmp_path)
        agent_messaging.register("pane-new", "worker", ws)
        agent_messaging.add_aliases("pane-new", ["pane-old"], ws)
        snap = FakeTree(MAC).snapshot()
        work = rg.WorkHistory()
        work.remember("pane-new", [107], snap)
        monkeypatch.setattr(rg, "WORK", work)
        monkeypatch.setattr(osplat, "process_tree", FakeTree(MAC))
        monkeypatch.setattr(app, "_TERMINALS", FakeTerminals({"pane-old": 100}))
        monkeypatch.setattr(ar, "_DEFERRED_LOGGED", {})
        monkeypatch.setattr(error_ledger, "record", lambda *a, **kw: None)

        asyncio.run(ar.panes_with_live_work(["someone-else"]))

        assert work.departed("pane-new", snap) == [107]
    finally:
        agent_messaging._reset_for_test()


def test_a_deferred_entry_names_the_window_that_holds_the_pane(monkeypatch) -> None:
    """0-2-54_155c0b n17 ②: entries from several windows looked like repeats."""
    from agent_team_backend import app, error_ledger, osplat

    monkeypatch.setattr(osplat, "process_tree", FakeTree(MAC))
    monkeypatch.setattr(app, "_TERMINALS", FakeTerminals({"busy": 100}))
    monkeypatch.setattr(ar, "_DEFERRED_LOGGED", {})
    recorded: list[tuple[Any, ...]] = []
    monkeypatch.setattr(error_ledger, "record", lambda *a, **kw: recorded.append((a, kw)))

    asyncio.run(ar.panes_with_live_work(["busy"], windows={"busy": "w-7f3a"}))

    (args, kw), = recorded
    assert args[2] == "reclaim.deferred" and kw == {"pane_id": "busy", "window": "w-7f3a"}


def test_the_auto_reclaim_tells_the_live_work_check_each_panes_window() -> None:
    class Win:
        def __init__(self, window_id: str) -> None:
            self.window_id = window_id

    class FakeWindows:
        async def candidates(self, idle_minutes: int) -> list[dict[str, Any]]:
            return [
                {"paneId": "a", "name": "a", "lastTouchedAt": 1.0, "window": Win("w-1")},
                {"paneId": "b", "name": "b", "lastTouchedAt": 2.0, "window": Win("w-2")},
            ]

        async def reclaim(self, window: Any, pane_ids: list[str], idle_minutes: int, reason: str) -> list[str]:
            return pane_ids

        async def any_window(self) -> Any:
            return None

    seen: list[dict[str, str] | None] = []

    async def live_work(ids: list[str], windows: dict[str, str] | None = None) -> set[str]:
        seen.append(windows)
        return set()

    async def none() -> set[str]:
        return set()

    r = ar.AutoReclaimer(FakeWindows(), settings=lambda: {}, live_count=lambda: 0, scheduled=none, live_work=live_work)
    asyncio.run(r.run(1, ar.REASON_PRESSURE, 10))
    assert seen == [{"a": "w-1", "b": "w-2"}]


def test_a_pane_held_by_live_work_is_passed_over_for_the_next_oldest() -> None:
    class FakeWindows:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self.rows = rows
            self.reclaims: list[tuple[Any, list[str], str]] = []

        async def candidates(self, idle_minutes: int) -> list[dict[str, Any]]:
            return [dict(r) for r in self.rows]

        async def reclaim(self, window: Any, pane_ids: list[str], idle_minutes: int, reason: str) -> list[str]:
            self.reclaims.append((window, list(pane_ids), reason))
            self.rows = [r for r in self.rows if r["paneId"] not in pane_ids]
            return pane_ids

        async def any_window(self) -> Any:
            return None

    def row(pane_id: str, touched: float) -> dict[str, Any]:
        return {"paneId": pane_id, "name": pane_id, "lastTouchedAt": touched, "window": "w1"}

    asked: list[list[str]] = []

    async def live_work(ids: list[str], windows: dict[str, str] | None = None) -> set[str]:
        asked.append(list(ids))
        return {"old"}

    async def none() -> set[str]:
        return set()

    windows = FakeWindows([row("old", 1.0), row("mid", 2.0), row("new", 3.0)])
    r = ar.AutoReclaimer(windows, settings=lambda: {}, live_count=lambda: 0, scheduled=none, live_work=live_work)
    asyncio.run(r.run(1, ar.REASON_PRESSURE, 10))

    assert [ids for _w, ids, _r in windows.reclaims] == [["mid"]]
    assert asked == [["old", "mid", "new"]]
    # Next round it is asked about again, not forgotten.
    asyncio.run(r.run(1, ar.REASON_PRESSURE, 10))
    assert asked[-1] == ["old", "new"]


# --- A shell left open with nothing to do (Codex unified exec keeps any
# process it started until it exits) does not hold the pane forever.

class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeCpu:
    """`pid -> (create_time, cpu seconds)`; a test moves the numbers."""

    def __init__(self, readings: dict[int, tuple[float, float]]) -> None:
        self.readings = readings

    def __call__(self, pid: int) -> tuple[float, float] | None:
        return self.readings.get(pid)


#: One idle resident shell per platform, below the CLI.
IDLE_SHELL = {
    "macos": ({
        500: (1, "/Applications/Navide.app/Contents/Resources/bin/Navide Pane.app/Contents/MacOS/navide-pane /bin/zsh -ilc codex"),
        501: (500, "/Users/u/.nvm/versions/node/v22/lib/node_modules/@openai/codex/vendor/aarch64-apple-darwin/codex/codex"),
        502: (501, "/bin/bash -i"),
    }, 500, 502),
    "linux": ({
        600: (1, "/usr/bin/bash -ilc codex"),
        601: (600, "/usr/lib/node_modules/@openai/codex/vendor/x86_64-unknown-linux-musl/codex/codex"),
        602: (601, "/bin/bash -i"),
    }, 600, 602),
    "windows": ({
        700: (4, "node.exe C:\\npm\\@openai\\codex\\bin\\codex.js"),
        701: (700, "C:\\npm\\@openai\\codex\\vendor\\codex.exe"),
        702: (701, '"C:\\Program Files\\Git\\bin\\bash.exe" -i'),
    }, 700, 702),
}


def rounds(rows, root, cpu: FakeCpu, clock: FakeClock, n: int, step: float = 60.0) -> list[int]:
    """`work_count` of `n` probes `step` seconds apart, sharing one history."""
    history = rg.ShellCpuHistory(clock=clock)
    out = []
    for _ in range(n):
        out.append(rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history)["work_count"])
        clock.now += step
    return out


@pytest.mark.parametrize("platform", sorted(IDLE_SHELL))
def test_an_idle_resident_shell_is_work_on_first_sight_then_released(platform) -> None:
    rows, root, shell = IDLE_SHELL[platform]
    cpu = FakeCpu({shell: (50.0, 0.02)})
    assert rounds(rows, root, cpu, FakeClock(), 3) == [1, 0, 0]


@pytest.mark.parametrize("platform", sorted(IDLE_SHELL))
def test_a_shell_spinning_a_while_loop_keeps_the_pane(platform) -> None:
    rows, root, shell = IDLE_SHELL[platform]
    cpu = FakeCpu({shell: (50.0, 0.0)})
    clock = FakeClock()
    history = rg.ShellCpuHistory(clock=clock)
    counts = []
    for n in range(4):
        cpu.readings[shell] = (50.0, 3.0 * n)  # CPU time grows every round
        counts.append(rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history)["work_count"])
        clock.now += 60
    assert counts == [1, 1, 1, 1]


@pytest.mark.parametrize("platform", sorted(IDLE_SHELL))
def test_a_shell_with_sleep_below_it_keeps_the_pane_however_quiet(platform) -> None:
    rows, root, shell = IDLE_SHELL[platform]
    rows = {**rows, 900: (shell, "sleep 600")}
    cpu = FakeCpu({shell: (50.0, 0.02), 900: (51.0, 0.0)})
    assert rounds(rows, root, cpu, FakeClock(), 4) == [2, 2, 2, 2]


def test_nested_idle_shells_are_released_only_when_every_one_is_quiet() -> None:
    rows, root, shell = IDLE_SHELL["macos"]
    rows = {**rows, 503: (shell, "/bin/zsh")}
    cpu = FakeCpu({shell: (50.0, 0.02), 503: (52.0, 0.0)})
    clock = FakeClock()
    history = rg.ShellCpuHistory(clock=clock)

    def count() -> int:
        n = rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history)["work_count"]
        clock.now += 60
        return n

    assert count() == 2
    cpu.readings[503] = (52.0, 1.0)  # the inner shell did something
    assert count() == 2
    assert count() == 0


def test_a_recycled_pid_is_a_new_shell_not_the_old_one_gone_quiet() -> None:
    rows, root, shell = IDLE_SHELL["linux"]
    cpu = FakeCpu({shell: (50.0, 0.5)})
    clock = FakeClock()
    history = rg.ShellCpuHistory(clock=clock)

    def count() -> int:
        n = rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history)["work_count"]
        clock.now += 60
        return n

    assert count() == 1
    # The shell exits and a new one gets its pid with the same CPU time so far.
    cpu.readings[shell] = (99.0, 0.5)
    assert count() == 1  # first sight of the new process
    assert count() == 0


def test_two_readings_too_close_together_do_not_call_a_shell_idle() -> None:
    rows, root, shell = IDLE_SHELL["macos"]
    cpu = FakeCpu({shell: (50.0, 0.02)})
    clock = FakeClock()
    assert rounds(rows, root, cpu, clock, 3, step=1.0) == [1, 1, 1]
    # The first reading stays the baseline, so once enough time passed it counts.
    history = rg.ShellCpuHistory(clock=clock)
    rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history)
    clock.now += 1
    rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history)
    clock.now += rg.MIN_SAMPLE_GAP_S
    assert rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history)["work_count"] == 0


def test_an_unreadable_cpu_time_counts_as_work() -> None:
    rows, root, _shell = IDLE_SHELL["windows"]
    assert rounds(rows, root, FakeCpu({}), FakeClock(), 3) == [1, 1, 1]


def test_readings_of_processes_gone_from_the_table_are_dropped() -> None:
    rows, root, shell = IDLE_SHELL["macos"]
    cpu = FakeCpu({shell: (50.0, 0.02)})
    clock = FakeClock()
    history = rg.ShellCpuHistory(clock=clock)
    rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history)
    gone = {pid: row for pid, row in rows.items() if pid != shell}
    rg.probe([root], process_tree=FakeTree(gone), cpu_of=cpu, history=history)
    clock.now += 60
    # Back in the table: no reading kept, so first sight again.
    assert rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history)["work_count"] == 1


def test_read_cpu_reads_this_process_and_misses_a_dead_pid() -> None:
    import os

    created, cpu = rg.read_cpu(os.getpid())
    assert created > 0 and cpu > 0
    assert rg.read_cpu(2 ** 22 + 12345) is None


# --- A shell running a command (`-c`, a script, `cmd /c`, `-Command`) is
# never idle, however quiet: `while :; do read x; done` or a loop whose
# `sleep` is not in the table (Git Bash on Windows) uses no CPU while it waits.

#: The command line of a shell, below the CLI of each platform, running a loop.
COMMAND_SHELLS = {
    "macos-c": ("macos", "/bin/bash -c while :; do read -r x <&3; done"),
    "macos-lc": ("macos", "/bin/zsh -lc 'while :; do sleep 3600; done'"),
    "linux-script": ("linux", "/bin/bash /home/u/loop.sh"),
    "linux-opts-then-c": ("linux", "/bin/bash --norc -o pipefail -c 'tail -f log'"),
    "windows-git-bash": ("windows", '"C:\\Program Files\\Git\\bin\\bash.exe" -c "while :; do sleep 3600; done"'),
    "windows-msys-bash": ("windows", '"C:\\Program Files\\Git\\usr\\bin\\bash.exe" --login -c "while :; do sleep 3600; done"'),
    "windows-cmd": ("windows", "cmd.exe /c ping -t localhost"),
    "windows-powershell": ("windows", "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command Start-Sleep 3600"),
    "windows-pwsh-file": ("windows", "pwsh -NoLogo -File C:\\loop.ps1"),
}


@pytest.mark.parametrize("case", sorted(COMMAND_SHELLS))
def test_a_quiet_shell_running_a_command_keeps_the_pane(case) -> None:
    platform, command = COMMAND_SHELLS[case]
    rows, root, shell = IDLE_SHELL[platform]
    rows = {**rows, shell: (rows[shell][0], command)}
    cpu = FakeCpu({shell: (50.0, 0.02)})
    assert rounds(rows, root, cpu, FakeClock(), 4) == [1, 1, 1, 1]


@pytest.mark.parametrize("command", [
    "/bin/bash",
    "/bin/bash -l",
    "/bin/bash --rcfile /tmp/rc -i",
    '"C:\\Program Files\\Git\\bin\\bash.exe" --login -i',
    "cmd.exe",
    "powershell.exe -NoLogo -NoExit -ExecutionPolicy Bypass",
])
def test_an_interactive_shell_left_quiet_is_still_released(command) -> None:
    rows, root, shell = IDLE_SHELL["linux"]
    rows = {**rows, shell: (rows[shell][0], command)}
    cpu = FakeCpu({shell: (50.0, 0.02)})
    assert rounds(rows, root, cpu, FakeClock(), 3) == [1, 0, 0]


def test_the_vm_git_bash_launcher_and_its_msys_bash_running_a_loop_keep_the_pane() -> None:
    # 0.2.54 Windows VM, verbatim from the reclaim.deferred entry: Git's
    # launcher and the MSYS bash it starts, both `-c`. sleep.exe is not in the
    # tree (its parent is an MSYS fork that has exited) and neither bash uses
    # CPU while it waits, which is how the pane was reclaimed a minute later.
    rows, root, launcher = IDLE_SHELL["windows"]
    rows = {
        **rows,
        launcher: (rows[launcher][0], '"C:\\Program Files\\Git\\bin\\bash.exe" -c "while :; do sleep 3600; done"'),
        703: (launcher, '"C:\\Program Files\\Git\\bin\\..\\usr\\bin\\bash.exe" -c "while :; do sleep 3600; done"'),
    }
    cpu = FakeCpu({launcher: (50.0, 0.0), 703: (50.1, 0.031)})
    assert rounds(rows, root, cpu, FakeClock(), 4) == [2, 2, 2, 2]


# --- Work the tree walk cannot reach (0-2-54_155c0b n17 ①) -----------------


class JobTree(FakeTree):
    """FakeTree on Windows: ``job_members`` lists the pane job's processes,
    ``starts`` overrides a pid's start time (default ``s<pid>``)."""

    def __init__(self, rows: dict[int, tuple[int, str]], jobs: dict[int, list[int]] | None = None,
                 starts: dict[int, str] | None = None) -> None:
        super().__init__(rows)
        self.jobs = jobs
        self.starts = starts or {}

    def snapshot(self) -> dict[int, ProcInfo]:
        self.snapshots += 1
        return {pid: ProcInfo(ppid, pid, self.starts.get(pid, f"s{pid}")) for pid, (ppid, _c) in self.rows.items()}

    def job_members(self, pid: int) -> list[int] | None:
        return None if self.jobs is None else self.jobs.get(pid)


class Rounds:
    """Probes of one pane ``step`` seconds apart, sharing every history."""

    def __init__(self, cpu: dict[int, tuple[float, float]] | None = None, pane: str = "p", root: int = 100,
                 io: dict[int, tuple[float, int]] | None = None) -> None:
        self.clock = FakeClock()
        self.cpu = FakeCpu(cpu or {})
        # Always fake: the real read_io would read whatever runs under these
        # pids on the test host.
        self.io = FakeCpu(io or {})
        self.history = rg.ShellCpuHistory(clock=self.clock)
        self.work_history = rg.WorkHistory()
        self.terminals = FakeTerminals({pane: root})
        self.pane = pane

    def probe(self, tree: FakeTree, step: float = 60.0) -> dict[str, Any]:
        found = rg.probe_pane(self.pane, self.terminals, process_tree=tree, cpu_of=self.cpu,
                              history=self.history, work_history=self.work_history, io_of=self.io)
        self.clock.now += step
        return found


def work_set(found: dict[str, Any]) -> set[int]:
    return {p["pid"] for p in found["work"]}


# Windows never reparents: a process whose parent exited shows ppid 0, so the
# walk from the CLI cannot reach it. It is still in the pane's job.
WIN_ROOT = {pid: row for pid, row in WINDOWS.items() if pid < 400}
WIN_RECORDING = {**WIN_ROOT, 310: (301, "python.exe record.py --minutes 40")}
WIN_ORPHANED = {**WIN_ROOT, 310: (0, "python.exe record.py --minutes 40")}
JOB_300 = [300, 301, 302, 303, 304, 305, 310]


def test_a_job_member_never_seen_in_the_tree_is_not_work() -> None:
    """A job has no breakaway: every daemon a tool starts (gpg-agent, a build
    server) stays in it, and on first sight outside the tree it is one of those
    far more often than it is the pane's work (review S1)."""
    found = Rounds({310: (1.0, 0.0)}, root=300).probe(JobTree(WIN_ORPHANED, {300: JOB_300}))
    assert work_set(found) == {301, 302}
    assert 310 in {p["pid"] for p in found["alive"]}


def test_work_that_left_the_tree_keeps_the_pane_while_it_uses_cpu() -> None:
    r = Rounds({310: (1.0, 0.0)}, root=300)
    assert 310 in work_set(r.probe(JobTree(WIN_RECORDING, {300: JOB_300})))
    for n in range(1, 4):
        r.cpu.readings[310] = (1.0, 5.0 * n)
        assert 310 in work_set(r.probe(JobTree(WIN_ORPHANED, {300: JOB_300})))


def _detached(rows: dict[int, tuple[int, str]], command: str = "node perf.js") -> dict[int, tuple[int, str]]:
    """MAC after its background shell 106 exited: 107 went to launchd (ppid 1)."""
    out = {pid: row for pid, row in rows.items() if pid != 106}
    out[107] = (1, command)
    return out


def test_a_running_nohup_job_keeps_the_pane_and_is_released_once_gone() -> None:
    r = Rounds({107: (1.0, 0.0), 108: (1.0, 0.0)})
    assert r.probe(JobTree(MAC))["work_count"] == 3
    for n in range(1, 4):
        r.cpu.readings[107] = (1.0, 2.0 * n)
        assert work_set(r.probe(JobTree(_detached(MAC)))) >= {107}
    gone = {pid: row for pid, row in _detached(MAC).items() if pid not in (107, 108)}
    assert r.probe(JobTree(gone))["work_count"] == 0


def test_work_that_left_the_tree_before_a_reload_still_holds_the_pane() -> None:
    """R2-5: a worker that left the tree was known under the pane's old id. The
    reloaded window probes under the new id, and the history has to follow it,
    or the worker reads as nothing running and the reclaim ends it."""
    r = Rounds({107: (1.0, 0.0), 108: (1.0, 0.0)})
    assert r.probe(JobTree(MAC))["work_count"] == 3  # known under "p"
    for n in range(1, 4):
        r.cpu.readings[107] = (1.0, 2.0 * n)
        found = rg.probe_pane("p-reloaded", r.terminals, former_pane_ids=["p"],
                              process_tree=JobTree(_detached(MAC)), cpu_of=r.cpu,
                              history=r.history, work_history=r.work_history, io_of=r.io)
        r.clock.now += 60.0
        assert 107 in work_set(found)


def test_an_idle_adopted_daemon_does_not_hold_the_pane() -> None:
    """A build daemon the job started outlives it and sits quiet (review S2)."""
    r = Rounds({107: (1.0, 3.0), 108: (1.0, 0.5)})
    r.probe(JobTree(MAC))
    assert r.probe(JobTree(_detached(MAC)))["work_count"] == 0


def test_work_outside_the_tree_that_goes_quiet_and_busy_again_is_kept_again() -> None:
    """Review S6: a script waiting on the network is quiet for a round, then
    works again. Quiet is not gone: it stays known while it lives."""
    r = Rounds({107: (1.0, 0.0), 108: (1.0, 0.0)})
    r.probe(JobTree(MAC))
    assert 107 not in work_set(r.probe(JobTree(_detached(MAC))))
    assert 107 not in work_set(r.probe(JobTree(_detached(MAC))))
    r.cpu.readings[107] = (1.0, 4.0)
    assert 107 in work_set(r.probe(JobTree(_detached(MAC))))
    gone = {pid: row for pid, row in _detached(MAC).items() if pid not in (107, 108)}
    r.probe(JobTree(gone))
    assert r.work_history.departed("p", JobTree(_detached(MAC)).snapshot()) == []


def test_a_timer_ticking_outside_the_tree_does_not_hold_the_pane() -> None:
    """Review S7: a nohup dev server or esbuild service wakes on a timer and
    uses a little CPU every round, far below a running job."""
    r = Rounds({107: (1.0, 0.0), 108: (1.0, 0.0)})
    r.probe(JobTree(MAC))
    for n in range(1, 5):
        r.cpu.readings[107] = (1.0, 0.2 * n)  # 0.2 s a minute: 0.33% of a core
        assert 107 not in work_set(r.probe(JobTree(_detached(MAC))))


def test_a_build_running_outside_the_tree_holds_the_pane() -> None:
    r = Rounds({107: (1.0, 0.0), 108: (1.0, 0.0)})
    r.probe(JobTree(MAC))
    for n in range(1, 5):
        r.cpu.readings[107] = (1.0, 30.0 * n)  # half a core
        assert 107 in work_set(r.probe(JobTree(_detached(MAC))))


def test_a_tree_shell_using_a_little_cpu_still_holds_the_pane() -> None:
    """In the tree the old rule stands: any CPU since the last reading is work."""
    rows, root, shell = IDLE_SHELL["linux"]
    cpu = FakeCpu({shell: (50.0, 0.0)})
    clock = FakeClock()
    history = rg.ShellCpuHistory(clock=clock)
    counts = []
    for n in range(3):
        cpu.readings[shell] = (50.0, 0.01 * n)
        counts.append(rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history)["work_count"])
        clock.now += 60
    assert counts == [1, 1, 1]


def test_a_slow_download_outside_the_tree_holds_the_pane_by_its_io() -> None:
    """Review S9: a slow download, an ssh waiting on its socket, rsync or a
    docker pull uses almost no CPU but keeps moving bytes."""
    r = Rounds({107: (1.0, 0.0), 108: (1.0, 0.0)}, io={107: (1.0, 0)})
    r.probe(JobTree(MAC))
    for n in range(1, 4):
        r.io.readings[107] = (1.0, 20_000 * 60 * n)  # 20 KB/s, probes a minute apart
        assert 107 in work_set(r.probe(JobTree(_detached(MAC))))
    # Bytes stop moving and CPU stays flat: released.
    assert 107 not in work_set(r.probe(JobTree(_detached(MAC))))


def test_a_heartbeat_log_outside_the_tree_does_not_hold_the_pane() -> None:
    """Review S11: Windows counts console and pipe writes too, and a dev
    server's heartbeat line is a few dozen bytes a round."""
    r = Rounds({107: (1.0, 0.0), 108: (1.0, 0.0)}, io={107: (1.0, 0)})
    r.probe(JobTree(MAC))
    for n in range(1, 4):
        r.io.readings[107] = (1.0, 60 * n)
        assert 107 not in work_set(r.probe(JobTree(_detached(MAC))))


def test_without_io_readings_the_cpu_alone_decides() -> None:
    r = Rounds({107: (1.0, 0.0), 108: (1.0, 0.0)}, io={})
    r.probe(JobTree(MAC))
    assert 107 not in work_set(r.probe(JobTree(_detached(MAC))))


def test_read_io_answers_none_where_io_counters_cannot_be_read(monkeypatch) -> None:
    import os

    import psutil

    own = rg.read_io(os.getpid())
    assert own is None or (isinstance(own[0], float) and own[1] >= 0)
    assert rg.read_io(2**22 + 12345) is None

    class NoIo:  # macOS: psutil.Process has no io_counters at all
        def __init__(self, pid: int) -> None:
            pass

        def create_time(self) -> float:
            return 1.0

    monkeypatch.setattr(psutil, "Process", NoIo)
    assert rg.read_io(1) is None

    class Counters:
        read_bytes, write_bytes = 4096, 0
        read_chars, write_chars = 900_000, 100_000

    class LinuxIo(NoIo):  # Linux: *_chars count sockets and pipes, *_bytes only storage
        def io_counters(self):
            return Counters()

    monkeypatch.setattr(psutil, "Process", LinuxIo)
    assert rg.read_io(1) == (1.0, 1_000_000)

    class StorageOnly:
        read_bytes, write_bytes = 4096, 512

    class WindowsIo(NoIo):  # no *_chars: read_bytes / write_bytes
        def io_counters(self):
            return StorageOnly()

    monkeypatch.setattr(psutil, "Process", WindowsIo)
    assert rg.read_io(1) == (1.0, 4608)

    class Denied(NoIo):
        def io_counters(self):
            raise psutil.AccessDenied(1)

    monkeypatch.setattr(psutil, "Process", Denied)
    assert rg.read_io(1) is None


def test_a_reading_from_before_a_long_sleep_is_too_old_to_judge() -> None:
    """Review S10: Windows' monotonic clock counts sleep, so the first probe
    after waking spreads a little CPU over hours and called live work quiet."""
    r = Rounds({107: (1.0, 0.0), 108: (1.0, 0.0)})
    r.probe(JobTree(MAC), step=8 * 3600)
    r.cpu.readings[107] = (1.0, 30.0)  # busy since waking, 0.1% over 8 hours
    assert 107 in work_set(r.probe(JobTree(_detached(MAC))))
    # The next round judges on a fresh reading.
    assert 107 not in work_set(r.probe(JobTree(_detached(MAC))))


@pytest.mark.parametrize("command", [
    "/opt/homebrew/bin/gpg-agent --homedir /Users/u/.gnupg --use-standard-socket --daemon",
    "/opt/homebrew/libexec/keyboxd --homedir /Users/u/.gnupg --daemon",
    "/usr/bin/ssh-agent -l",
    "/usr/local/libexec/git-core/git fsmonitor--daemon run --detach",
    "/usr/bin/java -Xmx512m -cp gradle-launcher.jar org.gradle.launcher.daemon.bootstrap.GradleDaemon 8.10",
    "/opt/android/platform-tools/adb -L tcp:5037 fork-server server --reply-fd 4",
    "node /x/node_modules/nx/src/daemon/server/start.js",
    "bazel(x) -server -Xverify:none -jar /x/A-server.jar",
    "C:\\Program Files\\dotnet\\dotnet.exe C:\\sdk\\Roslyn\\bincore\\VBCSCompiler.dll -pipename:x",
    "C:\\Windows\\Microsoft.NET\\Framework64\\v4.0.30319\\MSBuild.exe /nologo /nodemode:1 /nodeReuse:true",
    "C:\\Windows\\System32\\conhost.exe 0xffffffff -ForceV1",
    "C:\\Program Files\\WindowsApps\\Microsoft.WindowsTerminal\\OpenConsole.exe --headless",
    "C:\\Windows\\System32\\WerFault.exe -u -p 310 -s 1234",
    "C:\\Windows\\System32\\WerFaultSecure.exe -u -p 310",
])
def test_a_daemon_that_left_the_tree_never_holds_the_pane_however_busy(command) -> None:
    r = Rounds({107: (1.0, 0.0)})
    rows = {**MAC, 107: (106, command)}
    r.probe(JobTree(rows))
    r.cpu.readings[107] = (1.0, 9.0)
    assert 107 not in work_set(r.probe(JobTree(_detached(rows, command))))


def test_a_recycled_pid_is_not_last_rounds_work() -> None:
    r = Rounds()
    r.probe(JobTree(MAC))
    assert r.probe(JobTree(_detached(MAC), starts={107: "other", 108: "other"}))["work_count"] == 0


def test_work_is_remembered_per_pane() -> None:
    r = Rounds()
    r.probe(JobTree(MAC))
    other = rg.probe_pane("q", FakeTerminals({"q": 100}), process_tree=JobTree(_detached(MAC)),
                          cpu_of=r.cpu, history=r.history, work_history=r.work_history)
    assert other["work_count"] == 0


def test_a_closed_panes_remembered_work_is_dropped() -> None:
    hist = rg.WorkHistory()
    snap = JobTree(MAC).snapshot()
    hist.remember("p", [107], snap)
    hist.remember("q", [107], snap)
    hist.prune({"q"})
    assert hist.departed("p", snap) == [] and hist.departed("q", snap) == [107]
    rg.probe_pane("q", FakeTerminals({}), process_tree=JobTree(MAC), work_history=hist)
    assert hist.departed("q", snap) == []


# --- reclaim.deferred is written once per pane and work, not every round (S4).


def test_a_pane_kept_for_the_same_work_is_recorded_once(monkeypatch) -> None:
    from agent_team_backend import app, error_ledger, osplat

    tree = FakeTree(MAC)
    monkeypatch.setattr(osplat, "process_tree", tree)
    monkeypatch.setattr(app, "_TERMINALS", FakeTerminals({"busy": 100}))
    monkeypatch.setattr(ar, "_DEFERRED_LOGGED", {})
    recorded: list[tuple[Any, ...]] = []
    monkeypatch.setattr(error_ledger, "record", lambda *a, **kw: recorded.append((a, kw)))

    for _ in range(3):
        assert asyncio.run(ar.panes_with_live_work(["busy"])) == {"busy"}
    assert len(recorded) == 1
    tree.rows = {**MAC, 109: (106, "python3 other.py")}
    asyncio.run(ar.panes_with_live_work(["busy"]))
    assert len(recorded) == 2
    # Released, then held again: news again.
    tree.rows = {pid: row for pid, row in MAC.items() if pid < 106}
    assert asyncio.run(ar.panes_with_live_work(["busy"])) == set()
    tree.rows = MAC
    asyncio.run(ar.panes_with_live_work(["busy"]))
    assert len(recorded) == 3


def test_work_whose_pids_keep_changing_is_recorded_once(monkeypatch) -> None:
    """Review S5: make -j8 or vitest workers start new pids every round; the
    same programs are the same work."""
    from agent_team_backend import app, error_ledger, osplat

    def build(first: int) -> dict[int, tuple[int, str]]:
        rows = {pid: row for pid, row in MAC.items() if pid < 106}
        rows[106] = (101, "/bin/zsh -c make -j8")
        rows[107] = (106, "make -j8")
        rows.update({first + n: (107, f"cc -c src/f{first + n}.c") for n in range(8)})
        return rows

    tree = FakeTree(build(1000))
    monkeypatch.setattr(osplat, "process_tree", tree)
    monkeypatch.setattr(app, "_TERMINALS", FakeTerminals({"busy": 100}))
    monkeypatch.setattr(ar, "_DEFERRED_LOGGED", {})
    recorded: list[tuple[Any, ...]] = []
    monkeypatch.setattr(error_ledger, "record", lambda *a, **kw: recorded.append((a, kw)))

    for first in (1000, 2000, 3000):
        tree.rows = build(first)
        assert asyncio.run(ar.panes_with_live_work(["busy"])) == {"busy"}
    assert len(recorded) == 1


def test_the_same_programs_running_other_work_are_not_written_again(monkeypatch) -> None:
    """By design (review S5): the deferred entry is keyed on program names, so
    a pane that moves from one node script to another, or from one test file to
    the next, is not written again. The entry says the pane is held and by what
    kind of work; following each script is the pids' job, not the ledger's."""
    from agent_team_backend import app, error_ledger, osplat

    tree = FakeTree(MAC)
    monkeypatch.setattr(osplat, "process_tree", tree)
    monkeypatch.setattr(app, "_TERMINALS", FakeTerminals({"busy": 100}))
    monkeypatch.setattr(ar, "_DEFERRED_LOGGED", {})
    recorded: list[tuple[Any, ...]] = []
    monkeypatch.setattr(error_ledger, "record", lambda *a, **kw: recorded.append((a, kw)))

    asyncio.run(ar.panes_with_live_work(["busy"]))
    tree.rows = {**MAC, 107: (106, "node other.js")}
    asyncio.run(ar.panes_with_live_work(["busy"]))
    assert len(recorded) == 1


def test_probe_pane_says_how_long_the_pty_has_been_quiet() -> None:
    # The window's own clock stops when it is not taking output; the backend's
    # does not, and a rescue asks it before restarting a "hung" pane.
    class Timed(FakeTerminals):
        def output_idle_s(self, session_ids: list[str]) -> float | None:
            return 12.5 if session_ids == ["p-mac"] else None

    assert rg.probe_pane("p-mac", Timed({"p-mac": 100}), process_tree=FakeTree(MAC))["output_idle_s"] == 12.5
    assert rg.probe_pane("p-mac", FakeTerminals({"p-mac": 100}), process_tree=FakeTree(MAC))["output_idle_s"] is None


@pytest.mark.skipif(sys.platform == "win32", reason="an ended process is never left behind there")
def test_an_ended_child_a_hung_cli_never_collected_is_at_rest():
    """A hung Claude cannot collect the `caffeinate` it started, which ends by itself. psutil cannot read the CPU of
    such a process; taken for a busy one, it kept the hung pane from ever being reopened."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        deadline = time.monotonic() + 20
        while psutil.Process(child.pid).status() != psutil.STATUS_ZOMBIE and time.monotonic() < deadline:
            time.sleep(0.02)
        assert psutil.Process(child.pid).status() == psutil.STATUS_ZOMBIE
        assert rg.TreeCpu(clock=FakeClock()).quiet(child.pid, rg.read_cpu) is True
    finally:
        child.wait()
    # Collected: the pid is gone, and what cannot be read is still not called quiet.
    assert rg.TreeCpu(clock=FakeClock()).quiet(child.pid, rg.read_cpu) is False


def test_a_running_process_whose_cpu_cannot_be_read_still_counts_as_busy():
    tree = FakeTree({os.getpid(): (1, "claude")})
    tree_cpu, history = rg.TreeCpu(clock=(clock := FakeClock())), rg.ShellCpuHistory(clock=clock)
    for _ in range(3):
        got = rg.probe([os.getpid()], process_tree=tree, cpu_of=lambda _pid: None, history=history, tree_cpu=tree_cpu)
        assert got["cpu_quiet"] is False
        clock.now += 60


def cpu_quiet_rounds(cpu: FakeCpu, clock: FakeClock, steps: list[float]) -> list[bool]:
    """`cpu_quiet` of a probe after each step (seconds), sharing one TreeCpu."""
    rows, root, _shell = IDLE_SHELL["macos"]
    tree_cpu = rg.TreeCpu(clock=clock)
    history = rg.ShellCpuHistory(clock=clock)
    out = []
    for step in steps:
        clock.now += step
        out.append(rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history, tree_cpu=tree_cpu)["cpu_quiet"])
    return out


def test_a_cli_tree_at_rest_reads_quiet_from_its_second_reading() -> None:
    cpu = FakeCpu({500: (1.0, 2.0), 501: (1.0, 30.0), 502: (1.0, 0.5)})
    assert cpu_quiet_rounds(cpu, FakeClock(), [0, 60, 60]) == [False, True, True]


def test_a_cli_still_thinking_is_not_quiet() -> None:
    cpu = FakeCpu({500: (1.0, 2.0), 501: (1.0, 30.0), 502: (1.0, 0.5)})
    clock = FakeClock()
    tree_cpu = rg.TreeCpu(clock=clock)
    assert tree_cpu.quiet(501, cpu) is False
    clock.now += 60
    cpu.readings[501] = (1.0, 30.0 + 60 * rg.ACTIVE_CPU_SHARE)
    assert tree_cpu.quiet(501, cpu) is False
    clock.now += 60
    cpu.readings[501] = (1.0, 30.0 + 60 * rg.ACTIVE_CPU_SHARE + 0.1)
    assert tree_cpu.quiet(501, cpu) is True


def test_an_unreadable_process_or_a_reading_too_old_is_not_quiet() -> None:
    cpu = FakeCpu({500: (1.0, 2.0), 501: (1.0, 30.0)})
    assert cpu_quiet_rounds(cpu, FakeClock(), [0, 60]) == [False, False]
    full = FakeCpu({500: (1.0, 2.0), 501: (1.0, 30.0), 502: (1.0, 0.5)})
    assert cpu_quiet_rounds(full, FakeClock(), [0, rg.STALE_READING_S + 1, 60]) == [False, False, True]


def test_a_reading_asked_again_too_soon_repeats_the_last_answer() -> None:
    cpu = FakeCpu({500: (1.0, 2.0), 501: (1.0, 30.0), 502: (1.0, 0.5)})
    assert cpu_quiet_rounds(cpu, FakeClock(), [0, 1, 60, 1]) == [False, False, True, True]


def test_a_recycled_pid_starts_over_as_not_quiet() -> None:
    clock = FakeClock()
    tree_cpu = rg.TreeCpu(clock=clock)
    cpu = FakeCpu({501: (1.0, 30.0)})
    tree_cpu.quiet(501, cpu)
    clock.now += 60
    assert tree_cpu.quiet(501, cpu) is True
    cpu.readings[501] = (2.0, 0.0)
    clock.now += 60
    assert tree_cpu.quiet(501, cpu) is False


def test_one_busy_process_anywhere_in_the_tree_keeps_it_from_reading_quiet() -> None:
    # The shell below the CLI spins while the CLI itself rests: not quiet. Every
    # process is still read that round, so once the shell rests too the next
    # round already reads the whole tree quiet.
    cpu = FakeCpu({500: (1.0, 2.0), 501: (1.0, 30.0), 502: (1.0, 0.5)})
    clock = FakeClock()
    rows, root, _shell = IDLE_SHELL["macos"]
    tree_cpu = rg.TreeCpu(clock=clock)
    history = rg.ShellCpuHistory(clock=clock)

    def quiet() -> bool:
        return rg.probe([root], process_tree=FakeTree(rows), cpu_of=cpu, history=history, tree_cpu=tree_cpu)["cpu_quiet"]

    assert quiet() is False
    clock.now += 60
    cpu.readings[502] = (1.0, 0.5 + 30.0)
    assert quiet() is False
    clock.now += 60
    assert quiet() is True
