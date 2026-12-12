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
  and cwd in a window (``pipeline.command.approve``, which needs a
  ``confirm_token`` only the main process mints, and only for a window).
  Changing either asks again. Anyone may write a command node; nothing runs
  until a person has seen the line.
- **Guard.** Every run goes through terminal command protection
  (``guard.terminal_policy.enforce``), exactly as a line typed into a
  terminal pane: an approved line Guard refuses is still refused.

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
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from . import confirm_token, pipeline_graph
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
MAX_COMMAND_CHARS = 8000
DEFAULT_TIMEOUT_MS = 10 * 60_000
MIN_TIMEOUT_MS = pipeline_graph.COMMAND_MIN_TIMEOUT_MS
MAX_TIMEOUT_MS = pipeline_graph.COMMAND_MAX_TIMEOUT_MS
#: What a result keeps of each stream: the end, where a script reports.
STDOUT_TAIL_BYTES = 64 * 1024
STDERR_TAIL_BYTES = 8 * 1024

_OUTPUT_RE = re.compile(r"^[ \t]*---OUTPUT-START---[ \t]*$(.*?)^[ \t]*---OUTPUT-END---[ \t]*$", re.M | re.S)


def approval_subject(command: str, cwd: str) -> str:
    """The confirm_token subject for approving ``command`` in ``cwd`` ('' is
    the run's workspace): canonical JSON, as src/shared/canonicalJson.ts
    spells it in the window."""
    return confirm_token.canonical_json({"command": command, "cwd": cwd})


def _digest(command: str, cwd: str) -> str:
    return hashlib.sha256(approval_subject(command, cwd).encode("utf-8")).hexdigest()


def _approved(db: Any) -> list[str]:
    stored = db.kv_get(APPROVED_KEY, [])
    return [d for d in stored if isinstance(d, str)] if isinstance(stored, list) else []


def is_approved(db: Any, command: str, cwd: str) -> bool:
    return _digest(command, cwd) in _approved(db)


def approve(db: Any, command: str, cwd: str) -> None:
    digest = _digest(command, cwd)
    kept = [d for d in _approved(db) if d != digest][-(MAX_APPROVED - 1):]
    db.kv_set(APPROVED_KEY, [*kept, digest], now=int(time.time()))


def output_block(text: str) -> tuple[Any, str]:
    """The JSON of the last ---OUTPUT-START--- … ---OUTPUT-END--- block in
    ``text``: (value, '') — (None, '') with no block, (None, why) when it
    does not parse."""
    blocks = _OUTPUT_RE.findall(text)
    if not blocks:
        return None, ""
    try:
        return json.loads(blocks[-1]), ""
    except ValueError as err:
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


@asynccontextmanager
async def _slot() -> AsyncIterator[None]:
    """Wait for a free slot under Settings → Pipelines' max_parallel_commands
    (None: no cap), read at each wait so a changed setting applies at once."""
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

#: Commands in flight (waiting for a slot or running), by their run's workspace.
_in_flight: dict[str, set[asyncio.Task]] = {}


def abort_running(workspace: str) -> int:
    """End every command the run in ``workspace`` has in flight — the run was
    aborted or reset: a running one is killed with everything it started (its
    process group), one waiting for a slot never starts. Returns how many."""
    tasks = list(_in_flight.get(workspace, ()))
    for task in tasks:
        task.cancel()
    if tasks:
        log.info("pipeline commands: ending %d in flight for an ended run", len(tasks))
    return len(tasks)


# ── Running one ──────────────────────────────────────────────────────────────

def _shell_argv(command: str) -> list[str]:
    if osplat.platform_id == "win32":
        return [os.environ.get("COMSPEC") or "cmd.exe", "/d", "/s", "/c", command]
    return [os.environ.get("SHELL") or "/bin/sh", "-lc", command]


async def _tail(stream: asyncio.StreamReader | None, limit: int) -> bytes:
    kept = bytearray()
    if stream is None:
        return b""
    while chunk := await stream.read(65536):
        kept += chunk
        if len(kept) > limit:
            del kept[: len(kept) - limit]
    return bytes(kept)


