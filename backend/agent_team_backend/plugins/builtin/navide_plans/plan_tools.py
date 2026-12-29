"""The ``plan_*`` MCP tools — the ``navide.plans`` plugin's contribution.

These are the only tools in Navide's MCP server that are not core: plans are a
feature domain, and this plugin owns it. They are installed onto the core
server through ``PluginContext.register_mcp_tools`` rather than served from a
second endpoint, so an agent sees one tool list, not two.

The caller identity comes from :mod:`agent_team_backend.mcp_server.toolkit` —
the public half of that contract. Nothing here reaches into the server
module's privates.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
from datetime import datetime, timezone
from html import escape as html_escape
from pathlib import Path
from typing import Any

from agent_team_backend.fs_service import FsError, _resolve_safe, write_file
from agent_team_backend.mcp_server.toolkit import (
    Caller,
    caller_actor,
    caller_workspace,
    resolve_caller,
    workspace_mismatch_warning,
)
from agent_team_backend.plan_index import resolve_plan_root
from agent_team_backend.plugins.builtin.navide_plans.plan_meta import (
    PLAN_STAGES,
    TODO_OWNERS,
    TODO_STATUSES,
    parse_plan_meta,
    write_plan_meta,
)
from agent_team_backend.plan_provisioning import TEMPLATE_FILENAME, ensure_plan_assets
from mcp.server.fastmcp import Context

log = logging.getLogger(__name__)

PLANS_REL_DIR = ".agent-team/plans"
_LEGACY_SAFE_BEFORE_DISPATCH = "legacy-safe-before-dispatch"
_READ_ONLY_PLAN_METHODS = frozenset({"plans.list", "plans.read"})
_MUTATING_PLAN_METHODS = frozenset({
    "plans.create",
    "plans.update_stage",
    "plans.update_todo",
    "plans.add_note",
    "plans.add_todo",
})
# Report-block methods exist only in the Plans plugin (1.2.0+); there is no
# local fallback for them, so a Host that cannot route one is an error.
_BLOCK_PLAN_METHODS = frozenset({
    "plans.set_block",
    "plans.remove_block",
    "plans.check_blocks",
})
#: Raised when a report-block call cannot reach the Plans plugin's backend.
BLOCKS_NEED_PLUGIN_MESSAGE = (
    "PLUGIN_TOOL_UNAVAILABLE: report blocks and templates need the Plans plugin "
    "1.2.0 or later running in the Navide app; nothing was written. Open Navide "
    "(update the Plans plugin if it is older) and retry, or create the plan "
    "without template/blocks."
)
# Failures that mean no Host session can serve the call. They stay failures
# (no local fallback without the Host's disposition); the hint tells the
# agent what the user has to do. Codes are passed through unchanged.
_NO_HOST_SESSION_HINTS = {
    "host_unavailable": (
        " - the Navide app is not running or has no Host session;"
        " open Navide and retry."
    ),
    "BACKEND_UNAVAILABLE": (
        " - the Plans backend in the Navide app is not ready;"
        " open Navide (or reopen its Plans view) and retry."
    ),
}


#: The agent-tools contract's PLUGIN_TOOL_UNAVAILABLE / plugin-disabled refusal,
#: worded like the Host's.
PLANS_DISABLED_MESSAGE = (
    "PLUGIN_TOOL_UNAVAILABLE (plugin-disabled): Navide plugin Plans is disabled. "
    "Enable it in Settings → Navide Plugins."
)


#: Longest pane label sent to the Host, in UTF-16 code units (the Host's unit).
PANE_LABEL_MAX = 200

# What JavaScript's String.prototype.trim removes (WhiteSpace and
# LineTerminator), so the label is judged exactly as the Host's
# isInitiatorPane judges it.
_JS_TRIM = (
    "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006"
    "\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)


def _pane_label_accepted(value: str) -> bool:
    """True when both the Host (JS trim, UTF-16 length) and the Plans
    backend (Python strip, code points) accept ``value`` as initiator.pane."""
    return (
        bool(value.strip(_JS_TRIM))
        and bool(value.strip())
        and len(value.encode("utf-16-le", "surrogatepass")) // 2 <= PANE_LABEL_MAX
    )


def _caller_pane(caller: Caller) -> str | None:
    """The calling pane's name, else its id, for version records; None when
    neither would pass the Host's check, so the request keeps its four keys.

    Only a pane caller has one; the label is never a credential, token or
    profile, just what the user sees on the pane."""
    if caller.kind != "pane" or not caller.pane_id:
        return None
    from agent_team_backend import agent_messaging

    entry = agent_messaging.get(caller.pane_id)
    name = getattr(entry, "name", "") or ""
    if isinstance(name, str) and _pane_label_accepted(name.strip(_JS_TRIM)):
        return name.strip(_JS_TRIM)
    return caller.pane_id if _pane_label_accepted(caller.pane_id) else None


async def _host_agent_plan_call(
    caller: Caller,
    workspace_path: str,
    name: str,
    arguments: dict[str, Any],
) -> Any:
    """Route through the Host; recover only from its pre-dispatch verdict.

    Read-only operations deliberately use the same Host-minted disposition as
    mutations: a generic availability response cannot prove the current agent
    Execution Policy still permits the filesystem operation.
    """
    from agent_team_backend import app
    from agent_team_backend.mcp_server.server import request_host_agent_workspace_backend

    if app.plans_plugin_disabled():
        # A CLI that cached tools/list still reaches here. The Host refuses the
        # same way; nothing below may serve the call locally instead.
        raise FsError(PLANS_DISABLED_MESSAGE, code="PLUGIN_TOOL_UNAVAILABLE")
    pane = _caller_pane(caller)
    response = await request_host_agent_workspace_backend(
        "navide.plans",
        workspace_path,
        {"reqId": f"mcp:{secrets.token_hex(16)}", "name": name, "args": arguments},
        caller=caller,
        pane=pane,
    )
    if (
        name in _READ_ONLY_PLAN_METHODS and isinstance(response, dict) and
        response.get("ok") is False and response.get("error_code") == "host_timeout"
    ):
        # One slow Host answer (a stalled event loop, a child still starting)
        # should not fail a read; reads are safe to repeat. Mutations are not.
        response = await request_host_agent_workspace_backend(
            "navide.plans",
            workspace_path,
            {"reqId": f"mcp:{secrets.token_hex(16)}", "name": name, "args": arguments},
            caller=caller,
            pane=pane,
        )
    if not isinstance(response, dict):
        raise FsError("production Plans Host reply was malformed", code="BACKEND_UNAVAILABLE")
    if response.get("ok") is True:
        if "result" not in response:
            raise FsError("production Plans Host reply was malformed", code="BACKEND_UNAVAILABLE")
        return response["result"]
    if response.get("ok") is not False:
        raise FsError("production Plans Host reply was malformed", code="BACKEND_UNAVAILABLE")

    error = response.get("error")
    error_code = response.get("error_code")
    if isinstance(error, dict):
        error_code = error.get("code") or error_code
        message = error.get("message")
    else:
        message = error
    if (
        name in _READ_ONLY_PLAN_METHODS | _MUTATING_PLAN_METHODS | _BLOCK_PLAN_METHODS and
        response.get("recoveryDisposition") == _LEGACY_SAFE_BEFORE_DISPATCH
    ):
        if not isinstance(error, dict) or not isinstance(error.get("code"), str):
            raise FsError("production Plans Host reply was malformed", code="BACKEND_UNAVAILABLE")
        # This exact value is a Host capability verdict, never an inference
        # from an error code. It is required for both the read-only recovery
        # path and every mutation path.
        # Counted so the core's local fallback can be observed before it is
        # removed; the Host has already restarted the child and retried once.
        log.warning(
            "plans core fallback: Host could not dispatch %s (%s) after restart and retry",
            name,
            error["code"],
        )
        return _NO_HOST_ROUTE
    code = error_code if isinstance(error_code, str) else "BACKEND_UNAVAILABLE"
    raise FsError(
        str(message or "production Plans backend request was denied") + _NO_HOST_SESSION_HINTS.get(code, ""),
        code=code,
    )


_NO_HOST_ROUTE = object()

_READ_RETRIES = 3


async def _read_plan_via_host(caller: Caller, workspace_path: str, rel_path: str) -> Any:
    """Assemble a plan of any size from the Host's paged ``plans.read``.

    A document that fits one page arrives as a single reply. A larger one
    carries ``eof: false`` and ``next_offset``; pages are fetched until the
    end and joined. If the file changes between pages the read restarts, so
    two versions are never spliced together.
    """
    for _ in range(_READ_RETRIES):
        first = await _host_agent_plan_call(caller, workspace_path, "plans.read", {"rel_path": rel_path})
        if first is _NO_HOST_ROUTE or not isinstance(first, dict) or first.get("eof") is not False:
            return first
        parts = [str(first.get("html", ""))]
        next_offset = first.get("next_offset")
        stable = True
        while True:
            if not isinstance(next_offset, int) or isinstance(next_offset, bool):
                raise FsError("plan read returned no next_offset", code="BACKEND_UNAVAILABLE")
            page = await _host_agent_plan_call(
                caller, workspace_path, "plans.read", {"rel_path": rel_path, "offset": next_offset}
            )
            if not isinstance(page, dict) or page is _NO_HOST_ROUTE:
                raise FsError("plan read page was malformed", code="BACKEND_UNAVAILABLE")
            if page.get("mtime") != first.get("mtime"):
                stable = False
                break
            parts.append(str(page.get("html", "")))
            if page.get("eof") is not False:
                break
            following = page.get("next_offset")
            if not isinstance(following, int) or following <= next_offset:
                raise FsError("plan read made no progress", code="BACKEND_UNAVAILABLE")
            next_offset = following
        if stable:
            whole = {k: v for k, v in first.items() if k not in ("size", "offset", "eof", "next_offset")}
            whole["html"] = "".join(parts)
            return whole
    raise FsError(f"plan changed while it was being read: {rel_path}; retry", code="CONFLICT")


# ── sync filesystem layer (runs in a worker thread) ─────────────────────────


def _plans_root(workspace_path: str) -> Path:
    """Resolve the plans dir under the workspace (raises FsError on escape)."""
    return _resolve_safe(workspace_path, PLANS_REL_DIR)


def _plan_rel_path(filename: str) -> str:
    """Workspace-relative path of a plan file — the form every tool returns.

    Agents echo returned paths into the terminal, where Navide's cmd+click
    router only recognizes the full ``.agent-team/plans/…`` form.
    """
    return f"{PLANS_REL_DIR}/{filename}"


def _plan_filename(rel_path: str) -> str:
    """Bare filename from either accepted input form (full path or filename)."""
    cleaned = str(rel_path or "").strip().lstrip("/")
    prefix = f"{PLANS_REL_DIR}/"
    return cleaned[len(prefix) :] if cleaned.startswith(prefix) else cleaned


def _todo_summary(meta: dict[str, Any]) -> dict[str, Any]:
    """Summarize the meta's todos as {total, by_status, awaiting_user} counts.

    `awaiting_user` is the count of unfinished todos nobody but the user can
    do — a manual verification, a decision, a credential only they hold. It is
    surfaced in the listing because otherwise it is invisible: a finished
    write-up whose only remaining item is "verify on a real machine" looks
    exactly like an untouched plan, and the reader has to open every document
    to tell which ones are actually waiting on them.
    """
    counts: dict[str, int] = {}
    total = 0
    awaiting_user = 0
    todos = meta.get("todos")
    if isinstance(todos, list):
        for todo in todos:
            if not isinstance(todo, dict):
                continue
            total += 1
            status = todo.get("status")
            key = status if isinstance(status, str) and status else "unknown"
            counts[key] = counts.get(key, 0) + 1
            if todo.get("owner") == "user" and key not in ("done", "skipped"):
                awaiting_user += 1
    return {"total": total, "by_status": counts, "awaiting_user": awaiting_user}


def _list_plans_sync(workspace_path: str) -> list[dict[str, Any]]:
    root = _plans_root(workspace_path)
    if not root.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.html")):
        # `_`-prefixed files are provisioned assets (_template.html), not plans.
        if path.name.startswith("_") or not path.is_file():
            continue
        try:
            html = path.read_text(encoding="utf-8", errors="replace")
            stat = path.stat()
        except OSError as error:
            # Never drop a plan document from the list: an unreadable one is
            # listed with the reason so the user can see it exists.
            entries.append(
                {
                    "rel_path": _plan_rel_path(path.name),
                    "name": path.name,
                    "stage": None,
                    "overview": "",
                    "todos": {"total": 0, "by_status": {}, "awaiting_user": 0},
                    "mtime": None,
                    "kind": "unreadable",
                    "reason": f"could not be read ({error.strerror or type(error).__name__})",
                }
            )
            continue
        meta = parse_plan_meta(html)
        if meta is None:
            # No usable plan-meta island: still a document the user owns, so
            # it is listed (kind "document") rather than hidden.
            entries.append(
                {
                    "rel_path": _plan_rel_path(path.name),
                    "name": path.name,
                    "stage": None,
                    "overview": "",
                    "todos": {"total": 0, "by_status": {}, "awaiting_user": 0},
                    "mtime": stat.st_mtime,
                    "kind": "document",
                    "reason": "missing or invalid plan-meta",
                    "size": stat.st_size,
                }
            )
            continue
        entries.append(
            {
                "rel_path": _plan_rel_path(path.name),
                "name": meta.get("name"),
                "stage": meta.get("stage"),
                "overview": meta.get("overview"),
                "todos": _todo_summary(meta),
                "mtime": stat.st_mtime,
            }
        )
    return entries


def _plan_target(workspace_path: str, rel_path: str) -> Path:
    """Resolve ``rel_path`` inside the plans dir; FsError when it escapes."""
    root = _plans_root(workspace_path)
    target = _resolve_safe(workspace_path, _plan_rel_path(_plan_filename(rel_path)))
    if target == root or not target.is_relative_to(root):
        raise FsError("path escapes the plans directory")
    return target


def _read_plan_sync(workspace_path: str, rel_path: str) -> dict[str, Any]:
    target = _plan_target(workspace_path, rel_path)
    if not target.is_file():
        raise FsError(f"plan not found: {rel_path}")
    html = target.read_text(encoding="utf-8", errors="replace")
    return {
        "rel_path": _plan_rel_path(_plan_filename(rel_path)),
        "meta": parse_plan_meta(html),
        "html": html,
    }


def _require_plan_sync(workspace_path: str, rel_path: str) -> None:
    """Assert the plan exists inside the plans subtree (same guard as reads)."""
    target = _plan_target(workspace_path, rel_path)
    if not target.is_file():
        raise FsError(f"plan not found: {rel_path}")


# ── write layer ─────────────────────────────────────────────────────────────

_TEMPLATE_TODO_LI_RE = re.compile(
    r"<li data-status=\"pending\" data-todo-id=\"phase-a\">[\s\S]*?</li>"
)
_PLACEHOLDER_RE = re.compile(r"\{\{[^{}]*\}\}")
_TODO_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
_NOTE_ID_RE = re.compile(r"n(\d+)")
_AUTO_TODO_ID_RE = re.compile(r"t(\d+)")
_TODO_ROW_RE = re.compile(
    r"<li\b[^>]*\bdata-todo-id=[\"']([^\"']*)[\"'][^>]*>[\s\S]*?</li>", re.IGNORECASE
)
_EMPTY_TODO_LIST_RE = re.compile(
    r"(<ul\b[^>]*\bclass=[\"'][^\"']*\btodos\b[^\"']*[\"'][^>]*>)((?:\s|<!--[\s\S]*?-->)*)(</ul>)",
    re.IGNORECASE,
)
_TODO_MARKUP_WARNING = (
    "the todo was added to plan-meta, but its visible row was not inserted: "
    "no todo list (or no row for `after`) was found in the document"
)


def _load_plan_for_write(workspace_path: str, rel_path: str) -> tuple[str, dict[str, Any], float]:
    """Read a plan for a mutate-and-save cycle: (html, meta, mtime).

    mtime is taken BEFORE the read so a write racing in between fails the
    ``expected_mtime`` check in :func:`_save_plan` instead of going unnoticed.
    """
    target = _plan_target(workspace_path, rel_path)
    if not target.is_file():
        raise FsError(f"plan not found: {rel_path}")
    mtime = target.stat().st_mtime
    html = target.read_text(encoding="utf-8")
    meta = parse_plan_meta(html)
    if meta is None:
        raise FsError(f"not a plan document (missing/invalid plan-meta): {rel_path}")
    return html, meta, mtime


def _save_plan(
    workspace_path: str, rel_path: str, content: str, expected_mtime: float | None = None
) -> None:
    """Persist plan HTML via fs_service.write_file (atomic tmp+replace).

    ``expected_mtime`` is fs_service's optimistic lock: the write is refused
    when the file changed on disk since :func:`_load_plan_for_write` read it.
    """
    result = write_file(
        workspace_path,
        _plan_rel_path(_plan_filename(rel_path)),
        content,
        expected_mtime=expected_mtime,
    )
    if not result.get("ok"):
        if result.get("conflict"):
            raise FsError(
                f"conflict: {rel_path} changed on disk during the update; re-read and retry"
            )
        raise FsError(str(result.get("error") or "write failed"))


def _normalize_todos(
    todos: list[str | dict[str, str]], status: str = "pending"
) -> list[dict[str, str]]:
    """Validate the plan_create todos param into [{id, content, status}].

    `status` is what every todo starts at. A document created straight at
    "done" is a record of work already finished, so its todos are its sections,
    not things anyone is going to tick off later — leaving them pending would
    render as "0/8 done" on a document that is complete.
    """
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(todos):
        owner = ""
        if isinstance(item, str):
            todo_id, content = "", item
        elif isinstance(item, dict):
            todo_id = str(item.get("id") or "")
            content = str(item.get("content") or "")
            owner = str(item.get("owner") or "")
        else:
            raise FsError("each todo must be a string or a {id?, content, owner?} object")
        if owner and owner not in TODO_OWNERS:
            raise FsError(f"invalid todo owner: {owner!r} (valid: {', '.join(sorted(TODO_OWNERS))})")
        content = content.strip()
        if not content:
            raise FsError(f"todo #{index + 1} has empty content")
        todo_id = todo_id.strip() or f"t{index + 1}"
        if _TODO_ID_RE.fullmatch(todo_id) is None:
            raise FsError(f"invalid todo id {todo_id!r} (use kebab-case: [a-z0-9-])")
        if todo_id in seen:
            raise FsError(f"duplicate todo id: {todo_id}")
        seen.add(todo_id)
        entry = {"id": todo_id, "content": content, "status": status}
        # Omitted rather than written as "agent": the default needs no storage,
        # and an absent key keeps existing documents byte-identical on rewrite.
        if owner == "user":
            entry["owner"] = owner
        normalized.append(entry)
    return normalized


def _todos_markup(todos: list[dict[str, str]]) -> str:
    """Render todo <li> rows in the template's shape (ids pre-validated)."""
    return "\n        ".join(
        f'<li data-status="{todo["status"]}" data-todo-id="{todo["id"]}">\n'
        f'          <span class="st">{todo["status"]}</span>\n'
        f"          <span>{html_escape(todo['content'])}</span>\n"
        f"        </li>"
        for todo in todos
    )


