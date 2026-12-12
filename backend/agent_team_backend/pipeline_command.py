"""Pipeline command nodes: one command line the backend runs with no pane.

A command node (``{command, cwd?, timeoutMs?}`` in the graph) costs no agent:
when a run reaches it the window asks for ``pipeline.command.run`` and the
exit code decides the node — 0 is done, anything else failed (retries and
error edges then work as for any work node). The line runs through the
user's own shell (``$SHELL -lc`` / ``cmd.exe /c``), so PATH, ssh and
absolute paths outside the workspace behave as they do in a terminal.

What keeps a pipeline from becoming a shell for whoever can write one (an
agent through MCP ``pipeline_graph``, an n8n import, a webhook-started run):

- **Approval.** A line runs only after the user approved that exact command
  in that exact folder, with the files it names as they were (``script_files``),
  in a window (``pipeline.command.approve``, which needs a
  ``confirm_token`` only the main process mints, and only for a window). The
  folder is the one it runs in with every link resolved (``run_folder``), so
  an approval in one project covers no other, and a link pointed elsewhere
  asks again. Anyone may write a command node; nothing runs until a person was
  shown the line, its folder and the files locked (or why none are) and
  approved it. Approving several at once is no shortcut past that: the window
  lists them first, and confirms each as it was listed.
- **Guard.** Every run goes through terminal command protection
  (``guard.terminal_policy.enforce``), exactly as a line typed into a
  terminal pane in that folder: an approved line Guard refuses is still
  refused.

What the approval of the files covers: only those the line names itself
(``command_scripts``); what a script imports or sources is not looked at, and a
file can still be swapped between the last check and the start of the line.

``{{...}}`` templates are not expanded in the line: what was approved is what
runs, and upstream output cannot write into it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import signal
import threading
import time
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, NamedTuple

from . import command_scripts, confirm_token, pipeline_graph
from .db_executor import run_in_db_thread
from .host_shell import _kill_tree_and_reap
from .ipc import make_error, make_response
from . import osplat
from .osplat import process_tree

log = logging.getLogger(__name__)

APPROVE_ACTION = "pipeline.command.approve"
APPROVED_KEY = "pipeline.command.approved"
#: Oldest approvals drop off past this many.
MAX_APPROVED = 1000
#: Most lines one pipeline.command.approvals asks about (the window asks in parts).
MAX_APPROVALS_ASKED = 500
MAX_COMMAND_CHARS = pipeline_graph.COMMAND_MAX_CHARS
DEFAULT_TIMEOUT_MS = 10 * 60_000
MIN_TIMEOUT_MS = pipeline_graph.COMMAND_MIN_TIMEOUT_MS
MAX_TIMEOUT_MS = pipeline_graph.COMMAND_MAX_TIMEOUT_MS
#: What a result keeps of each stream: the end, where a script reports.
STDOUT_TAIL_BYTES = 64 * 1024
STDERR_TAIL_BYTES = 8 * 1024
#: How long the output of a shell that exited may stay open (a child still
#: flushing) before whatever it left running is ended.
LINGER_S = 1.0

# [ \t\r]: a Windows program ends its lines with \r\n.
_OUTPUT_RE = re.compile(r"^[ \t]*---OUTPUT-START---[ \t\r]*$(.*?)^[ \t]*---OUTPUT-END---[ \t\r]*$", re.M | re.S)
_OUTPUT_END_RE = re.compile(r"^[ \t]*---OUTPUT-END---[ \t\r]*$", re.M)


class Refused(Exception):
    """The line does not run; ``code`` is the WS error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def run_folder(cwd: str, workspace: str) -> str:
    """The folder a node's ``cwd`` ('' is the run's workspace) runs in:
    absolute, with every link resolved. Approval, Guard and the run itself all
    use this one path. Raises Refused for a relative cwd (it would resolve from
    the backend's own folder), one that is no directory, or a network folder on
    Windows."""
    path = os.path.expanduser(cwd or workspace)
    if not path:
        raise Refused("BAD_REQUEST", "no workspace is open and the command has no working directory")
    if not os.path.isabs(path):
        raise Refused("BAD_REQUEST", f"the working directory must be an absolute path: {path}")
    try:
        folder = os.path.realpath(path)
        found = os.path.isdir(folder)
    except (OSError, ValueError) as err:
        raise Refused("BAD_REQUEST", f"cannot use the working directory {path!r}: {err}") from err
    if not found:
        raise Refused("BAD_REQUEST", f"no such directory: {path}")
    if osplat.platform_id == "win32" and folder.startswith("\\\\"):
        # cmd.exe cannot have one as its folder: it says so and runs the line
        # in the Windows folder, which nobody approved.
        raise Refused("BAD_REQUEST", f"a command cannot run in a network folder on Windows: {folder}")
    return folder


