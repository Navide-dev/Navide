"""What an idle pane is still running, for the automatic reclaims.

A CLI can sit at its prompt, idle by every measure the window has, while a
command it started in the background is still working: Claude Code's
``run_in_background`` Bash, a Codex shell, a 20-40 minute test queue or a
screen recording. Reclaiming the pane ends the CLI and that work with it. The
window asks here first (``pane.reclaim_probe``) and keeps the pane for another
round when something is still running.

The rule is about where a process sits in the pane's tree, not what it is
called. Every tool command a CLI runs goes through a shell it starts itself
(Claude Code: ``zsh -c source <shell snapshot> ...``; Codex: ``bash -lc``;
Windows: Git Bash, PowerShell). So a shell below a non-shell process of the
pane - the CLI - is work, with everything under it. What a CLI keeps for
itself is not a shell and is left out with its subtree:

- MCP servers (stdio): a command line naming ``mcp``, or started through a
  package runner (``npx``, ``uvx``, ``npm exec`` ...);
- ``caffeinate``, which Claude Code holds while it works;
- Navide's own parked hook (``agent-team-hook``), a shell that is always there.

Shells above the CLI (the login shell a pane starts it with) are not work, and
neither is the macOS pane helper the tree is rooted at.

Measured 2026-12-05 on 45 live panes (macOS): idle Claude Code panes had only
the Navide hook (``/bin/sh -c # agent-team-hook kind=rewake``), ``caffeinate
-i -t 300`` and stdio MCP servers (``python -I .../coms-energy-mcp/server.py``)
below the CLI; every ``zsh -c source .../shell-snapshots/...`` was a command
the agent had started and was still running.

A shell left open with nothing to do is not work either: a CLI may keep one
(Codex's unified exec keeps any process it started until it exits, so an
interactive ``bash`` the model opened stays). An interactive shell (no ``-c``,
script, ``cmd /c`` or ``-Command`` on its command line) with no non-shell
process below it whose CPU time has not grown since the previous probe is such
a shell and does not hold the pane. Its first sighting has nothing to compare
with and counts as work; so does a shell burning CPU (a ``while`` loop), any
shell with a program below it (``sleep 600`` included) and any shell running a
command, however quiet: ``while :; do read x; done`` waits without CPU, and on
Windows the ``sleep`` of a Git Bash loop is not always in the table. Nothing is
ever cut off by a count or a timeout: work holds the pane for as long as it
runs.

Work can also leave the tree (0-2-54_155c0b n17 ①): a job started with
``nohup`` or ``setsid`` is reparented away, and Windows, which never reparents,
shows a process whose parent exited with ppid 0. Work a previous probe of the
pane found below the CLI that is still alive (same pid and start time) and
still using at least ``ACTIVE_CPU_SHARE`` of a core, or still reading or
writing at least ``ACTIVE_IO_BYTES_PER_S`` (a slow download, ssh, rsync; see
``read_io`` for what each platform counts), is still work, with everything
below it. Being outside the
tree is not enough on its own: a Windows job has no breakaway, so every daemon
a tool starts stays in it, and a build server or a credential agent idles
there for hours. Known daemons (``DAEMON_PROGRAMS``, ``_DAEMON_MARKERS``) never
count once outside the tree, busy or not. The job's other members are listed as
alive only. Left uncovered: work that leaves the tree before any probe saw it,
work outside the tree that waits without CPU, and a pure-builtin loop an
interactive shell reads from stdin.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

from . import osplat
from .cli_risk_store import redact_command
from .osplat.proctree import children_map, walk_descendants

#: Program names (lower case, ``.exe`` dropped) that run commands.
SHELLS = frozenset({
    "sh", "bash", "zsh", "dash", "ksh", "mksh", "fish", "tcsh", "csh", "nu",
    "cmd", "powershell", "pwsh",
})
#: Navide's own hooks carry this in their command text.
HOOK_MARKER = "agent-team-hook"
#: What a CLI keeps running for itself.
RESIDENT_PROGRAMS = frozenset({"caffeinate"})
#: Package runners: a CLI starts stdio MCP servers through these.
LAUNCHERS = frozenset({"npx", "uvx", "bunx", "pnpx"})
_RUNNER_SUBCOMMANDS = {"npm": "exec", "pnpm": "dlx", "yarn": "dlx", "uv": "tool"}
_MCP = re.compile(r"mcp", re.IGNORECASE)
#: ps prints the helper's path unquoted, and it has a space in it.
_PANE_HELPER_PATH = re.compile(r"(?:^|[\\/])navide-pane(?:\.exe)?(?:\s|$)", re.IGNORECASE)

#: Programs that outlive whatever started them: credential agents, device and
#: compiler servers, Windows console hosts and error reporting. Outside the
#: tree they are never the pane's work.
DAEMON_PROGRAMS = frozenset({
    "gpg-agent", "keyboxd", "dirmngr", "scdaemon", "ssh-agent", "adb",
    "vbcscompiler", "conhost", "openconsole", "werfault", "werfaultsecure",
})
#: Daemons run by a generic program (java, node, dotnet, git, MSBuild).
_DAEMON_MARKERS = re.compile(
    r"fsmonitor--daemon|GradleDaemon|org\.gradle\.launcher\.daemon|kotlin-daemon"
    r"|[\\/]nx[\\/]src[\\/]daemon[\\/]|A-server\.jar|^bazel\(|VBCSCompiler|/nodeReuse:true"
    # An unquoted path with a space in it hides the program from program_of.
    r"|[\\/](?:conhost|openconsole|werfault|werfaultsecure)\.exe\b",
    re.IGNORECASE,
)

#: Processes named in an answer, and characters kept of each command line.
REPORT_LIMIT = 10
COMMAND_LIMIT = 200

CommandOf = Callable[[int], "str | None"]
#: ``pid -> (create_time, cpu seconds)``, None when it cannot be read.
CpuOf = Callable[[int], "tuple[float, float] | None"]
#: Is this shell idle? (``pid -> bool``)
IdleShell = Callable[[int], bool]

#: Seconds two CPU readings must be apart before an unchanged reading means
#: idle: a loop between two iterations is not caught in a narrow window.
MIN_SAMPLE_GAP_S = 5.0
#: Share of one core work outside the tree must use, between two readings at
#: least MIN_SAMPLE_GAP_S apart, to hold the pane. A dev server, watcher or
#: esbuild service left running wakes on timers and polls: about 0.1-0.5% of a
#: core while nothing changes. A build, a test run, a download or a recording
#: uses tens of percent. 1% sits well above the first and far below the
#: second. Work in the tree keeps the stricter rule (any CPU at all).
ACTIVE_CPU_SHARE = 0.01
#: Seconds past which the previous reading of work outside the tree is too old
#: to judge by. Probes come every 15-60 s while a pane is a candidate; a gap of
#: 10 minutes is many missed rounds, which in practice is a machine that slept
#: (Windows' monotonic clock counts sleep), and the CPU spread over that gap
#: says nothing about now. Such a reading is taken again, as on first sight.
STALE_READING_S = 600.0
#: Average bytes a second work outside the tree must read or write between two
#: readings at least MIN_SAMPLE_GAP_S apart to hold the pane. A rate, not a
#: per-reading amount, so the answer does not change with how far apart probes
#: are (15-60 s). Windows counts console and pipe writes, and a dev server's
#: heartbeat line is a few dozen bytes a minute (well under 1 B/s); the slowest
#: download, rsync or ssh transfer worth protecting moves tens of KB/s or more.
#: 4 KiB/s sits far above the first and below the second.
ACTIVE_IO_BYTES_PER_S = 4096
#: ``pid -> (create_time, bytes read + written)``, None when it cannot be read.
IoOf = Callable[[int], "tuple[float, int] | None"]


def read_cpu(pid: int) -> tuple[float, float] | None:
    """A process's start time and the CPU seconds it has used itself."""
    import psutil

    try:
        proc = psutil.Process(pid)
        times = proc.cpu_times()
        return proc.create_time(), times.user + times.system
    except (psutil.Error, OSError):
        return None