def _create_plan_sync(
    workspace_path: str,
    name: str,
    overview: str,
    todos: list[str | dict[str, str]],
    stage: str = "draft",
) -> dict[str, Any]:
    name = name.strip()
    if not name:
        raise FsError("plan name must be non-empty")
    stage = (stage or "draft").strip() or "draft"
    if stage not in PLAN_STAGES:
        raise FsError(f"invalid stage: {stage!r} (valid: {', '.join(sorted(PLAN_STAGES))})")
    overview = overview.strip()
    normalized = _normalize_todos(todos, "done" if stage == "done" else "pending")
    root = _plans_root(workspace_path)
    template = root / TEMPLATE_FILENAME
    if not template.is_file():
        # Same idempotent helper the workspace-open funnel uses; it fills in
        # missing bundled assets without touching existing files.
        ensure_plan_assets(workspace_path)
    if not template.is_file():
        raise FsError(
            f"plan template missing: {PLANS_REL_DIR}/{TEMPLATE_FILENAME} (provisioning failed)"
        )
    content = template.read_text(encoding="utf-8")

    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60].rstrip("-") or "plan"
    for _ in range(16):
        filename = f"{slug}_{secrets.token_hex(3)}.html"
        if not (root / filename).exists():
            break
    else:
        raise FsError("could not allocate a unique plan filename")

    # Fill the supplied placeholders and sweep the remaining {{…}} scaffolding
    # (Goals/Risks/etc. prose the caller does not supply) in a single pass, with
    # a function replacement. Sweeping afterwards instead would rewrite a
    # caller's own "{{…}}" to TBD, leaving the visible markup disagreeing with
    # plan-meta; re.sub never rescans what a callback returns. The todo rows go
    # in after the sweep for the same reason.
    replacements = {
        "{{PLAN_NAME}}": html_escape(name),
        "{{ONE_SENTENCE_OVERVIEW}}": html_escape(overview),
        "{{PHASE_A_TITLE}}": "Todos",
    }
    content = _PLACEHOLDER_RE.sub(lambda match: replacements.get(match.group(0), "TBD"), content)
    content = _TEMPLATE_TODO_LI_RE.sub(lambda _m: _todos_markup(normalized), content, count=1)
    # Stages past the approval gate imply the gate was passed, and the visible
    # badge is written from the meta, so both have to be set here rather than
    # left for a follow-up plan_update_stage call.
    approved_at = (
        datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if stage in ("approved", "in-progress", "done")
        else None
    )
    meta = {
        "schemaVersion": 1,
        "name": name,
        "overview": overview,
        "stage": stage,
        "approvedAt": approved_at,
        "todos": normalized,
        "reviewNotes": [],
    }
    content = content.replace('<span class="pill draft">draft</span>',
                              f'<span class="pill {stage}">{stage}</span>')
    content = write_plan_meta(content, meta)
    _save_plan(workspace_path, filename, content)
    return {"rel_path": _plan_rel_path(filename), "name": name, "stage": stage}


