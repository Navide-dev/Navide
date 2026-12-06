"""stuck_child_watch: a notice only after the timeout without CPU progress,
once per process, never a signal, and never a name match. Sessions, the
process probe and the clock are fakes."""

from __future__ import annotations

import asyncio
import os
import signal
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_team_backend import resource_limits, stuck_child_watch
from agent_team_backend.stuck_child_watch import ProcFacts

ROOT = 100
T0 = 1_000_000.0


class Harness:
    def __init__(self, *, timeout: int = 20, agent_key: str = "claude",
                 store: dict[str, object] | None = None) -> None:
        self.now = 5000.0
        self.timeout = timeout
        self.sent: list[tuple[str, str]] = []
        self.listening: set[int] = set()
        self.session = SimpleNamespace(
            pane_id="pane-1", agent_key=agent_key, closed=False,
            proc=SimpleNamespace(pid=ROOT), descendants={},
        )
        self.facts: dict[int, ProcFacts] = {ROOT: ProcFacts(1, T0, 50.0, ("claude",))}
        self.store: dict[str, object] = {} if store is None else store

        async def send(pane_id: str, text: str) -> None:
            self.sent.append((pane_id, text))

        self.watch = stuck_child_watch.StuckChildWatch(
            sessions=lambda: [self.session],
            probe=lambda pids: {p: self.facts[p] for p in pids if p in self.facts},
            listening=lambda pid: pid in self.listening,
            send=send,
            timeout_minutes=lambda: self.timeout,
            monotonic=lambda: self.now,
            load_noticed=lambda: list(self.store.get("noticed", [])),
            save_noticed=lambda rows: self.store.__setitem__("noticed", list(rows)),
        )

    def child(self, pid: int, *, ident: str = "", cpu: float = 1.0, started: float = T0 + 600,
              argv: tuple[str, ...] = ("node", "script.js"), ppid: int = ROOT) -> None:
        self.session.descendants[pid] = ident or f"start-{pid}"
        self.facts[pid] = ProcFacts(ppid, started, cpu, argv)

    def tick(self, minutes: float = 1) -> None:
        self.now += minutes * 60
        asyncio.run(self.watch.run_once())


def test_no_notice_before_the_timeout() -> None:
    h = Harness()
    h.child(200)
    for _ in range(20):
        h.tick()
    assert h.sent == []  # first sighting at minute 1, so 19 minutes stalled so far
    h.tick()
    assert len(h.sent) == 1


def test_notice_names_pid_and_summary_and_goes_to_the_starting_pane() -> None:
    h = Harness()
    h.child(200, argv=("/usr/local/bin/node", "--inspect", "/work/scripts/ego-run.js", "--token=abc"))
    for _ in range(25):
        h.tick()
    [(pane, text)] = h.sent
    assert pane == "pane-1"
    assert "PID 200" in text
    assert "node ego-run.js" in text
    assert "abc" not in text and "--token" not in text and "/work" not in text


def test_notices_only_once_per_process() -> None:
    h = Harness()
    h.child(200)
    for _ in range(120):
        h.tick()
    assert len(h.sent) == 1


def test_cpu_progress_restarts_the_window() -> None:
    h = Harness()
    h.child(200, cpu=1.0)
    for minute in range(60):
        if minute % 10 == 0:  # a watch-mode build every 10 minutes
            h.facts[200] = replace(h.facts[200], cpu_s=h.facts[200].cpu_s + 5.0)
        h.tick()
    assert h.sent == []


def test_listening_server_is_left_alone() -> None:
    h = Harness()
    h.child(200)
    h.listening.add(200)
    for _ in range(60):
        h.tick()
    assert h.sent == []


def test_startup_helpers_and_the_cli_itself_are_left_alone() -> None:
    h = Harness()
    h.child(200, started=T0 + 5)  # an MCP server the CLI starts with itself
    h.session.descendants[ROOT] = "start-root"
    for _ in range(60):
        h.tick()
    assert h.sent == []


def test_terminal_panes_are_never_told() -> None:
    h = Harness(agent_key="terminal")
    h.child(200)
    for _ in range(60):
        h.tick()
    assert h.sent == []


def test_off_when_timeout_is_zero() -> None:
    h = Harness(timeout=0)
    h.child(200)
    for _ in range(60):
        h.tick()
    assert h.sent == []


def test_recycled_pid_is_a_new_process() -> None:
    h = Harness()
    h.child(200, ident="first")
    for _ in range(25):
        h.tick()
    assert len(h.sent) == 1
    h.child(200, ident="second")
    for _ in range(25):
        h.tick()
    assert len(h.sent) == 2