def has_ended(pid: int) -> bool:
    """Whether the process has ended and only waits for its parent to collect
    it (a zombie). It uses no CPU, and ``read_cpu`` cannot read it. False for
    one that is running, gone or cannot be looked at."""
    import psutil

    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except (psutil.Error, OSError):
        return False


def read_io(pid: int) -> tuple[float, int] | None:
    """A process's start time and the bytes it has read and written.

    What is counted differs by platform. Linux: ``read_chars`` /
    ``write_chars``, every byte passed through read and write calls, sockets,
    pipes and terminals included (``read_bytes`` / ``write_bytes`` there count
    only what reached storage, so a socket would read as idle). Windows:
    ``read_bytes`` / ``write_bytes``, every read and write the process made,
    files, network, pipes and console included. Elsewhere without ``*_chars``:
    ``read_bytes`` / ``write_bytes``. None where io_counters cannot be read:
    macOS has none, and another user's process denies it."""
    import psutil

    try:
        proc = psutil.Process(pid)
        counters = proc.io_counters()
        if hasattr(counters, "read_chars") and hasattr(counters, "write_chars"):
            moved = int(counters.read_chars) + int(counters.write_chars)
        else:
            moved = int(counters.read_bytes) + int(counters.write_bytes)
        return proc.create_time(), moved
    except (psutil.Error, OSError, AttributeError, NotImplementedError):
        return None


