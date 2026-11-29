"""Tell a pane about a process it started that has stopped making progress.

A dev server, a browser script or a test run that an agent starts from its
pane can hang and hold memory, a port or a browser profile for as long as
nobody looks. This watch notices and tells the pane that started it, once,
with the PID, so the agent can stop it with the PID it recorded itself.
Navide never signals the process: it only reads and tells.

Which processes: the descendants of each agent pane's PTY child, exactly as
terminals' snapshot loop records them (pid plus start-time identity). Never a
name or command-line match. Left out are the PTY child itself (the CLI), the
processes it starts during its first :data:`STARTUP_GRACE_S` (MCP servers and
other helpers it keeps for the whole session), any process with a listening
socket (a dev server in watch mode idles between rebuilds and is working as
intended), and every plain terminal pane (its children are the user's own
jobs, and a message typed into a shell would run as a command).

"Stuck": the process's accumulated CPU time grew by less than
:data:`CPU_PROGRESS_EPSILON_S` during the whole timeout window (default 20
minutes, ``resources.stuckChildTimeout``; 0 turns the watch off). A process
that does any work restarts its window. Its output is not observable here —
it goes to pipes or files the CLI owns — so CPU is the progress signal.

Once per process: the (pid, start-time identity) pair is remembered after
the notice and forgotten only when the process is gone, so a recycled pid is
a new process and a long-idle one is never nagged twice.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any

from . import resource_limits

log = logging.getLogger(__name__)

SCAN_INTERVAL_S = 60.0

#: Processes the CLI starts this soon after itself are its own session
#: infrastructure (MCP servers, language servers), idle by design.
STARTUP_GRACE_S = 120.0

#: CPU seconds a process must gain within the window to count as progressing.
CPU_PROGRESS_EPSILON_S = 1.0

#: At most this many processes are named in one notice.
MAX_NAMED = 5

_TERMINAL_AGENT = "terminal"


@dataclass(frozen=True)
class ProcFacts:
    ppid: int
    #: Wall-clock start (epoch seconds).
    started_at: float
    #: Accumulated user + system CPU seconds.
    cpu_s: float
    argv: tuple[str, ...]


@dataclass(frozen=True)
class StuckProcess:
    pid: int
    started_at: float
    command: str


@dataclass(frozen=True)
class Notice:
    pane_id: str
    minutes: int
    processes: tuple[StuckProcess, ...]


def command_summary(argv: Iterable[str]) -> str:
    """The program and its first non-option argument, as base names only.

    Never options or their values, never a full path or a shell string: those
    are where tokens, passwords and URLs with credentials live."""
    words = [str(a) for a in argv if str(a)]
    if not words:
        return "?"
    out = [os.path.basename(words[0].split()[0]) or "?"]
    for word in words[1:]:
        if word.startswith("-"):
            continue
        token = word.split()[0] if word.split() else ""
        if not token or "=" in token or "://" in token:
            break
        out.append(os.path.basename(token.rstrip("/")) or token)
        break
    return " ".join(part[:40] for part in out)


def notice_text(notice: Notice) -> str:
    lines = [
        f"[Navide] A process this pane started has made no CPU progress for {notice.minutes}+ minutes:",
    ]
    for proc in notice.processes:
        when = time.strftime("%H:%M", time.localtime(proc.started_at))
        lines.append(f"- PID {proc.pid} (started {when}): {proc.command}")
    lines.append(
        "If you no longer need it, stop it with the PID you recorded when you started it "
        "(kill <that PID>; check it is the same one first), then confirm with ps -p <PID>. "
        "If it is still needed, ignore this: Navide will not mention it again and never stops it itself. "
        "(Settings → Resource limits can change or turn off this notice.)"
    )
    return "\n".join(lines)


# ── production seams ────────────────────────────────────────────────────────


def _live_sessions() -> list[Any]:
    from . import app

    return app.get_terminals().live_sessions()


def _probe(pids: list[int]) -> dict[int, ProcFacts]:
    import psutil

    out: dict[int, ProcFacts] = {}
    for pid in pids:
        try:
            proc = psutil.Process(pid)
            with proc.oneshot():
                cpu = proc.cpu_times()
                out[pid] = ProcFacts(proc.ppid(), proc.create_time(), cpu.user + cpu.system,
                                     tuple(proc.cmdline()))
        except (psutil.Error, OSError):
            continue
    return out


def _listening(pid: int) -> bool:
    import psutil

    try:
        conns = psutil.Process(pid).net_connections(kind="inet")
    except (psutil.Error, OSError):
        return False
    return any(c.status == psutil.CONN_LISTEN for c in conns)


async def _send(pane_id: str, text: str) -> None:
    from .mcp_server import server as mcp

    # The text names only this pane's own processes (base names), so the
    # pane is not marked as receiving another agent's words.
    answer = await mcp._send(mcp._Caller(kind="host"), "", text, pane_id=pane_id)
    if not answer.get("ok", True):
        log.info("stuck-child watch: notice to %s not sent: %s", pane_id, answer.get("error") or answer)


def _timeout_minutes() -> int:
    return resource_limits.stuck_child_timeout_minutes(resource_limits.current())


@dataclass(frozen=True)
class PaneTree:
    """One agent pane's PTY child and its recorded descendants, copied on the
    event loop so the scan never reads live session state from a thread."""

    pane_id: str
    agent_key: str
    root_pid: int
    #: pid -> start-time identity, from terminals' snapshot loop.
    descendants: dict[int, str]


@dataclass
class _Progress:
    since: float
    cpu_s: float


class StuckChildWatch:
    def __init__(
        self,
        *,
        sessions: Callable[[], list[Any]] = _live_sessions,
        probe: Callable[[list[int]], dict[int, ProcFacts]] = _probe,
        listening: Callable[[int], bool] = _listening,
        send: Callable[[str, str], Awaitable[None]] = _send,
        timeout_minutes: Callable[[], int] = _timeout_minutes,
        monotonic: Callable[[], float] = time.monotonic,
        interval_s: float = SCAN_INTERVAL_S,
    ) -> None:
        self._sessions = sessions
        self._probe = probe
        self._listening = listening
        self._send = send
        self._timeout_minutes = timeout_minutes
        self._monotonic = monotonic
        self._interval_s = interval_s
        #: (pid, identity) -> when it last made progress, and its CPU then.
        self._progress: dict[tuple[int, str], _Progress] = {}
        #: (pid, identity) already told about.
        self._noticed: set[tuple[int, str]] = set()
        self._task: asyncio.Task[None] | None = None

    # ── scanning (worker thread) ──

    def trees(self) -> list[PaneTree]:
        """The agent panes to look at (event loop)."""
        out: list[PaneTree] = []
        for session in self._sessions():
            if session.closed or not session.agent_key or session.agent_key == _TERMINAL_AGENT:
                continue
            root = session.proc.pid
            tracked = {pid: ident for pid, ident in session.descendants.items() if pid != root and ident}
            if tracked:
                out.append(PaneTree(session.pane_id, session.agent_key, root, tracked))
        return out

    def scan(self, trees: list[PaneTree]) -> list[Notice]:
        """New notices since the last scan (worker thread)."""
        minutes = self._timeout_minutes()
        if minutes <= 0:
            self._progress.clear()
            return []
        window = minutes * 60
        now = self._monotonic()
        # Every recorded descendant, probed or not: a failed probe must not
        # make a process noticed already look new on the next scan.
        seen = {(pid, ident) for tree in trees for pid, ident in tree.descendants.items()}
        out: list[Notice] = []
        for tree in trees:
            root = tree.root_pid
            tracked = tree.descendants
            facts = self._probe([root, *tracked])
            root_facts = facts.get(root)
            if root_facts is None:
                continue
            stuck: list[StuckProcess] = []
            for pid, ident in tracked.items():
                fact = facts.get(pid)
                if fact is None or fact.started_at - root_facts.started_at < STARTUP_GRACE_S:
                    continue
                key = (pid, ident)
                if key in self._noticed:
                    continue
                progress = self._progress.get(key)
                if progress is None or fact.cpu_s - progress.cpu_s >= CPU_PROGRESS_EPSILON_S:
                    self._progress[key] = _Progress(now, fact.cpu_s)
                    continue
                if now - progress.since < window or self._listening(pid):
                    continue
                self._noticed.add(key)
                self._progress.pop(key, None)
                stuck.append(StuckProcess(pid, fact.started_at, command_summary(fact.argv)))
            if stuck:
                stuck.sort(key=lambda p: p.started_at)
                out.append(Notice(tree.pane_id, minutes, tuple(stuck[:MAX_NAMED])))
        for gone in set(self._progress) - seen:
            self._progress.pop(gone, None)
        self._noticed &= seen
        return out

    # ── telling (event loop) ──

    async def run_once(self) -> None:
        for notice in await asyncio.to_thread(self.scan, self.trees()):
            try:
                await self._send(notice.pane_id, notice_text(notice))
            except Exception as err:  # noqa: BLE001 - one pane must not stop the rest
                log.warning("stuck-child watch: notice to %s failed: %s", notice.pane_id, err)

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self._interval_s)
            try:
                await self.run_once()
            except Exception as err:  # noqa: BLE001 - keep watching
                log.warning("stuck-child watch scan failed: %s", err)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="stuck-child-watch")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


_WATCH: StuckChildWatch | None = None


async def startup() -> None:
    global _WATCH
    if _WATCH is None:
        _WATCH = StuckChildWatch()
    _WATCH.start()


async def shutdown() -> None:
    global _WATCH
    watch, _WATCH = _WATCH, None
    if watch is not None:
        await watch.stop()