def script_files(command: str, folder: str) -> dict[str, str]:
    """{realpath: sha256} of the files the line names (command_scripts).
    Approval binds these, so an edited script asks again."""
    return command_scripts.script_lock(command, folder)[0]


def approval_subject(command: str, folder: str, files: dict[str, str]) -> str:
    """The confirm_token subject for approving ``command`` in ``folder`` (as
    run_folder resolves it) with ``files`` (script_files) as they are now:
    canonical JSON, as src/shared/canonicalJson.ts spells it in the window."""
    return confirm_token.canonical_json({"command": command, "cwd": folder, "files": files})


def _digest(command: str, folder: str) -> str:
    """The line in its folder; what its files held is kept beside it."""
    subject = confirm_token.canonical_json({"command": command, "cwd": folder})
    return hashlib.sha256(subject.encode("utf-8")).hexdigest()


def _approved(db: Any) -> dict[str, dict[str, str]]:
    """{_digest: the script_files it was approved with}."""
    stored = db.kv_get(APPROVED_KEY, [])
    out: dict[str, dict[str, str]] = {}
    for item in stored if isinstance(stored, list) else []:
        if isinstance(item, dict) and isinstance(item.get("k"), str) and isinstance(item.get("files"), dict):
            out[item["k"]] = {str(p): str(h) for p, h in item["files"].items()}
    return out


def approve(db: Any, command: str, folder: str, files: dict[str, str]) -> None:
    digest = _digest(command, folder)
    kept = [{"k": k, "files": f} for k, f in _approved(db).items() if k != digest][-(MAX_APPROVED - 1):]
    db.kv_set(APPROVED_KEY, [*kept, {"k": digest, "files": files}], now=int(time.time()))


def changed_files(approved: dict[str, str], now: dict[str, str]) -> list[str]:
    """The files whose content is not what was approved (or that came or went)."""
    return sorted(p for p in set(approved) | set(now) if approved.get(p) != now.get(p))


def _check_approved(approvals: dict[str, dict[str, str]], command: str, folder: str) -> None:
    """Raise NOT_APPROVED unless the line is approved in ``folder`` with its
    files as they are now."""
    approved = approvals.get(_digest(command, folder))
    if approved is None:
        raise Refused("NOT_APPROVED", f"approve this command for {folder} in the pipeline editor before it runs")
    changed = changed_files(approved, script_files(command, folder))
    if changed:
        names = ", ".join(os.path.basename(p) for p in changed)
        raise Refused("NOT_APPROVED", (
            f"{names} changed since the command was approved; approve it again "
            "(a file the command itself writes must not be an argument of the line)"
        ))


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def output_block(text: str, cut: bool = False) -> tuple[Any, str]:
    """The JSON of the last ---OUTPUT-START--- … ---OUTPUT-END--- block in
    ``text``: (value, '') — (None, '') with no block, (None, why) when it
    does not parse or holds what the answer could not carry as JSON (NaN, a
    number past a float's range, half a surrogate pair). ``cut``: ``text`` lost its beginning, so a block that ends
    in it may have started before it."""
    blocks = list(_OUTPUT_RE.finditer(text))
    ends = list(_OUTPUT_END_RE.finditer(text))
    if cut and ends and (not blocks or ends[-1].end() > blocks[-1].end()):
        return None, f"the output block is longer than the {STDOUT_TAIL_BYTES // 1024} KB kept of the output"
    if not blocks:
        return None, ""
    try:
        value = json.loads(blocks[-1][1], parse_constant=_no_constant)
        json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")
        return value, ""
    except (ValueError, RecursionError) as err:
        return None, str(err)


# ── How many run at once ─────────────────────────────────────────────────────

_running = 0
_changed: tuple[asyncio.AbstractEventLoop, asyncio.Condition] | None = None


def _condition() -> asyncio.Condition:
    global _changed
    loop = asyncio.get_running_loop()
    if _changed is None or _changed[0] is not loop:
        _changed = (loop, asyncio.Condition())
    return _changed[1]