def test_probe_failure_does_not_reset_once_only() -> None:
    h = Harness()
    h.child(200)
    for _ in range(25):
        h.tick()
    root = h.facts.pop(ROOT)
    h.tick()  # the probe cannot read the pane this scan
    h.facts[ROOT] = root
    for _ in range(25):
        h.tick()
    assert len(h.sent) == 1


def test_identity_not_name_decides_what_is_watched() -> None:
    """Two processes with the same command line: only the one recorded as
    this pane's descendant is watched; the other is never looked at."""
    h = Harness()
    h.child(200, argv=("node", "dev.js"))
    h.facts[300] = ProcFacts(1, T0 + 600, 1.0, ("node", "dev.js"))  # same name, not ours
    probed: list[int] = []
    real_probe = h.watch._probe

    def spy(pids: list[int]) -> dict[int, ProcFacts]:
        probed.extend(pids)
        return real_probe(pids)

    h.watch._probe = spy
    for _ in range(25):
        h.tick()
    assert 300 not in probed
    [(_, text)] = h.sent
    assert "PID 200" in text and "PID 300" not in text


def test_never_signals_a_process(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, tuple]] = []
    for name in ("kill", "killpg"):
        if hasattr(os, name):
            monkeypatch.setattr(os, name, lambda *a, _n=name: calls.append((_n, a)))
    h = Harness()
    h.child(200)
    for _ in range(60):
        h.tick()
    assert len(h.sent) == 1
    assert calls == []
    assert not hasattr(stuck_child_watch, "signal")
    assert signal  # the module under test never imports it


def test_timeout_setting_default_off_and_bounds() -> None:
    key = resource_limits.STUCK_CHILD_TIMEOUT_KEY
    assert resource_limits.stuck_child_timeout_minutes({}) == 20
    assert resource_limits.stuck_child_timeout_minutes({key: 0}) == 0
    assert resource_limits.stuck_child_timeout_minutes({key: "45"}) == 45
    assert resource_limits.stuck_child_timeout_minutes({key: "junk"}) == 20
    assert resource_limits.stuck_child_timeout_minutes({key: 10**9}) == 20


def test_command_summary_drops_options_paths_and_secrets() -> None:
    summary = stuck_child_watch.command_summary
    assert summary(["/bin/zsh", "-c", "curl -H 'Authorization: Bearer x' https://h"]) == "zsh curl"
    assert summary(["python3", "https://user:pw@host/x"]) == "python3"
    assert summary(["env", "API_KEY=secret", "node"]) == "env"
    assert summary([]) == "?"


# ── Navide's own hooks (12-02 Neil-MSI false alarm) ──

WIN_REWAKE_SCRIPT = (
    "# agent-team-hook kind=rewake\n$PORT = ...; & ($env:SystemRoot + '\\System32\\curl.exe') "
    "-fsS -m 1860 -o $TMP -X POST -H 'X-Agent-Team-Event: rewake' ..."
)