async def run(command: str, cwd: str, timeout_s: float) -> dict[str, Any]:
    """Run ``command`` in ``cwd``. exit_code is None when it timed out and
    was killed with everything it started."""
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        *_shell_argv(command),
        cwd=cwd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **process_tree.own_group_spawn_kwargs(),
    )
    job = process_tree.start_own_group(process.pid)
    readers = (
        asyncio.ensure_future(_tail(process.stdout, STDOUT_TAIL_BYTES)),
        asyncio.ensure_future(_tail(process.stderr, STDERR_TAIL_BYTES)),
    )
    timed_out = False
    try:
        await asyncio.wait_for(process.wait(), timeout=timeout_s)
    except asyncio.TimeoutError:
        timed_out = True
    finally:
        # A timeout, or the caller went away (window closed): end the whole tree.
        if process.returncode is None:
            ended, job = job, None
            await _kill_tree_and_reap(process, ended)
        if job is not None:
            process_tree.release_contained(process.pid, job)
    try:
        stdout, stderr = await asyncio.wait_for(asyncio.gather(*readers), timeout=5)
    except asyncio.TimeoutError:
        # A grandchild still holds the pipe open; report what there is.
        for reader in readers:
            reader.cancel()
        stdout, stderr = b"", b""
    out_text = stdout.decode("utf-8", "replace")
    output, output_error = output_block(out_text)
    return {
        "exit_code": None if timed_out else process.returncode,
        "timed_out": timed_out,
        "stdout": out_text,
        "stderr": stderr.decode("utf-8", "replace"),
        "output": output,
        "output_error": output_error,
        "duration_ms": int((time.monotonic() - started) * 1000),
    }


# ── WS handlers ──────────────────────────────────────────────────────────────

def _line(payload: dict, key: str = "command") -> str | None:
    value = payload.get(key)
    return value if isinstance(value, str) and value.strip() and len(value) <= MAX_COMMAND_CHARS else None


async def command_run(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{command, cwd?, timeout_ms?, workspace_path} → the run's result. Only an
    approved line runs, and only past Guard."""
    from . import app
    from .guard import terminal_policy

    command = _line(payload)
    cwd = payload.get("cwd") or ""
    workspace = payload.get("workspace_path")
    timeout_ms = payload.get("timeout_ms", DEFAULT_TIMEOUT_MS)
    if (
        command is None or not isinstance(cwd, str) or not isinstance(workspace, str) or not workspace
        or not isinstance(timeout_ms, int) or isinstance(timeout_ms, bool)
        or not MIN_TIMEOUT_MS <= timeout_ms <= MAX_TIMEOUT_MS
    ):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST",
                                           "needs command, workspace_path and an optional cwd and timeout_ms"))
        return
    if not await run_in_db_thread(is_approved, app.database, command, cwd):
        await session.send_json(make_error(msg_id, msg_type, "NOT_APPROVED",
                                           "approve this command in the pipeline editor before it runs"))
        return
    refusal = terminal_policy.enforce(command, workspace=workspace, pane_id="", via="pipeline.command")
    if refusal is not None:
        await session.send_json(make_error(msg_id, msg_type, "GUARD_REFUSED", refusal.message()))
        return
    where = str(Path(cwd or workspace).expanduser())
    if not Path(where).is_dir():
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"no such directory: {where}"))
        return
    async def slotted() -> dict[str, Any]:
        async with _slot():
            return await run(command, where, timeout_ms / 1000)

    task = asyncio.ensure_future(slotted())
    in_flight = _in_flight.setdefault(workspace, set())
    in_flight.add(task)
    try:
        result = await task
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if current is not None and current.cancelling():
            raise  # this request itself went away, not the run
        await session.send_json(make_error(msg_id, msg_type, "ABORTED", "the pipeline run ended before the command did"))
        return
    except OSError as err:
        await session.send_json(make_error(msg_id, msg_type, "SPAWN_FAILED", str(err)))
        return
    finally:
        in_flight.discard(task)
        if not in_flight and _in_flight.get(workspace) is in_flight:
            del _in_flight[workspace]
    log.info("pipeline command %s: exit %s in %d ms%s", _digest(command, cwd)[:12], result["exit_code"],
             result["duration_ms"], " (timed out)" if result["timed_out"] else "")
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, **result}))


async def command_approvals(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{commands: [{command, cwd}]} → {approved: [bool]}, in order."""
    from . import app

    items = payload.get("commands")
    if not isinstance(items, list) or len(items) > 500:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "commands must be a list"))
        return
    approved = await run_in_db_thread(_approved, app.database)
    answer = [
        isinstance(item, dict) and isinstance(item.get("command"), str) and isinstance(item.get("cwd", ""), str)
        and _digest(item["command"], item.get("cwd", "")) in approved
        for item in items
    ]
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "approved": answer}))


async def command_approve(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{command, cwd, confirm}: the user approved this line in a window."""
    from . import app

    command = _line(payload)
    cwd = payload.get("cwd") or ""
    if command is None or not isinstance(cwd, str):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "needs command and cwd"))
        return
    reason = confirm_token.check(payload.get("confirm"), action=APPROVE_ACTION, device_id="",
                                 subject=approval_subject(command, cwd))
    if reason:
        await session.send_json(make_error(msg_id, msg_type, "CONFIRMATION_REQUIRED", reason))
        return
    await run_in_db_thread(approve, app.database, command, cwd)
    await session.send_json(make_response(msg_id, msg_type, {"ok": True}))


HANDLERS = {
    "pipeline.command.run": command_run,
    "pipeline.command.approvals": command_approvals,
    APPROVE_ACTION: command_approve,
}