class ShellCpuHistory:
    """The last CPU reading of each shell seen, keyed by pid and start time so
    a recycled pid is a new process, not the old one gone quiet."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._seen: dict[tuple[int, float], tuple[float, float]] = {}
        self._io: dict[tuple[int, float], tuple[int, float]] = {}
        self._lock = threading.Lock()

    def idle(self, pid: int, cpu_of: CpuOf) -> bool:
        """True when ``pid`` used no CPU since a reading at least
        ``MIN_SAMPLE_GAP_S`` old. Unreadable or first seen: False (work)."""
        reading = cpu_of(pid)
        if reading is None:
            return False
        created, cpu = reading
        now = self._clock()
        with self._lock:
            prev = self._seen.get((pid, created))
            if prev is None or cpu > prev[0]:
                self._seen[(pid, created)] = (cpu, now)
                return False
            return now - prev[1] >= MIN_SAMPLE_GAP_S

    def note_io(self, pid: int, io_of: IoOf) -> bool:
        """Record ``pid``'s IO; True when it moved at least
        ``ACTIVE_IO_BYTES_PER_S`` on average since a record at least
        ``MIN_SAMPLE_GAP_S`` old. A record too recent to compare with is kept
        as the baseline."""
        reading = io_of(pid)
        if reading is None:
            return False
        key = (pid, reading[0])
        now = self._clock()
        with self._lock:
            prev = self._io.get(key)
            if prev is not None and now - prev[1] < MIN_SAMPLE_GAP_S:
                return False
            self._io[key] = (reading[1], now)
        if prev is None:
            return False
        return (reading[1] - prev[0]) / (now - prev[1]) >= ACTIVE_IO_BYTES_PER_S

    def active(self, pid: int, cpu_of: CpuOf, share: float = ACTIVE_CPU_SHARE, io_of: IoOf | None = None) -> bool:
        """True when ``pid`` moved bytes at ``ACTIVE_IO_BYTES_PER_S`` or more
        since the last record (``io_of``), or
        used at least ``share`` of a core since a reading at least
        ``MIN_SAMPLE_GAP_S`` old. A reading too recent to tell, one older than
        ``STALE_READING_S``, an unreadable one or a first sighting: True
        (work). Without IO readings the CPU alone decides."""
        moved = io_of is not None and self.note_io(pid, io_of)
        reading = cpu_of(pid)
        if reading is None:
            return True
        created, cpu = reading
        now = self._clock()
        with self._lock:
            prev = self._seen.get((pid, created))
            if prev is None:
                self._seen[(pid, created)] = (cpu, now)
                return True
            elapsed = now - prev[1]
            if elapsed > STALE_READING_S:
                self._seen[(pid, created)] = (cpu, now)
                return True
            if elapsed < MIN_SAMPLE_GAP_S:
                return True
            self._seen[(pid, created)] = (cpu, now)
            return moved or (cpu - prev[0]) / elapsed >= share

    def forget_missing(self, live_pids: Any) -> None:
        """Drop readings of processes no longer in the table."""
        with self._lock:
            for key in [k for k in self._seen if k[0] not in live_pids]:
                del self._seen[key]
            for key in [k for k in self._io if k[0] not in live_pids]:
                del self._io[key]


#: Shared by the window's probes and the memory auto-reclaim.
HISTORY = ShellCpuHistory()


class TreeCpu:
    """Whether each process of a pane's CLI tree is at rest, for a rescue
    that would restart a turn gone quiet (``cpu_quiet``). Kept apart from
    ``HISTORY``, whose shell readings move on their own schedule.

    A process is quiet when it used under ``ACTIVE_CPU_SHARE`` of a core
    between two readings ``MIN_SAMPLE_GAP_S`` to ``STALE_READING_S`` apart.
    First seen, unreadable or a gap too old to judge by: not quiet. One that
    has ended is at rest: a hung CLI never collects its children. A reading
    asked again too soon repeats the last answer, so a rescue's fresh probe
    right after the watch's does not read as busy."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._seen: dict[tuple[int, float], tuple[float, float, bool]] = {}
        self._lock = threading.Lock()

    def quiet(self, pid: int, cpu_of: CpuOf) -> bool:
        reading = cpu_of(pid)
        if reading is None:
            return has_ended(pid)
        created, cpu = reading
        now = self._clock()
        with self._lock:
            prev = self._seen.get((pid, created))
            if prev is not None and now - prev[1] < MIN_SAMPLE_GAP_S:
                return prev[2]
            elapsed = now - prev[1] if prev is not None else 0.0
            verdict = prev is not None and elapsed <= STALE_READING_S and (cpu - prev[0]) / elapsed < ACTIVE_CPU_SHARE
            self._seen[(pid, created)] = (cpu, now, verdict)
            return verdict

    def forget_missing(self, live_pids: Any) -> None:
        with self._lock:
            for key in [k for k in self._seen if k[0] not in live_pids]:
                del self._seen[key]


