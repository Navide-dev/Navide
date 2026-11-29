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
    def __init__(self, *, timeout: int = 20, agent_key: str = "claude") -> None:
        self.now = 5000.0
        self.timeout = timeout
        self.sent: list[tuple[str, str]] = []
        self.listening: set[int] = set()
        self.session = SimpleNamespace(
            pane_id="pane-1", agent_key=agent_key, closed=False,
            proc=SimpleNamespace(pid=ROOT), descendants={},
        )
        self.facts: dict[int, ProcFacts] = {ROOT: ProcFacts(1, T0, 50.0, ("claude",))}

        async def send(pane_id: str, text: str) -> None:
            self.sent.append((pane_id, text))

        self.watch = stuck_child_watch.StuckChildWatch(
            sessions=lambda: [self.session],
            probe=lambda pids: {p: self.facts[p] for p in pids if p in self.facts},
            listening=lambda pid: pid in self.listening,
            send=send,
            timeout_minutes=lambda: self.timeout,
            monotonic=lambda: self.now,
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