def _update_stage_sync(workspace_path: str, rel_path: str, stage: str) -> dict[str, Any]:
    if stage not in PLAN_STAGES:
        raise FsError(f"invalid stage: {stage!r} (valid: {', '.join(sorted(PLAN_STAGES))})")
    html, meta, mtime = _load_plan_for_write(workspace_path, rel_path)
    meta["stage"] = stage
    if stage == "approved":
        meta["approvedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _save_plan(workspace_path, rel_path, write_plan_meta(html, meta), expected_mtime=mtime)
    return {"stage": stage, "approvedAt": meta.get("approvedAt")}


def _update_todo_sync(
    workspace_path: str, rel_path: str, todo_id: str, status: str, owner: str = ""
) -> dict[str, Any]:
    if owner and owner not in TODO_OWNERS:
        raise FsError(f"invalid todo owner: {owner!r} (valid: {', '.join(sorted(TODO_OWNERS))})")
    if status not in TODO_STATUSES:
        raise FsError(f"invalid status: {status!r} (valid: {', '.join(sorted(TODO_STATUSES))})")
    html, meta, mtime = _load_plan_for_write(workspace_path, rel_path)
    todos = meta.get("todos")
    todos = todos if isinstance(todos, list) else []
    target = next(
        (t for t in todos if isinstance(t, dict) and t.get("id") == todo_id), None
    )
    if target is None:
        valid = [t["id"] for t in todos if isinstance(t, dict) and isinstance(t.get("id"), str)]
        raise FsError(f"unknown todo id: {todo_id!r} (valid ids: {', '.join(valid) or 'none'})")
    target["status"] = status
    if owner == "user":
        target["owner"] = owner
    elif owner == "agent":
        # Back to the default, which is stored by being absent.
        target.pop("owner", None)
    _save_plan(workspace_path, rel_path, write_plan_meta(html, meta), expected_mtime=mtime)
    return dict(target)


def _add_note_sync(
    workspace_path: str, rel_path: str, text: str, author: str
) -> dict[str, Any]:
    if author not in ("user", "ai"):
        raise FsError(f"invalid author: {author!r} (valid: user, ai)")
    text = text.strip()
    if not text:
        raise FsError("note text must be non-empty")
    html, meta, mtime = _load_plan_for_write(workspace_path, rel_path)
    notes = meta.get("reviewNotes")
    if not isinstance(notes, list):
        notes = []
        meta["reviewNotes"] = notes
    max_num = 0
    for existing in notes:
        if isinstance(existing, dict):
            match = _NOTE_ID_RE.fullmatch(str(existing.get("id") or ""))
            if match:
                max_num = max(max_num, int(match.group(1)))
    note = {"id": f"n{max_num + 1}", "author": author, "text": text, "resolved": False, "reply": ""}
    notes.append(note)
    _save_plan(workspace_path, rel_path, write_plan_meta(html, meta), expected_mtime=mtime)
    return dict(note)


def _add_todo_refusal(
    meta: dict[str, Any], html: str, content: str, todo_id: str, owner: str, status: str, after: str
) -> str | None:
    """Why ``plan_add_todo`` must refuse these arguments, or None when it may proceed.

    Ids already used by a visible row count as taken too, so the new todo can
    never produce a second row with the same id.
    """
    if owner and owner not in TODO_OWNERS:
        return f"invalid todo owner: {owner!r} (valid: {', '.join(sorted(TODO_OWNERS))})"
    if status not in TODO_STATUSES:
        return f"invalid status: {status!r} (valid: {', '.join(sorted(TODO_STATUSES))})"
    if not content.strip():
        return "todo content must be non-empty"
    todos = meta.get("todos")
    valid = [
        t["id"] for t in (todos if isinstance(todos, list) else [])
        if isinstance(t, dict) and isinstance(t.get("id"), str)
    ]
    if todo_id:
        if _TODO_ID_RE.fullmatch(todo_id) is None:
            return f"invalid todo id {todo_id!r} (use kebab-case: [a-z0-9-])"
        if todo_id in valid or todo_id in _TODO_ROW_RE.findall(html):
            return f"duplicate todo id: {todo_id}"
    if after and after not in valid:
        return f"unknown todo id: {after!r} (valid ids: {', '.join(valid) or 'none'})"
    return None


def _insert_todo_markup(html: str, todo: dict[str, str], after: str) -> str | None:
    """Insert the todo's visible row; None when there is nowhere to put it.

    The row goes after ``after``'s row, or after the last todo row. A document
    whose todo list exists but is empty gets it as that list's first row.
    """
    row = _todos_markup([todo])
    rows = list(_TODO_ROW_RE.finditer(html))
    if after:
        anchor = next((m for m in rows if m.group(1) == after), None)
    else:
        anchor = rows[-1] if rows else None
    if anchor is not None:
        line_start = html.rfind("\n", 0, anchor.start()) + 1
        indent = html[line_start : anchor.start()]
        indent = indent if not indent.strip() else ""
        return f"{html[: anchor.end()]}\n{indent}{row}{html[anchor.end() :]}"
    if after or rows:
        return None
    empty = _EMPTY_TODO_LIST_RE.search(html)
    if empty is None:
        return None
    return f"{html[: empty.end(2)]}{row}\n{html[empty.start(3) :]}"


def _add_todo_sync(
    workspace_path: str,
    rel_path: str,
    content: str,
    todo_id: str = "",
    owner: str = "",
    status: str = "pending",
    after: str = "",
) -> dict[str, Any]:
    todo_id, after = todo_id.strip(), after.strip()
    html, meta, mtime = _load_plan_for_write(workspace_path, rel_path)
    refusal = _add_todo_refusal(meta, html, content, todo_id, owner, status, after)
    if refusal:
        raise FsError(refusal)
    todos = meta.get("todos")
    if not isinstance(todos, list):
        todos = []
        meta["todos"] = todos
    if not todo_id:
        taken = [t.get("id") for t in todos if isinstance(t, dict)] + _TODO_ROW_RE.findall(html)
        numbers = [int(m.group(1)) for m in map(_AUTO_TODO_ID_RE.fullmatch, map(str, taken)) if m]
        todo_id = f"t{max(numbers, default=0) + 1}"
    todo = {"id": todo_id, "content": content.strip(), "status": status}
    # Same storage rule as plan_create: the "agent" default is an absent key.
    if owner == "user":
        todo["owner"] = owner
    index = len(todos)
    if after:
        index = next(i + 1 for i, t in enumerate(todos) if isinstance(t, dict) and t.get("id") == after)
    todos.insert(index, todo)
    inserted = _insert_todo_markup(html, todo, after)
    _save_plan(
        workspace_path, rel_path, write_plan_meta(inserted or html, meta), expected_mtime=mtime
    )
    result: dict[str, Any] = dict(todo)
    if inserted is None:
        result["warning"] = _TODO_MARKUP_WARNING
    return result


# ── MCP tools ───────────────────────────────────────────────────────────────


async def plan_list(ctx: Context, workspace_path: str = "") -> list[dict[str, Any]]:
    """List plan documents in the workspace's .agent-team/plans/ directory.

    Skips only provisioned assets (basename starting with "_"); no plan
    document is ever left out, whatever its size or condition. Each entry has:
    rel_path (workspace-relative, e.g. ".agent-team/plans/foo.html" — pass it
    to plan_read), name, stage, overview, todos ({total, by_status} counts),
    mtime (epoch seconds). A document whose plan-meta is missing, broken or
    unreadable is still listed, with "kind" ("document" or "unreadable") and a
    "reason" saying why (and "size" in bytes). Every entry always carries
    rel_path, name, stage, overview, todos, mtime, so nothing is left out.

    workspace_path defaults to your own pane's workspace; pass it only to read
    another project's plans.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    routed = await _host_agent_plan_call(caller, workspace_path, "plans.list", {})
    if routed is not _NO_HOST_ROUTE:
        return routed
    return await asyncio.to_thread(_list_plans_sync, workspace_path)


async def plan_read(rel_path: str, ctx: Context, workspace_path: str = "") -> dict[str, Any]:
    """Read one plan document from the workspace's .agent-team/plans/ directory.

    rel_path is the workspace-relative path returned by plan_list (a bare
    filename is also accepted). Returns {rel_path, meta, html}: the parsed
    plan-meta dict (null if the island is missing/invalid) and the raw file
    content.

    workspace_path defaults to your own pane's workspace; pass it only to read
    another project's plan.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    routed = await _read_plan_via_host(caller, workspace_path, rel_path)
    if routed is not _NO_HOST_ROUTE:
        return routed
    return await asyncio.to_thread(_read_plan_sync, workspace_path, rel_path)


async def plan_create(
    name: str,
    overview: str,
    todos: list[str | dict[str, str]],
    ctx: Context,
    workspace_path: str = "",
    stage: str = "draft",
    template: str = "",
    blocks: list[dict[str, Any]] | None = None,
    user_instruction: str = "",
) -> dict[str, Any]:
    """Create a new plan document in the workspace's .agent-team/plans/ directory.

    The file is copied from the provisioned _template.html, named
    <kebab-slug>_<6-hex>.html per the plan spec. The Plans backend fails when
    the template is missing; only the degraded fallback provisions it first.
    Each todos
    item is either a plain string (the todo content; id auto-assigned as t1,
    t2, ...) or a {"id": "<kebab-case>", "content": "...", "owner": "user"}
    object. Set `owner: "user"` on anything only the user can do — a manual
    verification, a decision, a credential only they hold. Those are the items
    nobody comes back to tick off, and without the marker a finished document
    waiting on one verification is indistinguishable from an untouched plan.
    name/overview/todos are written to both the plan-meta island and the
    visible markup.

    `stage` is where the document starts, "draft" by default — a plan you are
    about to have approved. Pass "done" for a document that RECORDS work
    already finished (a report, an audit, an inventory): it is not waiting for
    anyone, and its todos are its sections, so they are created "done" too.
    Using "in-review" for a finished report is the common mistake — that stage
    means "blocked until the user approves it", which a report never is.
    Stages at or past the approval gate ("approved", "in-progress", "done")
    also stamp approvedAt, so no follow-up plan_update_stage call is needed.
    Starting at "approved" or "in-progress" is approving the plan, which is
    the user's call: pass
    user_instruction as plan_update_stage describes, or the answer is
    {ok: true, status: "pending_confirmation", request_id} and nothing is
    written until the user confirms.
    Returns {rel_path, name, stage}, plus "warning" when workspace_path does
    not match any pane's workspace — the plan is on disk but Navide's plan
    view will not find it; re-create it under the warned-about workspace.

    Figures: put charts in as data, never hand-written SVG. `template` is
    "investigation", "proposal" or "release" (or empty): it lays out the
    report's sections with a figure slot right after the header. `blocks` is
    a list of report blocks, each {"id", "type", "section", ...} with type one
    of kpi, flow, timeline, line, bars, cards, shots, evidence, callout; the
    Plans plugin renders them to static HTML/SVG. Invalid blocks write nothing
    and return {ok: false, errors: [{path, message, fix}], warnings} — fix the
    named field and retry (plan_check_blocks validates without writing).
    template/blocks need the Plans plugin 1.2.0+.

    workspace_path defaults to your own pane's workspace, which is where the
    user can open the plan — pass it only to create a plan in another project.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    arguments: dict[str, Any] = {"name": name, "overview": overview, "todos": todos, "stage": stage}
    if template:
        arguments["template"] = template
    if blocks is not None:
        arguments["blocks"] = blocks

    async def create() -> Any:
        routed = await _host_agent_plan_call(caller, workspace_path, "plans.create", arguments)
        if routed is not _NO_HOST_ROUTE:
            return routed
        if template or blocks is not None:
            # The local fallback cannot render figures; never drop them silently.
            raise FsError(BLOCKS_NEED_PLUGIN_MESSAGE, code="PLUGIN_TOOL_UNAVAILABLE")
        result = await asyncio.to_thread(
            _create_plan_sync, workspace_path, name, overview, todos, stage
        )
        warning = await asyncio.to_thread(workspace_mismatch_warning, workspace_path)
        if warning:
            result["warning"] = warning
        return result

    if (stage or "draft").strip() not in ("approved", "in-progress"):
        return await create()  # "done" records finished work: nothing to approve
    # Starting a plan already approved is approving it: the user's call.
    return await _through_gate(caller, workspace_path, str(name), str(name), user_instruction, create)


async def plan_update_stage(
    rel_path: str, stage: str, ctx: Context, workspace_path: str = "", user_instruction: str = ""
) -> dict[str, Any]:
    """Set a plan's lifecycle stage (island + visible stage pill).

    stage must be one of: draft, in-review, approved, in-progress, done,
    abandoned. Setting "approved" also stamps approvedAt with the current UTC
    time (ISO-8601, Z suffix). Fails with a conflict error if the file changed
    on disk during the update. Returns {stage, approvedAt}.

    APPROVING IS THE USER'S CALL. Moving a plan from before approval to
    "approved", "in-progress" or "done" needs user_instruction: the
    `receipt:` value of the message in which the user said to start or
    approved the plan (or "local" for what the user typed into your pane).
    With it the plan is approved at once. Without one the answer is {ok: true,
    status: "pending_confirmation", request_id}: the user approves or turns it
    down in Navide (or in the chat), and change_request_status tells you which;
    until then the stage does not change. Other stages need nothing.

    workspace_path defaults to your own pane's workspace; pass it only to
    update another project's plan.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)

    async def update() -> Any:
        routed = await _host_agent_plan_call(
            caller,
            workspace_path,
            "plans.update_stage",
            {"rel_path": rel_path, "stage": stage},
        )
        if routed is not _NO_HOST_ROUTE:
            return routed
        return await asyncio.to_thread(_update_stage_sync, workspace_path, rel_path, stage)

    # Every MCP caller is an agent here, a host-token one included (a CLI
    # config without a pane id carries the host token).
    if stage not in PAST_APPROVAL:
        # One entry into review is told once: setting in-review again while it is there is not
        # a new one (deduplication by state, not a rate limit).
        entering = stage == "in-review" and await asyncio.to_thread(_stage_of, workspace_path, rel_path) != "in-review"
        result = await update()
        if entering:
            _tell_in_review(caller, workspace_path, rel_path, result)
        return result
    # Read where the change will be made (the Host's Plans backend, else the
    # local one): its failure is the call's failure, with the Host's code.
    plan = await _read_plan_via_host(caller, workspace_path, rel_path)
    if plan is _NO_HOST_ROUTE:
        plan = await asyncio.to_thread(_read_plan_sync, workspace_path, rel_path)
    meta = plan.get("meta") or {}
    current = meta.get("stage")
    if current in ("approved", "in-progress") or (current == "done" and stage == "done"):
        # Already approved: moving on needs nothing. A plan at "done" may be a
        # report that was never approved, so reopening it is approving it.
        return await update()
    before = {"stage": meta.get("stage"), "approvedAt": meta.get("approvedAt")}
    label = str(meta.get("name") or plan.get("rel_path") or rel_path)
    return await _through_gate(caller, workspace_path, str(plan.get("rel_path") or rel_path), label,
                               user_instruction, update, before)


#: Stages a plan reaches only once the user approved it.
PAST_APPROVAL = ("approved", "in-progress", "done")

_REVIEW_NOTICES: set[asyncio.Task[None]] = set()


def _stage_of(workspace_path: str, rel_path: str) -> str:
    """The plan's stage now; "" if it cannot be read (then any move to review is told)."""
    try:
        return str((_read_plan_sync(workspace_path, rel_path).get("meta") or {}).get("stage") or "")
    except Exception:  # noqa: BLE001
        return ""


def _tell_in_review(caller: Caller, workspace_path: str, rel_path: str, result: Any) -> None:
    """An agent put a plan up for review: the user hears of it in their direct chats
    (channels: notify_plan_in_review), off the tool call's path."""
    if not isinstance(result, dict) or result.get("ok") is False or result.get("error"):
        return
    pane_id = caller.pane_id if caller.kind == "pane" else ""
    task = asyncio.create_task(_notify_in_review(pane_id, workspace_path, rel_path))
    _REVIEW_NOTICES.add(task)
    task.add_done_callback(_REVIEW_NOTICES.discard)


async def _notify_in_review(pane_id: str, workspace_path: str, rel_path: str) -> None:
    try:
        from agent_team_backend.channels import get_manager

        manager = get_manager()
        if manager is None:
            return
        plan = await asyncio.to_thread(_read_plan_sync, workspace_path, rel_path)
        meta = plan.get("meta") or {}
        await manager.notify_plan_in_review(
            pane_id, title=str(meta.get("name") or plan.get("rel_path") or rel_path),
            summary=str(meta.get("overview") or ""), html=str(plan.get("html") or "").encode("utf-8"),
            stem=Path(str(plan.get("rel_path") or rel_path)).stem)
    except Exception as exc:  # noqa: BLE001 — the stage changed; only the notice is lost
        log.warning("plans: the review notice for %s was not sent: %s", rel_path, exc)


async def _through_gate(
    caller: Caller, workspace_path: str, item_id: str, label: str, user_instruction: str, update: Any,
    before: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from agent_team_backend import change_gate

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        try:
            after = await update()
        except Exception as err:  # noqa: BLE001 — reported per item
            return [{"id": items[0]["id"], "ok": False, "error": str(err)}]
        # The caller has the whole answer; the record, what was changed.
        kept = {k: after.get(k) for k in ("stage", "approvedAt")} if isinstance(after, dict) else None
        return [{"id": items[0]["id"], "ok": True, "result": after, "before": before, "after": kept}]

    actor = caller_actor(caller)
    out = await change_gate.run(
        actor, "plan.approve", "", [{"id": item_id, "label": label, "workspace": workspace_path}],
        str(actor.get("workspace") or ""), user_instruction, apply,
    )
    if out.get("status") == "executed":
        result = out["results"][0]
        if not result.get("ok"):
            raise FsError(str(result.get("error") or "the plan could not be approved"))
        return result["result"]
    return out


async def plan_update_todo(
    rel_path: str,
    todo_id: str,
    status: str,
    ctx: Context,
    workspace_path: str = "",
    owner: str = "",
) -> dict[str, Any]:
    """Set one todo's status (island + the todo's visible row markup).

    status must be one of: pending, in-progress, done, skipped. An unknown
    todo_id fails with an error listing the plan's valid todo ids. Returns the
    updated todo object.

    `owner` reassigns who the todo is waiting on: "user" for something only
    they can do (a manual verification, a decision, a credential only they
    hold), "agent" to put it back to the default. Omit it to leave the owner
    alone. This is what keeps a finished write-up from looking like an
    untouched plan — plan_list counts unfinished user-owned todos as
    `todos.awaiting_user`, so "which documents are waiting on me" becomes a
    question that can be answered without opening every one of them.

    workspace_path defaults to your own pane's workspace; pass it only to
    update another project's plan.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    routed = await _host_agent_plan_call(
        caller,
        workspace_path,
        "plans.update_todo",
        {"rel_path": rel_path, "todo_id": todo_id, "status": status, "owner": owner},
    )
    if routed is not _NO_HOST_ROUTE:
        return routed
    return await asyncio.to_thread(
        _update_todo_sync, workspace_path, rel_path, todo_id, status, owner
    )


async def plan_add_note(
    rel_path: str, text: str, ctx: Context, author: str = "ai", workspace_path: str = ""
) -> dict[str, Any]:
    """Append a review note to a plan's plan-meta island.

    author is "ai" (default) or "user". The note gets the next sequential id
    (n1, n2, ...), resolved=false and an empty reply. Per the plan spec's
    update discipline, app-side note writes touch only the plan-meta island —
    visible note markup may lag and is re-synced by the authoring agent on its
    next edit. Returns the created note.

    workspace_path defaults to your own pane's workspace; pass it only to
    annotate another project's plan.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    routed = await _host_agent_plan_call(
        caller,
        workspace_path,
        "plans.add_note",
        {"rel_path": rel_path, "text": text, "author": author},
    )
    if routed is not _NO_HOST_ROUTE:
        return routed
    return await asyncio.to_thread(_add_note_sync, workspace_path, rel_path, text, author)


async def plan_add_todo(
    rel_path: str,
    content: str,
    ctx: Context,
    id: str = "",  # noqa: A002 — the parameter name agents see
    owner: str = "",
    status: str = "pending",
    after: str = "",
    workspace_path: str = "",
) -> dict[str, Any]:
    """Add a todo to an existing plan (island + a new visible todo row).

    Use it when a plan needs a step it does not have yet — a follow-up found
    during the work, a proposal the user accepted — so the step is tracked
    like the others instead of living only in a review note.

    `id` is optional kebab-case; omit it to get the next free tN. A duplicate
    or malformed id is refused, and existing ids are never renumbered.
    `owner` is "user" for something only the user can do, "agent" (or
    omitted) for the default. `status` is one of: pending (default),
    in-progress, done, skipped. `after` is the id of the todo to insert after;
    omit it to append at the end. An unknown `after` fails with an error
    listing the plan's valid todo ids. Fails with a conflict error if the file
    changed on disk during the update.

    Returns the created todo object, plus "warning" when the document has no
    todo list to put the visible row in: the todo is then in plan-meta only.

    workspace_path defaults to your own pane's workspace; pass it only to
    update another project's plan.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    try:
        routed = await _host_agent_plan_call(
            caller,
            workspace_path,
            "plans.add_todo",
            {
                "rel_path": rel_path,
                "content": content,
                "id": id,
                "owner": owner,
                "status": status,
                "after": after,
            },
        )
    except FsError as error:
        # The Host relays only an error code. Name the reason (and the valid
        # ids) from the plan itself, as the local path does.
        if error.code != "INVALID_ARGUMENT":
            raise
        document = await _read_plan_via_host(caller, workspace_path, rel_path)
        meta = document.get("meta") if isinstance(document, dict) else None
        refusal = isinstance(meta, dict) and _add_todo_refusal(
            meta, str(document.get("html", "")), content, id.strip(), owner, status, after.strip()
        )
        if refusal:
            raise FsError(refusal, code=error.code) from None
        raise
    if routed is not _NO_HOST_ROUTE:
        return routed
    return await asyncio.to_thread(
        _add_todo_sync, workspace_path, rel_path, content, id, owner, status, after
    )


async def _block_call(
    caller: Caller, workspace_path: str, name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    routed = await _host_agent_plan_call(caller, workspace_path, name, arguments)
    if routed is _NO_HOST_ROUTE:
        raise FsError(BLOCKS_NEED_PLUGIN_MESSAGE, code="PLUGIN_TOOL_UNAVAILABLE")
    return routed


async def plan_set_block(
    rel_path: str,
    block: dict[str, Any],
    ctx: Context,
    after: str = "",
    workspace_path: str = "",
) -> dict[str, Any]:
    """Add or replace one report block (a figure) in a plan, by its id.

    `block` is {"id": "<kebab-case>", "type": ..., "section": ..., ...} with
    type one of kpi, flow, timeline, line, bars, cards, shots, evidence,
    callout. A block whose id already exists is replaced in place; a new one
    goes after the block named by `after` (end of its section when omitted).
    The Plans plugin re-renders the figure; never edit the rendered HTML.
    Returns {ok: true, rel_path, block_id, warnings}, or {ok: false, errors:
    [{path, message, fix}], warnings} with nothing written when the block is
    invalid. Needs the Plans plugin 1.2.0+.

    workspace_path defaults to your own pane's workspace; pass it only to
    update another project's plan.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    return await _block_call(
        caller, workspace_path, "plans.set_block",
        {"rel_path": rel_path, "block": block, "after": after},
    )