TREE_CPU = TreeCpu()


class WorkHistory:
    """The work each pane's last probe found, as (pid, start time), so work
    that has since left the tree is still known for as long as it runs."""

    def __init__(self) -> None:
        self._seen: dict[str, set[tuple[int, str]]] = {}
        self._lock = threading.Lock()

    def departed(self, key: str, snap: dict[int, Any]) -> list[int]:
        """Last round's work still alive: same pid and the same start time."""
        with self._lock:
            seen = list(self._seen.get(key, ()))
        return [pid for pid, start in seen if pid in snap and snap[pid][2] == start]

    def remember(self, key: str, pids: list[int], snap: dict[int, Any]) -> None:
        found = {(pid, snap[pid][2]) for pid in pids if pid in snap and snap[pid][2]}
        with self._lock:
            if found:
                self._seen[key] = found
            else:
                self._seen.pop(key, None)

    def forget(self, key: str) -> None:
        with self._lock:
            self._seen.pop(key, None)

    def adopt(self, key: str, former_keys: Iterable[str]) -> None:
        """Move what was known under a pane's former ids to ``key``: a window
        reload gave the pane a new id, and its work did not stop."""
        with self._lock:
            for former in former_keys:
                if former and former != key and former in self._seen:
                    self._seen.setdefault(key, set()).update(self._seen.pop(former))

    def prune(self, live_keys: Any) -> None:
        """Drop every pane not in ``live_keys`` (closed)."""
        with self._lock:
            for key in [k for k in self._seen if k not in live_keys]:
                del self._seen[key]


#: Shared by the window's probes and the memory auto-reclaim.
WORK = WorkHistory()


def _tokens(command: str, limit: int = 4) -> list[str]:
    """The first few words of a command line, quoted paths kept whole."""
    out: list[str] = []
    for m in re.finditer(r'"([^"]*)"|(\S+)', command):
        out.append(m.group(1) if m.group(1) is not None else m.group(2))
        if len(out) >= limit:
            break
    return out


def _program(word: str) -> str:
    base = re.split(r"[\\/]", word)[-1].lower()
    return base[:-4] if base.endswith(".exe") else base


def program_of(command: str) -> str:
    """The program a command line runs: ``/bin/zsh -c ...`` -> ``zsh``."""
    words = _tokens(command)
    return _program(words[0]) if words else ""