def wake_waiters() -> None:
    """The cap changed (pipeline_limits.save, on any thread): let the commands
    waiting for a slot look again, so a raised cap starts them at once."""
    changed = _changed
    if changed is None:
        return
    loop, cond = changed

    async def notify() -> None:
        async with cond:
            cond.notify_all()

    try:
        loop.call_soon_threadsafe(lambda: loop.create_task(notify()))
    except RuntimeError:
        pass  # that loop is closed: nothing waits on it


@asynccontextmanager
async def _slot() -> AsyncIterator[None]:
    """Wait for a free slot under Settings → Pipelines' max_parallel_commands
    (None: no cap). The cap is one for the whole app — every workspace's runs
    and every window share it — and is read at each wait; wake_waiters makes a
    changed setting apply at once."""
    global _running
    cond = _condition()
    async with cond:
        await cond.wait_for(lambda: (cap := pipeline_graph.LIMITS.get("max_parallel_commands")) is None or _running < cap)
        _running += 1
    try:
        yield
    finally:
        async with cond:
            _running -= 1
            cond.notify_all()


# ── Ending a run's commands ──────────────────────────────────────────────────

#: Commands in flight (from the moment they are asked for), with the _run_keys
#: of the run each belongs to.
_in_flight: dict[asyncio.Task, frozenset[str]] = {}


class _Held(NamedTuple):
    """A command held for a node, and what it is the run of: its result is
    only ever given to a request for that same line in that same folder."""

    task: asyncio.Task
    command: str
    folder: str
    #: The files it named (script_files) when it was asked for.
    files: dict[str, str]


#: A command a window asked for as a node of its run, by (workspace, the run's
#: id, node id): the backend holds it, so a window whose connection drops can
#: take it back (``claim``) once it is connected again. An abort, a reset, its
#: timeout or another command asked for as that node ends it.
_jobs: dict[tuple[str, str, str], _Held] = {}
#: How a held command ended while no window was waiting for it, kept for one
#: claim. Bounded: the oldest go first.
_outcomes: dict[tuple[str, str, str], _Held] = {}
MAX_OUTCOMES = 200


def _run_keys(workspace: str) -> frozenset[str]:
    """A run's workspace as spelled and with its links resolved, neither by
    case on Windows: two spellings that share one name the same run. Both, so a
    link pointed elsewhere meanwhile still finds it."""
    return frozenset(os.path.normcase(f(workspace)) for f in (os.path.abspath, os.path.realpath))


def abort_running(workspace: str) -> int:
    """End every command the run in ``workspace`` has in flight — the run was
    aborted or reset: a running one is killed with everything it started (its
    process group), one waiting for a slot never starts. Returns how many."""
    keys = _run_keys(workspace)
    # Once each: a second cancel would cut short the clean-up of the first.
    tasks = [task for task, run_keys in _in_flight.items() if run_keys & keys and not task.cancelling()]
    for task in tasks:
        task.cancel()
    # Of no use to anyone now, the one that comes of ending it included: a
    # Resume must run the command, not be given how its abort went.
    for kept in (_jobs, _outcomes):
        for job in [job for job in kept if os.path.normcase(job[0]) in keys]:
            del kept[job]
    if tasks:
        log.info("pipeline commands: ending %d in flight for an ended run", len(tasks))
    return len(tasks)


def _waiting_runs(project: Any) -> set[str]:
    """The ids of the parent runs suspended in this workspace's run_stack."""
    frames = getattr(project, "run_stack", None) or []
    return {str((frame.get("run") or {}).get("log_file_name") or "") for frame in frames if isinstance(frame, dict)}


def end_held_before(project: Any) -> int:
    """A run just started in ``project``'s workspace: end the commands still
    held for the runs before it, whose windows will not come back for them.
    Those of a parent run waiting for this one go on. Told before any window
    knows of the new run, so none here is its own, whatever its id (two runs
    of one task in the same second share it). Returns how many."""
    keys, waiting = _run_keys(project.workspace_path), _waiting_runs(project)
    ended = 0
    for kept in (_jobs, _outcomes):
        for job in [job for job in kept if os.path.normcase(job[0]) in keys and job[1] not in waiting]:
            task = kept.pop(job).task
            if not task.done() and not task.cancelling():
                task.cancel()
                ended += 1
    if ended:
        log.info("pipeline commands: ending %d of the run before the one that started", ended)
    return ended