async def plan_remove_block(
    rel_path: str, block_id: str, ctx: Context, workspace_path: str = ""
) -> dict[str, Any]:
    """Remove one report block from a plan by its id.

    Returns {ok: true, rel_path, removed} — removed is false when no block had
    that id (nothing is written then). Needs the Plans plugin 1.2.0+.

    workspace_path defaults to your own pane's workspace; pass it only to
    update another project's plan.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    return await _block_call(
        caller, workspace_path, "plans.remove_block",
        {"rel_path": rel_path, "block_id": block_id},
    )


async def plan_check_blocks(
    blocks: list[dict[str, Any]], ctx: Context, template: str = "", workspace_path: str = ""
) -> dict[str, Any]:
    """Validate report blocks without writing anything.

    `template` ("investigation", "proposal", "release" or empty) adds that
    template's expectations. Returns {ok, errors: [{path, message, fix}],
    warnings: [{code, ...}]}; warning codes include no-top-figure,
    long-paragraph and evidence-open. Needs the Plans plugin 1.2.0+.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    return await _block_call(
        caller, workspace_path, "plans.check_blocks",
        {"blocks": blocks, "template": template},
    )


# ── plan management through the change gate (0.2.58) ───────────────────────
# What the Plans view already lets the user do: delete, archive, rename, and
# edit or delete a todo or note. The Plans plugin carries each one out; the
# core only runs the change gate first. There is no local fallback: the plan
# format is the plugin's.