def _launcher(words: list[str]) -> bool:
    if not words:
        return False
    prog = _program(words[0])
    if prog in LAUNCHERS:
        return True
    if prog in ("node", "bun") and len(words) > 1:
        # npx/npm run as scripts: `node .../npx-cli.js ...`
        script = _program(words[1])
        return script.startswith(("npx", "pnpx")) or (script.startswith("npm") and len(words) > 2 and words[2] == "exec")
    sub = _RUNNER_SUBCOMMANDS.get(prog)
    return sub is not None and len(words) > 1 and words[1] == sub


def _names_mcp(words: list[str]) -> bool:
    """The program or its script names MCP; flags (a CLI's own
    ``--mcp-config``) do not count."""
    return any(_MCP.search(w) for w in words[:3] if not w.startswith("-"))


def is_resident(command: str) -> bool:
    """A process a CLI keeps for itself (not a shell): an MCP server,
    caffeinate."""
    words = _tokens(command)
    if not words:
        return False
    return _program(words[0]) in RESIDENT_PROGRAMS or _names_mcp(words) or _launcher(words)


def is_pane_helper(command: str) -> bool:
    return bool(_PANE_HELPER_PATH.search(command))


def is_resident_shell(command: str) -> bool:
    """A shell that is not running a tool command: Navide's hook, or
    ``cmd /c npx ...`` starting an MCP server on Windows."""
    if HOOK_MARKER in command:
        return True
    words = _tokens(command)
    if len(words) >= 3 and _program(words[0]) == "cmd" and words[1].lower() in ("/c", "/k"):
        return _launcher(words[2:]) or _names_mcp(words[2:])
    return False


#: Shell options whose value is the next word, not a script to run.
_POSIX_VALUE_OPTIONS = frozenset({"-o", "+o", "-O", "+O", "--rcfile", "--init-file"})
_PS_VALUE_OPTIONS = frozenset({
    "executionpolicy", "ep", "ex", "windowstyle", "w", "workingdirectory", "wd",
    "configurationname", "config", "outputformat", "of", "o", "inputformat", "if",
    "version", "v", "settingsfile", "settings", "psconsolefile",
})
_PS_COMMAND_OPTIONS = ("command", "file", "encodedcommand")


def runs_command(command: str) -> bool:
    """A shell given a command or a script to run (``bash -c ...``,
    ``bash loop.sh``, ``cmd /c ...``, ``powershell -Command ...``), as opposed
    to an interactive one waiting for input. It runs until that command ends,
    however quiet it is meanwhile."""
    words = _tokens(command, limit=64)
    prog = _program(words[0]) if words else ""
    args = iter(words[1:])
    for arg in args:
        if prog == "cmd":
            if arg.lower() in ("/c", "/k", "/r"):
                return True
            continue
        if prog in ("powershell", "pwsh"):
            if not arg.startswith(("-", "/")):
                return True  # a positional command or script
            name = arg.lstrip("-/").lower()
            if name in _PS_VALUE_OPTIONS:
                next(args, None)
            elif name in ("c", "f", "e", "ec") or (len(name) >= 3 and any(o.startswith(name) for o in _PS_COMMAND_OPTIONS)):
                return True
            continue
        if arg in _POSIX_VALUE_OPTIONS:
            next(args, None)
        elif not arg.startswith(("-", "+")):
            return True  # a script file
        elif not arg.startswith("--") and "c" in arg[1:]:
            return True  # -c, -lc, -ic ...
    return False