#: The backend is stopping: no command starts any more.
_closing = False
#: How long shutdown waits for what it ended, out of the few seconds the main
#: process gives the backend to quit (test_shutdown_budget). What is left by
#: then goes on ending beside the later steps, and is on record for the next
#: start (end_orphans).
SHUTDOWN_WAIT_S = 0.5


def open_up() -> None:
    """At startup: commands may run (a stop in this process is over)."""
    global _closing
    _closing = False


def begin_shutdown() -> None:
    """End every command in flight, whatever run or window it is of: each is a
    session of its own and would outlive the backend. Does not wait."""
    global _closing
    _closing = True
    loop = asyncio.get_running_loop()
    for task in list(_in_flight):
        if task.get_loop() is loop and not task.done() and not task.cancelling():
            task.cancel()


async def shutdown() -> None:
    """begin_shutdown, then wait until they are gone (SHUTDOWN_WAIT_S at most)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + SHUTDOWN_WAIT_S
    while True:
        begin_shutdown()
        left = [task for task in _in_flight if task.get_loop() is loop and not task.done()]
        remaining = deadline - loop.time()
        if not left:
            break
        if remaining <= 0:
            log.warning("pipeline commands: %d still ending at shutdown", len(left))
            break
        await asyncio.wait(left, timeout=remaining)
    _jobs.clear()
    _outcomes.clear()


# ── What a backend that went down left running ──────────────────────────────

_groups_lock = threading.Lock()


def groups_file() -> Path:
    from .applog import app_data_dir

    return app_data_dir() / "pipeline-command-groups.json"


def _groups() -> list[dict[str, Any]]:
    try:
        stored = json.loads(groups_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [g for g in stored if isinstance(g, dict) and isinstance(g.get("pid"), int)] if isinstance(stored, list) else []


def _write_groups(groups: list[dict[str, Any]]) -> None:
    path = groups_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(groups), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as err:
        log.warning("pipeline commands: cannot record running groups: %s", err)


def _created(pid: int) -> float:
    import psutil

    try:
        return float(psutil.Process(pid).create_time())
    except (psutil.Error, OSError):
        return 0.0


def _boot_time() -> float:
    import psutil

    return float(psutil.boot_time())


#: How far the boot time of the same boot may move (the system clock was set).
_BOOT_SLACK_S = 60.0


def _still_its_group(pid: int, created: Any) -> bool:
    """Whether group ``pid`` is still the one a command that started at
    ``created`` leads: not when its pid was handed on to another process. With
    its leader gone it is: the id cannot be handed on while members live."""
    now = _created(pid)
    return not now or (isinstance(created, (int, float)) and abs(now - created) <= 1.0)


def _note_group(pid: int, created: float | None) -> None:
    """Keep the process groups of the running commands on disk (POSIX), so a
    backend that starts after this one was killed can end them (end_orphans):
    a command runs in a session of its own and outlives its backend.
    ``created`` is when it started (_created), None once it ended."""
    if osplat.platform_id == "win32":
        return
    with _groups_lock:
        groups = [g for g in _groups() if g["pid"] != pid]
        if created is not None:
            groups.append({"pid": pid, "created": created, "boot": _boot_time()})
        _write_groups(groups)


def end_orphans() -> int:
    """At startup: end the process group of every command the last backend
    left running (it was killed or crashed). A group whose leader is alive but
    is not the process recorded (its pid was handed on) is left alone; one
    whose leader is gone cannot have been handed on while its members live.
    After a restart of the machine no recorded id means anything: none is ended.
    Returns how many groups were ended."""
    if osplat.platform_id == "win32":
        return 0
    ended = 0
    with _groups_lock:
        for group in _groups():
            pid, booted = group["pid"], group.get("boot")
            if not isinstance(booted, (int, float)) or abs(_boot_time() - booted) > _BOOT_SLACK_S:
                continue
            if not _still_its_group(pid, group.get("created")):
                continue
            try:
                os.killpg(pid, signal.SIGKILL)
                ended += 1
            except (ProcessLookupError, PermissionError):
                pass
        _write_groups([])
    if ended:
        log.warning("pipeline commands: ended %d left running by a backend that went down", ended)
    return ended


# ── Running one ──────────────────────────────────────────────────────────────

async def _spawn(command: str, folder: str) -> asyncio.subprocess.Process:
    group = process_tree.own_group_spawn_kwargs()
    if osplat.platform_id == "win32":
        # The line whole (%COMSPEC% /c "<line>"): as an argv, list2cmdline
        # would escape its quotes in a way cmd.exe does not read.
        return await asyncio.create_subprocess_shell(
            command, cwd=folder, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **group,
        )
    return await asyncio.create_subprocess_exec(
        os.environ.get("SHELL") or "/bin/sh", "-lc", command, cwd=folder, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **group,
    )


class _Tail:
    """The last ``limit`` bytes of a stream, readable at any moment: what came
    before a pipe some stray process holds open is not lost."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.kept = bytearray()
        self.cut = False

    async def read(self, stream: asyncio.StreamReader | None) -> None:
        while stream is not None and (chunk := await stream.read(65536)):
            self.kept += chunk
            if len(self.kept) > self.limit:
                del self.kept[: len(self.kept) - self.limit]
                self.cut = True

    def text(self) -> str:
        return self.kept.decode("utf-8", "replace")