PLUGIN_UPDATE_NEEDED_MESSAGE = (
    "PLUGIN_UPDATE_REQUIRED: the Plans plugin installed in Navide does not offer this tool yet; "
    "nothing was changed. Ask the user to update the Plans plugin in Extensions, then retry."
)
_NOT_ALLOWLISTED = "Plans agent method is not allowlisted"
_PLAN_FILENAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*_[0-9a-f]{6}\.html$")


async def _plugin_plan_call(caller: Caller, workspace_path: str, name: str, arguments: dict[str, Any]) -> Any:
    try:
        routed = await _host_agent_plan_call(caller, workspace_path, name, arguments)
    except FsError as err:
        if getattr(err, "code", "") == "CAPABILITY_DENIED" and _NOT_ALLOWLISTED in str(err):
            raise FsError(PLUGIN_UPDATE_NEEDED_MESSAGE, code="PLUGIN_UPDATE_REQUIRED") from err
        raise
    if routed is _NO_HOST_ROUTE:
        raise FsError(PLUGIN_UPDATE_NEEDED_MESSAGE, code="PLUGIN_UPDATE_REQUIRED")
    return routed


_PLAN_SUFFIX_RE = re.compile(r"_[0-9a-f]{6}\.html$")


#: How many plans a card looks through for a same-named one.
_PLAN_CARD_SCAN_MAX = 500