def work_pids(
    root_pid: int, snap: dict[int, Any], command_of: CommandOf, idle_shell: IdleShell | None = None,
) -> list[int]:
    """Every pid below ``root_pid`` that is work the CLI started: a shell under
    a non-shell process of the pane, and its whole subtree. MCP servers,
    caffeinate and Navide's hook are skipped with their subtrees, and so is a
    shell whose subtree is only shells that ``idle_shell`` calls idle."""
    children = children_map(snap)
    root_cmd = command_of(root_pid) or ""
    root_prog = program_of(root_cmd)
    root_is_cli = bool(root_cmd) and root_prog not in SHELLS and not is_pane_helper(root_cmd)
    found: list[int] = []
    seen = {root_pid}
    stack = [(pid, root_is_cli) for pid in children.get(root_pid, [])]
    while stack:
        pid, under_cli = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        command = command_of(pid) or ""
        prog = program_of(command)
        if prog in SHELLS:
            if under_cli and not is_resident_shell(command):
                subtree = [pid] + [p for p in walk_descendants(children, pid) if p not in seen]
                seen.update(subtree)
                if idle_shell is not None and _idle_shells(subtree, command_of, idle_shell):
                    continue
                found += subtree
                continue
            stack += [(c, under_cli) for c in children.get(pid, [])]
            continue
        if command and is_resident(command):
            continue
        # An unreadable command is a process that just went: nothing to keep
        # alive, but its children (if any) are still judged.
        stack += [(c, under_cli or (bool(command) and not is_pane_helper(command))) for c in children.get(pid, [])]
    return found


def _idle_shells(pids: list[int], command_of: CommandOf, idle_shell: IdleShell) -> bool:
    # Every shell is read (not stopped at the first busy one) so each has a
    # reading to compare with next round.
    commands = [command_of(p) or "" for p in pids]
    if not all(program_of(c) in SHELLS and not runs_command(c) for c in commands):
        return False
    return all([idle_shell(p) for p in pids])


def _describe(pids: list[int], command_of: CommandOf) -> list[dict[str, Any]]:
    out = []
    for pid in pids[:REPORT_LIMIT]:
        command = redact_command(command_of(pid) or "")
        if len(command) > COMMAND_LIMIT:
            command = command[:COMMAND_LIMIT] + "…"
        out.append({"pid": pid, "command": command})
    return out


def is_daemon(command: str) -> bool:
    """A process that outlives the job that started it (``DAEMON_PROGRAMS``,
    ``_DAEMON_MARKERS``)."""
    return program_of(command) in DAEMON_PROGRAMS or bool(_DAEMON_MARKERS.search(command))


def probe(
    root_pids: list[int], *, process_tree: Any = None, snap: dict[int, Any] | None = None,
    cpu_of: CpuOf = read_cpu, history: ShellCpuHistory | None = None,
    pane_key: str = "", work_history: WorkHistory | None = None, io_of: IoOf = read_io,
    tree_cpu: TreeCpu | None = None,
) -> dict[str, Any]:
    """What the pane whose CLI trees start at ``root_pids`` is running.

    ``probe_ok`` is False when the process table could not be read or no root
    is in it: the caller then has no answer from here (not "nothing running").
    ``work`` is the work found, ``alive`` every live descendant; at most
    ``REPORT_LIMIT`` each, command lines redacted and cut to ``COMMAND_LIMIT``.
    ``work_count`` / ``alive_count`` are the full counts. ``snap`` reuses one
    table read across several panes; ``cpu_of`` and ``history`` (default:
    ``HISTORY``) tell an idle shell from a working one. Where the process tree
    lists a root's job (``job_members``, Windows), members the walk did not
    reach are listed as alive. With ``pane_key``, ``work_history`` keeps this
    round's work for the next, which counts any of it still alive outside the
    tree and still using at least ``ACTIVE_CPU_SHARE`` of a core, known
    daemons left out. ``cpu_quiet``: every process of the trees is at rest
    (``tree_cpu``, default ``TREE_CPU``)."""
    history = history or HISTORY
    tree_cpu = tree_cpu or TREE_CPU
    tree = process_tree or osplat.process_tree
    if snap is None:
        snap = tree.snapshot()
    roots = [pid for pid in root_pids if pid in snap]
    if not snap or not roots:
        return {"probe_ok": False, "work": [], "alive": [], "work_count": 0, "alive_count": 0}
    commands: dict[int, str | None] = {}

    def command_of(pid: int) -> str | None:
        if pid not in commands:
            commands[pid] = tree.command_of(pid)
        return commands[pid]

    history.forget_missing(snap)
    children = children_map(snap)
    work: list[int] = []
    alive: list[int] = []
    job_members = getattr(tree, "job_members", None)
    in_tree = set(roots)
    for root in roots:
        below = walk_descendants(children, root)
        in_tree.update(below)
        work += work_pids(root, snap, command_of, lambda pid: history.idle(pid, cpu_of))
        alive += below
        if job_members is not None:
            alive += [pid for pid in job_members(root) or [] if pid not in in_tree and pid in snap]
    if pane_key and work_history is not None:
        # Quiet this round is not gone: work outside the tree stays known for
        # as long as it lives, and holds the pane again whenever it uses CPU.
        known = [
            pid for pid in work_history.departed(pane_key, snap)
            if pid not in in_tree and not is_daemon(command_of(pid) or "")
        ]
        departed = [pid for pid in known if history.active(pid, cpu_of, io_of=io_of)]
        for pid in list(departed):
            departed += [
                p for p in walk_descendants(children, pid)
                if p not in in_tree and p not in departed and not is_daemon(command_of(p) or "")
            ]
        alive += departed
        work += departed
        # A CPU reading of every piece of work, so next round can tell one
        # that left the tree and went quiet from one still running.
        for pid in work:
            history.idle(pid, cpu_of)
            history.note_io(pid, io_of)
        work_history.remember(pane_key, work + known, snap)
    work = list(dict.fromkeys(work))
    alive = list(dict.fromkeys(alive))
    tree_cpu.forget_missing(snap)
    # Every process is read, not stopped at the first busy one: each needs a
    # reading for the next round to compare with.
    cpu_quiet = all([tree_cpu.quiet(pid, cpu_of) for pid in sorted(in_tree)])
    return {
        "probe_ok": True,
        "cpu_quiet": cpu_quiet,
        "work": _describe(work, command_of),
        "alive": _describe(alive, command_of),
        "work_count": len(work),
        "alive_count": len(alive),
    }