async def run(command: str, folder: str, timeout_s: float) -> dict[str, Any]:
    """Run ``command`` in ``folder``. exit_code is None when it timed out and
    was killed with everything it started. The shell's exit ends the command:
    a child it left in the background holds nothing up, and is ended too
    (POSIX).

    Cancelling this ends the command, whenever it lands — also while the
    process is being started — and returns once nothing of it is left: the work
    is a task of its own that is told to stop, never cancelled half-way."""
    stop = asyncio.Event()
    work = asyncio.ensure_future(_run_until(stop, command, folder, timeout_s))
    cancelled = False
    while not work.done():
        try:
            await asyncio.wait({work})
        except asyncio.CancelledError:
            cancelled = True
            stop.set()
    if cancelled:
        if not work.cancelled():
            work.exception()  # read, so a failed start is not reported as unseen
        raise asyncio.CancelledError
    return work.result()


def _end_group(pid: int, created: float) -> None:
    """Kill what is left of a command's process group (POSIX), unless its id,
    the shell's pid, is another process's by now. Windows has no group to ask:
    what a shell that exited by itself left running stays there."""
    if osplat.platform_id != "win32" and _still_its_group(pid, created):
        process_tree.end_contained(pid)


async def _run_until(stop: asyncio.Event, command: str, folder: str, timeout_s: float) -> dict[str, Any]:
    started = time.monotonic()
    process = await _spawn(command, folder)
    job = None
    created = 0.0
    out, err = _Tail(STDOUT_TAIL_BYTES), _Tail(STDERR_TAIL_BYTES)
    readers: list[asyncio.Future[None]] = []
    timed_out = False
    # Nothing is awaited between the process being there and this try.
    try:
        job = process_tree.start_own_group(process.pid)
        created = _created(process.pid)
        readers = [asyncio.ensure_future(out.read(process.stdout)), asyncio.ensure_future(err.read(process.stderr))]
        await asyncio.to_thread(_note_group, process.pid, created)
        # The process itself: ``process.wait()`` on asyncio's own loop also
        # waits for its pipes to close, which a child it left behind puts off.
        deadline = time.monotonic() + timeout_s
        while process.returncode is None and not stop.is_set() and not timed_out:
            await asyncio.sleep(0.02)
            timed_out = process.returncode is None and time.monotonic() >= deadline
        if process.returncode is not None:
            # At once: a child the shell left behind ends here, not after the
            # linger below, by when the group's id may have been handed on.
            _end_group(process.pid, created)
            await asyncio.wait(readers, timeout=LINGER_S)
    finally:
        # However it ended (its own exit, a timeout, the run aborted, the
        # window gone): nothing it started is left running.
        if process.returncode is None:
            ended, job = job, None
            await _kill_tree_and_reap(process, ended)
        # The group outlives the shell that led it.
        _end_group(process.pid, created)
        if job is not None:
            process_tree.release_contained(process.pid, job)
        await asyncio.to_thread(_note_group, process.pid, None)
        # Past this only a process that left the group can hold the pipes.
        if readers:
            try:
                await asyncio.wait(readers, timeout=LINGER_S)
            finally:
                for reader in readers:
                    reader.cancel()
    out_text = out.text()
    output, output_error = output_block(out_text, out.cut)
    return {
        "exit_code": None if timed_out else process.returncode,
        "timed_out": timed_out,
        "stdout": out_text,
        "stderr": err.text(),
        "output": output,
        "output_error": output_error,
        "duration_ms": int((time.monotonic() - started) * 1000),
    }


# ── WS handlers ──────────────────────────────────────────────────────────────