def _plan_card_title(entry: dict[str, Any]) -> str:
    """The title the Plans list shows for one listed plan."""
    fallback = _PLAN_SUFFIX_RE.sub("", str(entry.get("rel_path") or "").rsplit("/", 1)[-1])
    name = str(entry.get("name") or "").strip() if "kind" not in entry else ""
    return name or fallback


def _plan_card_sync(workspace_path: str, rel_path: str, part: tuple[str, str] | None) -> dict[str, Any]:
    """What the confirmation card names a plan by: its title (its file name
    without the id suffix when it has none or cannot be read) and, when
    another plan in the workspace has the same title, its file name (or,
    when that is the same too, when it was last changed); and the text of
    the note or todo ``part`` names, with its place in the plan when another
    one there reads the same. Nothing here is an id."""
    file_name = rel_path.rsplit("/", 1)[-1]
    card: dict[str, Any] = {"label": _PLAN_SUFFIX_RE.sub("", file_name), "text": ""}
    try:
        meta = _read_plan_sync(workspace_path, rel_path)["meta"]
    except Exception:  # noqa: BLE001 - the names are only for the card
        return card
    meta = meta if isinstance(meta, dict) else {}
    card["label"] = str(meta.get("name") or "").strip() or card["label"]
    try:
        root = _plans_root(workspace_path)
        if sum(1 for _ in root.glob("*.html")) <= _PLAN_CARD_SCAN_MAX:
            others = [e for e in _list_plans_sync(workspace_path)
                      if str(e.get("rel_path") or "").rsplit("/", 1)[-1] != file_name
                      and _plan_card_title(e) == card["label"]]
            if others:
                shown = _PLAN_SUFFIX_RE.sub(".html", file_name)
                if any(_PLAN_SUFFIX_RE.sub(".html", str(e.get("rel_path") or "").rsplit("/", 1)[-1]) == shown
                       for e in others):
                    mtime = (root / file_name).stat().st_mtime
                    shown = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
                card["hint"] = shown
    except Exception:  # noqa: BLE001 - without the hint the card still names the plan
        pass
    if part is not None:
        field, key = ("reviewNotes", "text") if part[0] == "note" else ("todos", "content")
        rows = [row for row in (meta.get(field) if isinstance(meta.get(field), list) else [])
                if isinstance(row, dict)]
        for n, row in enumerate(rows, 1):
            if str(row.get("id") or "") == part[1]:
                card["text"] = str(row.get(key) or "")
                if sum(1 for other in rows if str(other.get(key) or "") == card["text"]) > 1:
                    card["text_hint"] = {"pos": n, "of": part[0]}
                break
    return card