def probe_pane(
    pane_id: str, terminals: Any, *, former_pane_ids: Iterable[str] = (),
    process_tree: Any = None, snap: dict[int, Any] | None = None,
    cpu_of: CpuOf = read_cpu, history: ShellCpuHistory | None = None,
    work_history: WorkHistory | None = None, io_of: IoOf = read_io,
) -> dict[str, Any]:
    """``probe`` for every live CLI session of one pane (blocking: run it in a
    thread), remembering its work across rounds in ``work_history`` (default:
    ``WORK``).

    A PTY reattached after a window reload keeps the pane id it was created
    with, while the pane came back under a fresh one. Its former ids come from
    the alias table (complete across repeated reloads, as in
    ws_handlers._sweep_pane_ptys) and from ``former_pane_ids``, the ones the
    window itself knows — the alias table only has them for a pane that
    registered for messaging."""
    from . import agent_messaging

    known_ids = list(dict.fromkeys(
        (pane_id, *agent_messaging.former_ids(pane_id), *former_pane_ids)
    )) if pane_id else []
    session_ids = list(dict.fromkeys(
        sid for known_id in known_ids if known_id
        for sid in terminals.live_session_ids_for_pane(known_id)
    ))
    roots = [s.proc.pid for sid in session_ids if (s := terminals.get(sid)) is not None]
    (work_history or WORK).adopt(pane_id, known_ids[1:])
    if not roots:
        # No live session under any of the pane's ids: its CLI has ended, so
        # nothing below it can be lost. Only a session whose tree cannot be
        # read (probe) is reported as not sure.
        (work_history or WORK).forget(pane_id)
        return {
            "probe_ok": True, "no_session": True,
            "work": [], "alive": [], "work_count": 0, "alive_count": 0,
        }
    result = probe(
        roots, process_tree=process_tree, snap=snap, cpu_of=cpu_of, history=history,
        pane_key=pane_id, work_history=work_history or WORK, io_of=io_of,
    )
    # A rescue checks this before it restarts a pane its window saw go quiet.
    idle = getattr(terminals, "output_idle_s", None)
    result["output_idle_s"] = idle(session_ids) if callable(idle) else None
    return result


def describe(processes: list[dict[str, Any]], total: int) -> str:
    """``123 node perf.js; 456 zsh -c …`` for a diagnostics entry."""
    shown = "; ".join(f"{p['pid']} {p['command']}" for p in processes)
    more = f" (+{total - len(processes)} more)" if total > len(processes) else ""
    return shown + more if shown else "none"