def _line(payload: dict, key: str = "command") -> str | None:
    """The command line of a request: one a graph could hold (pipeline_graph
    refuses a line break, control character or invisible mark in one)."""
    value = payload.get(key)
    ok = isinstance(value, str) and value.strip() and len(value) <= MAX_COMMAND_CHARS
    return value if ok and not pipeline_graph.command_hidden_char(value) else None


def _in_run_graph(command: str, cwd: str, workspace: str) -> bool:
    """Whether the pipeline the run in ``workspace`` is of (a sub-pipeline's,
    while one runs) has a command node of exactly this command and cwd: an
    approval covers a line wherever it is asked for, so without this anyone
    who can reach pipeline.command.run could run any line once approved."""
    from . import app

    project = app.project_store.peek(workspace)
    if project is None:
        return False
    try:
        graph = app.stages_store.get_graph(project.pipeline_id or None)["graph"]
    except (KeyError, LookupError):
        return False
    for node in graph.get("nodes", []) if isinstance(graph, dict) else []:
        config = node.get("command") if isinstance(node, dict) and node.get("kind") == "command" else None
        if isinstance(config, dict) and config.get("command") == command and (config.get("cwd") or "") == cwd:
            return True
    return False


async def _run_vetted(
    command: str, folder: str, cwd: str, workspace: str, run_id: str, timeout_s: float,
) -> dict[str, Any]:
    """Run one line of run ``run_id`` in ``workspace`` in ``folder`` (its
    run_folder): approved, past Guard, and only while that run is going."""
    from . import app
    from .guard import terminal_policy

    digest = _digest(command, folder)
    approvals = await run_in_db_thread(_approved, app.database)
    await asyncio.to_thread(_check_approved, approvals, command, folder)
    if not await run_in_db_thread(_in_run_graph, command, cwd, workspace):
        raise Refused("NOT_IN_PIPELINE", "the pipeline this run is of has no command step with this command and folder")
    refusal = terminal_policy.enforce(command, workspace=folder, pane_id="", via="pipeline.command")
    if refusal is not None:
        raise Refused("GUARD_REFUSED", (
            f"Guard refused this command step: `{refusal.segment[:200]}` — {refusal.reason}. "
            "Change the command, or ask the user to add an allow prefix in Settings → Security."
        ))
    async with _slot():
        # The wait for a slot can be long: the run may have ended before this
        # was in flight, or another be going by now, and a link in the path may
        # lead elsewhere.
        project = await run_in_db_thread(app.project_store.peek, workspace)
        if project is None or project.state != "running" or run_id not in {
            str(project.log_file_name or ""), *_waiting_runs(project),
        }:
            raise Refused("ABORTED", "the pipeline run is not running any more")
        if await asyncio.to_thread(run_folder, cwd, workspace) != folder:
            raise Refused("NOT_APPROVED", "the working directory leads to another folder now; approve the command again")
        # Its scripts may have changed while it waited, too.
        await asyncio.to_thread(_check_approved, await run_in_db_thread(_approved, app.database), command, folder)
        result = await run(command, folder, timeout_s)
    log.info("pipeline command %s: exit %s in %d ms%s", digest[:12], result["exit_code"],
             result["duration_ms"], " (timed out)" if result["timed_out"] else "")
    return result


def _run_of(workspace: str) -> tuple[str, str] | None:
    """(workspace, run id) of the run in ``workspace``, None without one."""
    from . import app

    project = app.project_store.peek(workspace)
    if project is None:
        return None
    return (os.path.normcase(os.path.realpath(workspace)), str(project.log_file_name or ""))


def _track(task: asyncio.Task, workspace: str) -> None:
    """``task`` is in flight for the run in ``workspace`` until it ends."""
    _in_flight[task] = _run_keys(workspace)
    task.add_done_callback(lambda done: _in_flight.pop(done, None))


def _hold(job: tuple[str, str, str], held: _Held) -> None:
    """Hold a node's command, and how it ended for a window that comes back
    for it — unless it was dropped from _jobs before (an abort)."""
    _jobs[job] = held

    def ended(_done: asyncio.Task) -> None:
        if _jobs.get(job) is held:
            del _jobs[job]
            _outcomes[job] = held
            while len(_outcomes) > MAX_OUTCOMES:
                del _outcomes[next(iter(_outcomes))]

    held.task.add_done_callback(ended)