async def _plan_card(workspace_path: str, rel_path: str, part: tuple[str, str] | None = None) -> dict[str, Any]:
    return await asyncio.to_thread(_plan_card_sync, workspace_path, rel_path, part)


def _plan_item(target_id: str, workspace_path: str, card: dict[str, Any], detail: dict[str, Any] | None) -> dict[str, Any]:
    return {"id": target_id, "label": card["label"], "workspace": workspace_path,
            **({"hint": card["hint"]} if card.get("hint") else {}),
            **({"detail": detail} if detail else {})}


async def _gated_plan_change(
    ctx: Context, workspace_path: str, user_instruction: str, kind: str, summary: str,
    target_id: str, method: str, arguments: dict[str, Any], detail: dict[str, Any] | None = None,
    current: tuple[str, str] | None = None, replaces: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """Run one plan change through the change gate, then the Plans plugin.
    The confirmation card names the plan by its title; ``detail`` is the new
    value, and ``current`` ("note" or "todo", id) adds the text being deleted.
    ``replaces`` names the text the change writes over, which the record keeps."""
    from agent_team_backend import app, change_gate, guard_off

    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    # A change the Plans plugin cannot carry out is not put to the user: the
    # caller hears why at once (the call would fail the same way after a press).
    if app.plans_plugin_disabled():
        raise FsError(PLANS_DISABLED_MESSAGE, code="PLUGIN_TOOL_UNAVAILABLE")
    if app.plans_agent_method_offered(method) is False:
        raise FsError(PLUGIN_UPDATE_NEEDED_MESSAGE, code="PLUGIN_UPDATE_REQUIRED")
    actor = caller_actor(caller)
    rel = str(arguments.get("rel_path") or arguments.get("from") or "")
    card = await _plan_card(workspace_path, rel, current)
    if current is not None and card["text"]:
        detail = {**(detail or {}), "current_text": card["text"],
                  **({"current_hint": card["text_hint"]} if card.get("text_hint") else {})}

    async def held() -> str | None:
        text = (await _plan_card(workspace_path, rel, replaces)).get("text") if replaces is not None else None
        return text if text and guard_off.may_keep(text) else None

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not items:
            return []
        old = await held()
        try:
            if old is not None:
                await change_gate.record_first({items[0]["id"]: {"text": old, "workspace": workspace_path}})
            result = await _plugin_plan_call(caller, workspace_path, method, arguments)
        except (FsError, RuntimeError) as err:
            return [{"id": items[0]["id"], "ok": False, "error": str(err), "error_code": getattr(err, "code", "")}]
        return [{"id": items[0]["id"], "ok": True, "result": result, "after": arguments}]

    answer = await change_gate.run(
        actor, kind, summary,
        [{**_plan_item(target_id, workspace_path, card, detail),
          **({"kept": await held() is not None} if replaces is not None else {})}],
        workspace_path, user_instruction or "", apply,
    )
    if answer.get("status") != "executed":
        return answer
    [outcome] = answer.get("results") or [{}]
    if not outcome.get("ok"):
        raise FsError(str(outcome.get("error") or "the plan was not changed"), code=str(outcome.get("error_code") or ""))
    result = outcome.get("result")
    return {**(result if isinstance(result, dict) else {"result": result}), "status": "executed"}


_INSTRUCTION_DOC = """

    user_instruction: the receipt id of the user's instruction that asked for
    this ("local" for what the user last typed into this pane). With a valid
    one it runs at once; without one the user is asked to confirm in Navide
    and the answer is {ok: true, status: "pending_confirmation", request_id}:
    follow it with change_request_status.

    workspace_path defaults to your own pane's workspace."""


async def plan_delete(rel_path: str, ctx: Context, workspace_path: str = "", user_instruction: str = "") -> dict[str, Any]:
    """Delete a plan document (it goes to the system Trash)."""
    return await _gated_plan_change(
        ctx, workspace_path, user_instruction, "plan.delete", f"Delete plan {rel_path}",
        rel_path, "plans.delete", {"rel_path": rel_path},
    )


async def plan_set_archived(
    rel_path: str, archived: bool, ctx: Context, workspace_path: str = "", user_instruction: str = "",
) -> dict[str, Any]:
    """Archive a plan (archived=true) or bring it back from the archive (false)."""
    archived_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z") if archived else None
    verb = "Archive" if archived else "Unarchive"
    return await _gated_plan_change(
        ctx, workspace_path, user_instruction, "plan.archive", f"{verb} plan {rel_path}",
        rel_path, "plans.update_archive", {"rel_path": rel_path, "archived_at": archived_at},
        {"archived": archived},
    )


async def plan_rename(
    rel_path: str, new_name: str, ctx: Context, workspace_path: str = "", user_instruction: str = "",
) -> dict[str, Any]:
    """Rename a plan's file.

    new_name is the new file name only, in the same form as the others:
    lowercase-words-with-dashes, "_", six hex characters, ".html" (for
    example release-notes_3fa2c1.html)."""
    if not _PLAN_FILENAME_RE.fullmatch(new_name or ""):
        raise FsError("new_name must look like name-with-dashes_1a2b3c.html", code="INVALID_ARGUMENT")
    parent = rel_path.rsplit("/", 1)[0] if "/" in rel_path else ""
    target = f"{parent}/{new_name}" if parent else new_name
    return await _gated_plan_change(
        ctx, workspace_path, user_instruction, "plan.rename", f"Rename plan {rel_path} to {new_name}",
        rel_path, "plans.rename", {"from": rel_path, "to": target},
        {"new_name": _PLAN_SUFFIX_RE.sub("", new_name)},
    )


async def plan_edit_note(
    rel_path: str, note_id: str, text: str, ctx: Context, workspace_path: str = "", user_instruction: str = "",
) -> dict[str, Any]:
    """Change the text of a review note the user wrote.

    Notes an agent wrote cannot be edited, as in the Plans view."""
    return await _gated_plan_change(
        ctx, workspace_path, user_instruction, "plan_note.edit", f"Edit note {note_id} of {rel_path}",
        f"{rel_path}#{note_id}", "plans.review_note_edit",
        {"rel_path": rel_path, "note_id": note_id, "text": text}, {"new_text": text},
        replaces=("note", note_id),
    )


async def plan_delete_note(
    rel_path: str, note_id: str, ctx: Context, workspace_path: str = "", user_instruction: str = "",
) -> dict[str, Any]:
    """Delete one review note from a plan.

    A note of any author can be deleted, as in the Plans view (only the
    user's own notes can be edited). It goes through the change gate and
    counts toward the instruction's deletion limit."""
    return await _gated_plan_change(
        ctx, workspace_path, user_instruction, "plan_note.delete", f"Delete note {note_id} of {rel_path}",
        f"{rel_path}#{note_id}", "plans.review_note_delete",
        {"rel_path": rel_path, "note_id": note_id}, current=("note", note_id),
    )


async def plan_edit_todo(
    rel_path: str, todo_id: str, content: str, ctx: Context, workspace_path: str = "", user_instruction: str = "",
) -> dict[str, Any]:
    """Change the text of one todo (its status is plan_update_todo's)."""
    return await _gated_plan_change(
        ctx, workspace_path, user_instruction, "plan_todo.edit", f"Edit todo {todo_id} of {rel_path}",
        f"{rel_path}#{todo_id}", "plans.todo_edit",
        {"rel_path": rel_path, "todo_id": todo_id, "content": content}, {"new_text": content},
        replaces=("todo", todo_id),
    )


async def plan_delete_todo(
    rel_path: str, todo_id: str, ctx: Context, workspace_path: str = "", user_instruction: str = "",
) -> dict[str, Any]:
    """Delete one todo from a plan (its row and its entry)."""
    return await _gated_plan_change(
        ctx, workspace_path, user_instruction, "plan_todo.delete", f"Delete todo {todo_id} of {rel_path}",
        f"{rel_path}#{todo_id}", "plans.todo_delete",
        {"rel_path": rel_path, "todo_id": todo_id}, current=("todo", todo_id),
    )


async def _host_plan_pin(caller: Caller, workspace_path: str, rel_path: str, pinned: bool) -> dict[str, Any]:
    """Ask the Host to pin or unpin one plan, as the Plans list's star does.

    Pins live in the Plans plugin's workspace storage, which only the Host
    writes; it also tells the open Plans views so the star follows."""
    from agent_team_backend import app
    from agent_team_backend.ipc import make_event
    from agent_team_backend.mcp_server import server as core
    from agent_team_backend.pending_registry import TIMEOUT
    from agent_team_backend.plugins import agent_tools_contract as contract

    request_id = f"pa:{secrets.token_hex(16)}"
    future = core._agent_action_pending.register(request_id)
    try:
        sent = await app.unicast_host(make_event(contract.PLUGIN_AGENT_ACTION_REQUEST_EVENT, {
            "request_id": request_id, "action": "planPin", "plugin_id": "navide.plans",
            "requester": core._approval_requester(caller),
            "workspace_path": workspace_path, "rel_path": rel_path, "pinned": pinned,
        }))
        if not sent:
            return {"ok": False, "error": "Navide Host is not connected", "error_code": "HOST_UNAVAILABLE"}
        result = await core._agent_action_pending.wait(request_id, future, timeout=core._AGENT_ACTION_TIMEOUT_S)
    finally:
        core._agent_action_pending.discard(request_id)
    if result is TIMEOUT:
        return {"ok": False, "error": "Navide Host did not answer", "error_code": "HOST_UNAVAILABLE"}
    if result.get("ok") is True and result.get("planPin") is True:
        before = result.get("before") if isinstance(result.get("before"), list) else []
        after = result.get("after") if isinstance(result.get("after"), list) else []
        return {"ok": True, "rel_path": rel_path, "pinned": pinned, "pinned_plans": after,
                "before": {"pinned": rel_path in before}, "after": {"pinned": pinned}}
    code = result.get("error_code")
    code = code if code in contract.PLUGIN_AGENT_ACTION_ERROR_CODES else "ACTION_FAILED"
    return {"ok": False, "error": str(result.get("error") or "the plan was not pinned"), "error_code": code}


async def plan_set_pinned(
    rel_path: str, pinned: bool, ctx: Context, workspace_path: str = "", user_instruction: str = "",
) -> dict[str, Any]:
    """Pin a plan to the top of the Plans list (pinned=true) or unpin it.

    Returns {ok, status: "executed", rel_path, pinned, pinned_plans} with
    every pinned plan of the workspace in order, or {ok: false, error}."""
    from agent_team_backend import change_gate

    if not isinstance(rel_path, str) or not rel_path.strip():
        raise FsError("rel_path is required", code="INVALID_ARGUMENT")
    if not isinstance(pinned, bool):
        raise FsError("pinned must be true or false", code="INVALID_ARGUMENT")
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    actor = caller_actor(caller)

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not items:
            return []
        out = await _host_plan_pin(caller, workspace_path, rel_path, pinned)
        return [{"id": items[0]["id"], **out}]

    verb = "Pin" if pinned else "Unpin"
    card = await _plan_card(workspace_path, rel_path)
    answer = await change_gate.run(
        actor, "plan.pin", f"{verb} plan {rel_path}",
        [_plan_item(rel_path, workspace_path, card, {"pinned": pinned})],
        workspace_path, user_instruction or "", apply,
    )
    if answer.get("status") != "executed":
        return answer
    result = dict((answer.get("results") or [{}])[0])
    result.pop("id", None)
    return {**result, "status": "executed"}


_GATED_PLAN_TOOLS = (
    plan_delete, plan_set_archived, plan_rename, plan_edit_note, plan_delete_note, plan_edit_todo, plan_delete_todo,
)
# plan_set_pinned is not the Plans plugin's agent tool: the Host keeps pins in
# the plugin's storage, so there is no plugin method to declare it on. It is
# a core tool, registered by mcp_server/ui_parity_tools.py.
for _tool in (*_GATED_PLAN_TOOLS, plan_set_pinned):
    _tool.__doc__ = (_tool.__doc__ or "") + _INSTRUCTION_DOC + "\n    "


# ── installation onto the core MCP server ───────────────────────────────────

#: Registered in this order; the order is what an agent sees in tools/list.
PLAN_TOOLS = (
    plan_list,
    plan_read,
    plan_create,
    plan_update_stage,
    plan_update_todo,
    plan_add_note,
    plan_add_todo,
    plan_set_block,
    plan_remove_block,
    plan_check_blocks,
    *_GATED_PLAN_TOOLS,
)


def install(server: Any) -> None:
    """Add the plan tools to the core MCP server.

    Called by the plugin host after every plugin is activated and before the
    server's session manager is built (see PluginContext.register_mcp_tools) —
    a tool added after that point is missing from the list clients see, with no
    error anywhere.
    """
    from agent_team_backend.mcp_server.server import hide_tools_while_plugin_disabled

    for tool in PLAN_TOOLS:
        server.tool()(tool)
    hide_tools_while_plugin_disabled("navide.plans", [tool.__name__ for tool in PLAN_TOOLS])