def test_windows_rewake_hook_tree_is_not_reported() -> None:
    """powershell (carries the marker), its conhost and its curl (carries
    the event header): the long-poll idles by design for up to 31 minutes."""
    h = Harness()
    h.child(16988, argv=("powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                         "-Command", WIN_REWAKE_SCRIPT))
    h.child(22776, argv=("\\??\\C:\\Windows\\system32\\conhost.exe", "0x4"), ppid=16988)
    h.child(15328, argv=("C:\\Windows\\System32\\curl.exe", "-fsS", "-m", "1860", "-o", "t",
                         "-X", "POST", "-H", "X-Agent-Team-Event: rewake"), ppid=16988)
    for _ in range(60):
        h.tick()
    assert h.sent == []


def test_hook_shell_hidden_from_argv_is_still_known_by_its_curl() -> None:
    """A shell whose script is not visible in argv (stdin, -EncodedCommand)
    is still the hook when the curl under it carries Navide's event header."""
    h = Harness()
    h.child(400, argv=("powershell.exe", "-EncodedCommand", "SQBFAFgA"))
    h.child(401, argv=("conhost.exe", "0x4"), ppid=400)
    h.child(402, argv=("curl.exe", "-H", "X-Agent-Team-Event: rewake"), ppid=400)
    for _ in range(60):
        h.tick()
    assert h.sent == []


def test_posix_rewake_hook_is_not_reported() -> None:
    h = Harness()
    h.child(500, argv=("/bin/sh", "-c", "# agent-team-hook kind=rewake\nPORT=$(cat f) ..."))
    h.child(501, argv=("curl", "-fsS", "-m", "1860", "-H", "X-Agent-Team-Event: rewake"), ppid=500)
    for _ in range(60):
        h.tick()
    assert h.sent == []


def test_users_own_processes_beside_a_hook_are_still_reported() -> None:
    """The hook's subtree is skipped, nothing else: a stuck script that is a
    sibling of the hook, or that merely runs curl itself, is still named."""
    h = Harness()
    h.child(500, argv=("/bin/sh", "-c", "# agent-team-hook kind=rewake\ncurl ..."))
    h.child(501, argv=("curl", "-H", "X-Agent-Team-Event: rewake"), ppid=500)
    h.child(600, argv=("bash", "-c", "curl -m 1860 https://example.test/slow"))
    h.child(601, argv=("curl", "-m", "1860", "https://example.test/slow"), ppid=600)
    h.child(700, argv=("powershell.exe", "-ExecutionPolicy", "Bypass", "-File", "build.ps1"))
    for _ in range(25):
        h.tick()
    [(_, text)] = h.sent
    assert "PID 600" in text and "PID 601" in text and "PID 700" in text
    assert "PID 500" not in text and "PID 501" not in text


# ── once per process, really (12-02: the same PIDs were told again) ──


def test_a_scan_that_misses_the_process_does_not_reset_once_only() -> None:
    """The descendant snapshot can drop a live process for a tick (a pane
    rebuild, a Windows table read that misses it): it is still the same
    process and must not be told about again."""
    h = Harness()
    h.child(200)
    for _ in range(25):
        h.tick()
    assert len(h.sent) == 1
    ident = h.session.descendants.pop(200)
    h.tick()
    h.session.descendants[200] = ident
    for _ in range(60):
        h.tick()
    assert len(h.sent) == 1


def test_a_pane_missing_from_one_scan_does_not_reset_once_only() -> None:
    h = Harness()
    h.child(200)
    for _ in range(25):
        h.tick()
    h.session.closed = True
    h.tick()
    h.session.closed = False
    for _ in range(60):
        h.tick()
    assert len(h.sent) == 1


def test_a_backend_restart_does_not_tell_again() -> None:
    store: dict[str, object] = {}
    first = Harness(store=store)
    first.child(200)
    for _ in range(25):
        first.tick()
    assert len(first.sent) == 1
    second = Harness(store=store)  # a fresh watch over the same process
    second.child(200)
    for _ in range(60):
        second.tick()
    assert second.sent == []


def test_a_gone_process_is_forgotten_and_its_pid_can_be_told_again() -> None:
    h = Harness()
    h.child(200, ident="first")
    for _ in range(25):
        h.tick()
    del h.session.descendants[200]
    del h.facts[200]
    h.tick()
    assert h.store["noticed"] == []
    h.child(200, ident="second", started=T0 + 3000)
    for _ in range(25):
        h.tick()
    assert len(h.sent) == 2


def test_a_shell_waiting_on_a_working_child_is_not_stuck() -> None:
    """A Windows pane's Bash tool runs cmd.exe, which waits (no CPU) while the
    headless browser test under it works: that wait is not a hang."""
    h = Harness()
    h.child(200, argv=("C:\\Windows\\System32\\cmd.exe", "/c", "node", "e2e.js"))
    h.child(300, argv=("node", "e2e.js"), ppid=200)
    for _ in range(25):
        h.facts[300] = replace(h.facts[300], cpu_s=h.facts[300].cpu_s + 5)
        h.tick()
    assert h.sent == []


def test_a_shell_whose_child_is_stuck_too_is_still_reported() -> None:
    h = Harness()
    h.child(200, argv=("cmd.exe", "/c", "node", "hang.js"))
    h.child(300, argv=("node", "hang.js"), ppid=200)
    for _ in range(25):
        h.tick()
    [(_, text)] = h.sent
    assert "PID 200" in text and "PID 300" in text


def test_windows_console_hosts_are_never_named() -> None:
    h = Harness()
    h.child(200, argv=("\\??\\C:\\Windows\\system32\\conhost.exe 0xffffffff -ForceV1",))
    h.child(201, argv=("C:\\Windows\\System32\\Conhost.exe", "0x4"))
    h.child(300, argv=("node", "hang.js"))
    for _ in range(25):
        h.tick()
    [(_, text)] = h.sent
    assert "PID 300" in text
    assert "PID 200" not in text and "PID 201" not in text