def _claimed(job: tuple[str, str, str] | None, command: str, folder: str) -> _Held:
    """The command held for ``job`` (or how it ended), when it is this one."""
    held = (_jobs.get(job) or _outcomes.get(job)) if job is not None else None
    if held is None or (held.command, held.folder) != (command, folder):
        raise Refused("NOT_RUNNING", "this backend is not running that command and holds no result of it")
    return held


async def _make_way(job: tuple[str, str, str], command: str, folder: str, files: dict[str, str]) -> _Held | None:
    """Before a command starts as node ``job``: the one held for it when it is
    this same one, its files included, and still runs. Anything else held for
    the node goes: a result no one claimed is not this request's, and a command
    still running is ended, and gone, before the new one starts."""
    while True:
        _outcomes.pop(job, None)
        held = _jobs.get(job)
        if held is None:
            return None
        if not held.task.done() and (held.command, held.folder, held.files) == (command, folder, files):
            return held
        del _jobs[job]
        if not held.task.cancelling():
            held.task.cancel()
        await asyncio.wait({held.task})


async def _aborted_gone(workspace: str) -> None:
    """Wait for the commands an abort of the run in ``workspace`` is still
    ending, so a Resume right after it does not run beside what it replaces."""
    keys = _run_keys(workspace)
    ending = [task for task, run_keys in _in_flight.items() if run_keys & keys and task.cancelling()]
    if ending:
        await asyncio.wait(ending)


async def command_run(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{command, cwd?, timeout_ms?, workspace_path, node_id?, claim?} → the
    run's result. Only an approved line runs, and only past Guard. timeout_ms
    counts from when the command starts, not from when it was asked for.

    With ``node_id`` the backend holds the command for that node of the run:
    the request going away (the window's connection dropped) does not end it.
    ``claim`` asks for the result of that one again — waiting for it if it
    still runs — and never starts a command: NOT_RUNNING when this backend has
    none of exactly that command and folder (it restarted, the run was aborted,
    or the result was taken already). A request that is no claim never gets a
    result that is there already; it joins the node's command only while that
    one runs and is the same line, folder and files."""
    command = _line(payload)
    cwd = payload.get("cwd") or ""
    workspace = payload.get("workspace_path")
    timeout_ms = payload.get("timeout_ms", DEFAULT_TIMEOUT_MS)
    node_id = payload.get("node_id") or ""
    claim = payload.get("claim") is True
    if not isinstance(workspace, str) or not workspace or not isinstance(node_id, str) or (claim and not node_id) or (
        command is None or not isinstance(cwd, str)
        or not isinstance(timeout_ms, int) or isinstance(timeout_ms, bool)
        or not MIN_TIMEOUT_MS <= timeout_ms <= MAX_TIMEOUT_MS
    ):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST",
                                           "needs command, workspace_path and an optional cwd, timeout_ms and node_id"))
        return
    waits_for: list[tuple[tuple[str, str, str], _Held]] = []

    async def run_or_take() -> dict[str, Any]:
        if _closing:
            raise Refused("ABORTED", "Navide is stopping")
        folder = await asyncio.to_thread(run_folder, cwd, workspace)
        run = await run_in_db_thread(_run_of, workspace)
        job = (*run, node_id) if run is not None and node_id else None
        held = None
        if claim:
            held = _claimed(job, command, folder)
        else:
            await _aborted_gone(workspace)
            files = await asyncio.to_thread(script_files, command, folder)
            if job is not None:
                held = await _make_way(job, command, folder, files)
            # Nothing is awaited from here to _hold: one command per node.
            if held is None:
                inner = asyncio.ensure_future(_run_vetted(
                    command, folder, cwd, workspace, run[1] if run is not None else "", timeout_ms / 1000))
                _track(inner, workspace)
                held = _Held(inner, command, folder, files)
                if job is not None:
                    _hold(job, held)
        if job is not None:
            waits_for.append((job, held))
        # From here an abort ends it through the command itself (counted once).
        me = asyncio.current_task()
        if me is not None:
            _in_flight.pop(me, None)
        # Shielded: only an abort (which cancels both) ends the command.
        return await asyncio.shield(held.task) if job is not None else await held.task

    # In flight before anything is awaited, so no abort can land unseen; and
    # shielded from this request, so its going away leaves a node's command running.
    task = asyncio.ensure_future(run_or_take())
    _track(task, workspace)
    try:
        answer = make_response(msg_id, msg_type, {"ok": True, **await (asyncio.shield(task) if node_id else task)})
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if current is not None and current.cancelling():
            raise  # this request itself went away, not the run
        answer = make_error(msg_id, msg_type, "ABORTED", "the pipeline run ended before the command did")
    except Refused as err:
        answer = make_error(msg_id, msg_type, err.code, str(err))
    except (OSError, ValueError) as err:
        answer = make_error(msg_id, msg_type, "SPAWN_FAILED", str(err))
    await session.send_json(answer)
    # Delivered: no one takes it again. Not when the connection dropped under
    # the send (which does not raise): the window comes back to claim it.
    if getattr(session, "dead", False):
        return
    for job, held in waits_for:
        if _outcomes.get(job) is held:
            del _outcomes[job]


async def command_cancel(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{workspace_path} → {ended}: end every command of the run there, the ones
    waiting for a slot too. A window that aborts a run sends this first: the
    node states it stores next can take a while, and a command that ended
    meanwhile would let a waiting one start."""
    workspace = payload.get("workspace_path")
    if not isinstance(workspace, str) or not workspace:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "needs workspace_path"))
        return
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "ended": abort_running(workspace)}))


def _folders(items: list, workspace: str) -> list[str]:
    """Each item's run_folder, '' for one that has none."""
    folders = []
    for item in items:
        folder = ""
        if isinstance(item, dict) and isinstance(item.get("command"), str) and isinstance(item.get("cwd", ""), str):
            try:
                folder = run_folder(item.get("cwd", ""), workspace)
            except Refused:
                pass
        folders.append(folder)
    return folders


def _approval_status(items: list, folders: list[str], approvals: dict[str, dict[str, str]]) -> dict[str, list]:
    approved, files, changed, unlocked = [], [], [], []
    for item, folder in zip(items, folders):
        now, why = command_scripts.script_lock(item["command"], folder) if folder else ({}, [])
        was = approvals.get(_digest(item["command"], folder)) if folder else None
        diff = changed_files(was, now) if was is not None else []
        approved.append(was is not None and not diff)
        files.append(now)
        changed.append(diff)
        unlocked.append(why)
    return {"approved": approved, "files": files, "changed": changed, "unlocked": unlocked}


async def command_approvals(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{workspace_path, commands: [{command, cwd}]} → {approved: [bool],
    folders: [str], files: [{path: sha256}], changed: [[path]], unlocked:
    [[reason]]}, in order:
    whether each may run in this workspace, the folder it runs in ('' when it
    has none), the files it names (script_files) — the three are what
    approving it covers — those changed since it was approved, and why the
    files are not all that the line runs (command_scripts.REASONS)."""
    from . import app

    items = payload.get("commands")
    workspace = payload.get("workspace_path") or ""
    if not isinstance(items, list) or len(items) > MAX_APPROVALS_ASKED or not isinstance(workspace, str):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST",
                                           f"commands must be a list of at most {MAX_APPROVALS_ASKED}"))
        return
    folders = await asyncio.to_thread(_folders, items, workspace)
    approvals = await run_in_db_thread(_approved, app.database)
    status = await asyncio.to_thread(_approval_status, items, folders, approvals)
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "folders": folders, **status}))


async def command_approve(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{command, cwd, workspace_path, confirm}: the user approved this line in a
    window, for the folder it runs in now and the files it names as they are
    now. The confirmation names that folder and those files' sha256, so what
    the window showed is what is approved: a script changed meanwhile fails."""
    from . import app

    command = _line(payload)
    cwd = payload.get("cwd") or ""
    workspace = payload.get("workspace_path") or ""
    if command is None or not isinstance(cwd, str) or not isinstance(workspace, str):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "needs command, cwd and workspace_path"))
        return
    try:
        folder = await asyncio.to_thread(run_folder, cwd, workspace)
    except Refused as err:
        await session.send_json(make_error(msg_id, msg_type, err.code, str(err)))
        return
    files = await asyncio.to_thread(script_files, command, folder)
    reason = confirm_token.check(payload.get("confirm"), action=APPROVE_ACTION, device_id="",
                                 subject=approval_subject(command, folder, files))
    if reason:
        await session.send_json(make_error(msg_id, msg_type, "CONFIRMATION_REQUIRED", reason))
        return
    await run_in_db_thread(approve, app.database, command, folder, files)
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "folder": folder, "files": files}))


HANDLERS = {
    "pipeline.command.run": command_run,
    "pipeline.command.cancel": command_cancel,
    "pipeline.command.approvals": command_approvals,
    APPROVE_ACTION: command_approve,
}
