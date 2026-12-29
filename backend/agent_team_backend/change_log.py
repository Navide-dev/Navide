"""The changes agents made, as the user reads them, and taking one back.

Two records are read as one list: ``change_audit`` (change_gate) and
``settings_audit`` (settings_changes, which a setting's own row comes from).
A change is taken back only while what it left is still in force: one that was
changed again since is refused with ``changed``, never written over.

Main windows only (change_log.* messages): it is the user's own click, so
nothing here is asked again.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from . import change_gate, change_gate_text, guard_off, settings_changes
from .ipc import make_error, make_response

log = logging.getLogger(__name__)

PAGE = 50
GATE, SETTING = "gate", "setting"


class Refused(Exception):
    """Not taken back. ``code``: ``changed`` (changed again since), ``gone``
    (nothing left to put it back on), ``failed`` (with the reason)."""

    def __init__(self, code: str, error: str = "") -> None:
        super().__init__(error or code)
        self.code = code


def _still(current: Any, left: Any) -> None:
    if current != left:
        raise Refused("changed")


def _value(row: dict[str, Any], side: str, key: str) -> Any:
    held = row.get(side)
    return held.get(key) if isinstance(held, dict) else None


# ── one kind each ───────────────────────────────────────────────────────────

_JOB_FIELDS = ("name", "enabled", "schedule", "action", "policy")


async def _job_result(change: Awaitable[dict[str, Any]]) -> None:
    from . import scheduler

    try:
        out = await change
    except scheduler.JobInvalid as err:
        raise Refused("failed", str(err)) from err
    if not out.get("ok"):
        raise Refused("failed", str(out.get("error") or ""))
    await scheduler.broadcast_changed()


async def _job(row: dict[str, Any]) -> dict[str, Any]:
    from . import scheduler

    job = await scheduler.get_service().store.get_job(row["target_id"])
    if job is None:
        raise Refused("gone")
    return scheduler.view(job)


def _job_fields(job: dict[str, Any]) -> dict[str, Any]:
    """A job's definition; ``until`` only spells out ``until_ms`` (scheduler.view)."""
    out = {k: job.get(k) for k in _JOB_FIELDS}
    if isinstance(out["schedule"], dict):
        out["schedule"] = {k: v for k, v in out["schedule"].items() if k != "until"}
    else:
        out["schedule"] = {}
    return out


async def _job_update(row: dict[str, Any]) -> None:
    from . import scheduler

    now, before, after = await _job(row), row["before"], row["after"]
    if not isinstance(before, dict) or not isinstance(after, dict):
        raise Refused("failed")
    _still(_job_fields(now), _job_fields(after))
    old = _job_fields(before)
    if old["schedule"].get("kind") != "once":
        # Said, or an end added since would stay (scheduler._with_until).
        old["schedule"] = {**old["schedule"], "until_ms": old["schedule"].get("until_ms")}
    await _job_result(scheduler.get_service().upsert(
        {"id": row["target_id"], **old},
        author=before.get("updated_by") or now.get("updated_by")))


async def _job_enabled(row: dict[str, Any]) -> None:
    from . import scheduler

    made = row["kind"] == "scheduler.enable"
    if _value(row, "before", "enabled") is made:
        raise Refused("changed")  # it was that way already: nothing to take back
    _still((await _job(row)).get("enabled"), made)
    await _job_result(scheduler.get_service().set_enabled(row["target_id"], not made, keep_author=True))


async def _job_remove(row: dict[str, Any]) -> None:
    from . import scheduler

    service = scheduler.get_service()
    if await service.store.get_job(row["target_id"]) is not None:
        raise Refused("changed")
    if all(gone["job"].get("id") != row["target_id"] for gone in await service.trashed()):
        raise Refused("gone")
    await _job_result(service.restore(row["target_id"]))


async def _system_job(change: Awaitable[None]) -> None:
    from . import app
    from .ipc import make_event
    from .osplat.spec import SchedulerError

    try:
        await change
    except SchedulerError as err:
        raise Refused("failed", str(err)) from err
    await app.broadcast(make_event("executions.changed", {}))


async def _system_enabled(row: dict[str, Any]) -> None:
    from . import executions_service

    made = row["kind"] == "execution.enable"
    if _value(row, "before", "enabled") is made:
        raise Refused("changed")
    kind, _, target = row["target_id"].partition(":")
    listing = await executions_service.list_executions()
    if kind == "crontab":
        line = next((entry["raw"] for entry in listing["crontab"].get("entries") or []
                     if entry.get("enabled") is made
                     and executions_service.crontab_id(entry["raw"]) == row["target_id"]), None)
        if line is None:
            raise Refused("changed")
        await _system_job(executions_service.set_crontab_enabled(line, not made))
        return
    agent = next((a for a in listing["launch_agents"].get("agents") or [] if a.get("label") == target), None)
    if agent is None:
        raise Refused("gone")
    _still(agent.get("loaded"), made)
    await _system_job(executions_service.set_launch_agent_enabled(target, not made))


async def _system_remove(row: dict[str, Any]) -> None:
    from . import executions_service

    before = row["before"]
    kind, _, target = row["target_id"].partition(":")
    listing = await executions_service.list_executions()
    if kind == "crontab":
        if any(executions_service.crontab_id(entry["raw"]) == row["target_id"] for entry in listing["crontab"].get("entries") or []):
            raise Refused("changed")
        await _system_job(executions_service.restore_crontab_entry(before["content"]))
        return
    if any(a.get("label") == target and a.get("managed") for a in listing["launch_agents"].get("agents") or []):
        raise Refused("changed")
    await _system_job(executions_service.restore_launch_agent(
        before["content"], str(before.get("location") or ""), before.get("loaded") is True))


async def _workspace_name(row: dict[str, Any]) -> None:
    from . import app
    from .ws_handlers import set_workspace_display_name

    doc = app.project_store.peek(row["target_id"])
    if doc is None:
        raise Refused("gone")
    _still(doc.display_name or "", _value(row, "after", "name") or "")
    if await set_workspace_display_name(row["target_id"], _value(row, "before", "name") or "") is None:
        raise Refused("failed")


async def _account_name(row: dict[str, Any]) -> None:
    from . import app
    from .profiles_store import DEFAULT_SLOT_ID
    from .ws_handlers import _broadcast_profiles_changed

    agent, _, profile = row["target_id"].partition("/")
    store, was = app.cli_profiles_store, _value(row, "before", "name") or ""
    doc = store.list()
    if profile == DEFAULT_SLOT_ID:
        now = str((doc.get("defaultNames") or {}).get(agent) or "")
    else:
        names = [str(p.get("name") or "") for p in doc.get("profiles") or []
                 if p.get("id") == profile and p.get("agentKey") == agent]
        if not names:
            raise Refused("gone")
        now = names[0]
    _still(now, _value(row, "after", "name") or "")
    try:
        if profile == DEFAULT_SLOT_ID:
            store.set_default_name(agent, was)
        else:
            store.rename(profile, was)
    except (KeyError, ValueError) as err:
        raise Refused("failed", str(err)) from err
    await _broadcast_profiles_changed("rename")


async def _failover(row: dict[str, Any]) -> None:
    from . import app, quota_failover

    _still(app.quota_failover.store.policy().get("mode"), _value(row, "after", "mode"))
    try:
        await app.quota_failover.set_policy(_value(row, "before", "mode"))
    except quota_failover.FailoverRefused as err:
        raise Refused("failed", err.message) from err


async def _written(out: dict[str, Any]) -> None:
    """How a file change went. Each is written whole or not at all."""
    if not out.get("ok"):
        code = str(out.get("error_code") or "")
        raise Refused("changed" if code.endswith("CONFLICT") else "gone" if code.endswith("NOT_FOUND") else "failed",
                      str(out.get("error") or ""))


async def _instructions(row: dict[str, Any]) -> None:
    from . import native_memory
    from .mcp_server import gated_admin_tools
    from .mcp_server import server as core

    root = core._memory_workspace_root(str(row["before"].get("workspace") or ""))
    left = _value(row, "after", "modified")
    if left is None:
        raise Refused("failed")
    await _written(await gated_admin_tools._memory_write(
        native_memory.save, row["target_id"], row["before"]["text"], None, root, float(left)))


async def _skill(row: dict[str, Any]) -> None:
    from . import app
    from .mcp_server import gated_admin_tools

    name = row["target_id"]
    await _written(await gated_admin_tools._skill_op(
        app.skills_store.save_skill, name, row["before"]["fields"], row["before"]["body"],
        str(_value(row, "after", "revision") or ""), replace=True, name=name, event="save"))


async def _plan_text(row: dict[str, Any]) -> None:
    from .fs_service import FsError
    from .mcp_server.server import _Caller
    from .plugins.builtin.navide_plans import plan_tools

    part, method, key = (("note", "plans.review_note_edit", "text") if row["kind"] == "plan_note.edit"
                         else ("todo", "plans.todo_edit", "content"))
    rel, _, part_id = row["target_id"].rpartition("#")
    workspace = str(row["before"].get("workspace") or "")
    now = (await plan_tools._plan_card(workspace, rel, (part, part_id)))["text"]
    if not now:
        raise Refused("gone")
    _still(now.strip(), str(_value(row, "after", key) or "").strip())
    try:
        await plan_tools._plugin_plan_call(_Caller(kind="host"), workspace, method, {
            "rel_path": rel, f"{part}_id": part_id, key: row["before"]["text"]})
    except FsError as err:
        raise Refused("failed", str(err)) from err


#: What can be taken back. A kind that is not here says so in the list.
UNDO: dict[str, Callable[[dict[str, Any]], Awaitable[None]]] = {
    "account.rename": _account_name,
    "execution.disable": _system_enabled,
    "execution.enable": _system_enabled,
    "execution.remove": _system_remove,
    "failover.policy": _failover,
    "memory.update": _instructions,
    "plan_note.edit": _plan_text,
    "plan_todo.edit": _plan_text,
    "scheduler.disable": _job_enabled,
    "scheduler.enable": _job_enabled,
    "scheduler.remove": _job_remove,
    "scheduler.update": _job_update,
    "skill.update": _skill,
    "workspace.rename": _workspace_name,
}


def _gone(row: dict[str, Any]) -> bool:
    """There is no getting back what this change took away."""
    if row["source"] == SETTING:  # fewer days kept: the messages before them are deleted
        return (row["key"] in guard_off.IRREVERSIBLE_SETTINGS and not row["reverted_by"] and row["new"] is not None
                and (row["old"] is None or row["new"] < row["old"]))
    return row["kind"] in change_gate_text.CANNOT_UNDO or (
        row["kind"] == "developer_key.register" and _value(row, "after", "key") == "replaced") or (
        row["kind"] in guard_off.KEPT and _value(row, "before", "not_kept") is True
        # An import marks one it then left alone too, and one the user agreed to.
        and _value(row, "after", "action") != "skip" and (row.get("instruction") or {}).get("why") == guard_off.WHY
        and not row["target_id"].startswith("memory/"))  # an imported memory's last version is still there


def _undo_state(row: dict[str, Any]) -> str:
    """``undone``, ``yes`` or ``no``; whether it changed since is only looked
    at when the user asks for it back."""
    if row["source"] == SETTING:
        return "undone" if row["reverted_by"] else "no" if _gone(row) else "yes"
    if row.get("undone_ts"):
        return "undone"
    if row["kind"] not in UNDO or not isinstance(row["before"], dict) or _broke_off(row):
        return "no"
    from . import scheduler
    if row["kind"] == "scheduler.remove" and row["ts"] < time.time() - scheduler.TRASH_KEEP_MS / 1000:
        return "no"  # out of the trash by now
    # A file that was not there before (modified 0) has nothing to go back to.
    needs = {"execution.remove": ("content",), "memory.update": ("modified",), "plan_note.edit": ("text",),
             "plan_todo.edit": ("text",), "skill.update": ("fields",)}.get(row["kind"], ())
    if row["kind"] == "memory.update" and not isinstance(row["before"].get("text"), str):
        return "no"
    # One of the texts it goes back by, or is compared with, was not kept: that would read as empty.
    sides = {"memory.update": ("before",), "skill.update": ("before",), "scheduler.disable": (), "scheduler.enable": (),
             "scheduler.remove": ()}.get(row["kind"], ("before", "after"))
    if any(_value(row, side, "not_kept") for side in sides):
        return "no"
    return "yes" if all(row["before"].get(key) for key in needs) else "no"


def can_undo(change_id: str) -> bool:
    """Whether the gate's record ``change_id`` holds what it takes to undo it."""
    row = change_gate.audit().get(change_id)
    return row is not None and _undo_state({**row, "source": GATE}) == "yes"


# ── the list ────────────────────────────────────────────────────────────────


def _broke_off(row: dict[str, Any]) -> bool:
    """Cut off while it was written: it may be in, and what it wrote over is
    in the record (change_gate.record_first)."""
    return row["status"] == "failed" and _value(row, "after", "error") == change_gate.BROKE_OFF


def _not_made(rows: list[dict[str, Any]]) -> set[str]:
    """The rows of changes handed to a main window that did not make them:
    each was recorded as done when it was handed over. ``rows``: newest first."""
    last: dict[str, str] = {}
    failed: set[tuple[str, str]] = set()
    for row in rows:
        key = _value(row, "after", "deferred")
        if key:
            last.setdefault(str(key).rpartition(":")[2], row["status"])
        elif row["status"] == "failed" and row["request_id"]:
            failed.add((row["request_id"], row["target_id"]))  # from before the key was kept
    return {row["id"] for row in rows if row["status"] in ("executed", "confirmed")
            and (last.get(str(_value(row, "after", "approval_id") or "")) in ("failed", "superseded")
                 or (row["request_id"], row["target_id"]) in failed)}


def _rows() -> list[dict[str, Any]]:
    """Both records as one, newest first. Blocking: run it on the db thread."""
    # setting.set has its own row, with both values, in settings_audit. The
    # user's own undo is no change of an agent's; an agent's undo is.
    recent = change_gate.audit().recent(change_gate.AUDIT_KEEP, brief=True)
    not_made = _not_made(recent)
    gate = [{**r, "source": GATE} for r in recent
            if (r["status"] in ("executed", "confirmed") and r["id"] not in not_made or _broke_off(r))
            and r["kind"] != "setting.set"]
    recent = settings_changes.audit().recent(limit=settings_changes.AUDIT_KEEP)
    undos = {r["id"]: r for r in recent if r["reverts"]}
    settings = [{**r, "source": SETTING, "kind": "setting.set", "undo_row": undos.get(r["reverted_by"])} for r in recent
                if not (r["reverts"] and r["actor"].get("kind") == "user")]
    return sorted(gate + settings, key=lambda r: r["ts"], reverse=True)


def _shown(row: dict[str, Any], lang: str) -> dict[str, Any]:
    """One row as the page shows it, in one language."""
    from .channels import redact

    actor = row["actor"]
    out = {"id": row["id"], "source": row["source"], "ts": row["ts"], "kind": row["kind"],
           "who": change_gate_text.who(actor, lang), "undo": _undo_state(row),
           "read_outside": ((row.get("instruction") or {}).get("read_outside") is True
                            or actor.get("read_outside") is True),
           **({"broke_off": True} if row["source"] == GATE and _broke_off(row) else {}),
           **({"cannot_undo": change_gate_text.s("cannot_undo", lang)} if _gone(row) else {})}
    if out["undo"] == "undone":
        back = row.get("undo_row") or {}
        by = back.get("actor") or {"kind": "user"}
        out["undone_ts"] = row.get("undone_ts") or back.get("ts")
        # "" is the user: their own click here, or the undo in a setting's notice.
        out["undone_by"] = "" if by.get("kind") == "user" else change_gate_text.who(by, lang)
    if row["source"] == SETTING:
        from . import settings_registry

        spec = settings_registry.lookup(row["key"])
        return {**out, "key": row["key"],
                **{side: change_gate.setting_shown(row[side]) for side in ("old", "new")},
                "setting": settings_changes.label(spec) if spec else None}
    texts = change_gate_text.change_words(row, lang)
    return {**out, **{k: redact.redact_always(v) for k, v in texts.items()}}


def _matches(row: dict[str, Any], query: str) -> bool:
    setting = row.get("setting") or {}
    words = (row.get("what"), row.get("name"), row.get("who"), row.get("was"), row.get("now"),
             row.get("key"), setting.get("title"))
    return query in "\n".join(str(w) for w in words if w).casefold()


def page(rows: list[dict[str, Any]], *, lang: str, query: str = "", undoable: bool = False,
         offset: int = 0) -> dict[str, Any]:
    if undoable:
        rows = [r for r in rows if _undo_state(r) == "yes"]
    query = query.strip().casefold()
    if query:
        shown = [out for r in rows if _matches(out := _shown(r, lang), query)]
        return {"ok": True, "changes": shown[offset:offset + PAGE], "total": len(shown)}
    # Only what is on the page is put into words.
    return {"ok": True, "changes": [_shown(r, lang) for r in rows[offset:offset + PAGE]], "total": len(rows)}


def _masked(value: Any, name: str = "") -> Any:
    """``value`` with what may be a secret hidden, by its name or its look."""
    from .channels import redact
    from .mcp_settings import is_secret_setting_name

    if isinstance(value, dict):
        return {key: _masked(held, str(key)) for key, held in value.items()}
    if isinstance(value, list):
        return [_masked(held, name) for held in value]
    if name and value not in (None, "", True, False) and is_secret_setting_name(name):
        return redact.REDACTED
    return redact.redact_always(value) if isinstance(value, str) else value


def detail(row: dict[str, Any]) -> dict[str, Any]:
    """What one change replaced and left, to be read by the user: the way back
    for one that is not taken back here."""
    name = row["target_id"].rpartition("/")[2] if row["kind"] == "plugin.setting" else ""
    # A switch or an order is recorded bare.
    held = {side: {"value": row[side]} if isinstance(row[side], bool) else
            {"order": row[side]} if isinstance(row[side], list) else row[side] for side in ("before", "after")}
    if row["kind"].rpartition(".")[2] in ("delete", "remove"):
        held["after"] = None  # it is gone: what the record names it by is not what it is now
    sides = {side: ({"value": _masked(it.get("value"), name)} if name else _masked(it)) if isinstance(it, dict) else None
             for side, it in held.items()}
    # Known to be new, or only not recorded: the page says which.
    new = _value(row, "before", "modified") == 0 or (
        row["before"] is None and row["kind"].rpartition(".")[2] in ("add", "create", "create_unguarded"))
    return {"ok": True, **sides, "new": new}


# ── taking one back ─────────────────────────────────────────────────────────

_undoing = asyncio.Lock()


async def _undo_setting(change_id: str) -> None:
    from . import settings_registry
    from .db_executor import run_in_db_thread

    row = await run_in_db_thread(lambda: settings_changes.audit().get(change_id))
    if row is None:
        raise Refused("gone")
    spec = settings_registry.lookup(row["key"])
    if spec is None or spec.store is None:
        raise Refused("gone")
    if spec.store.change is None and not row["reverted_by"]:
        # A list takes back only what the change added and dropped.
        _still(await settings_registry.read(spec), row["new"])
    out = await settings_changes.revert_by_user(change_id)
    if not out.get("ok"):
        raise Refused("changed" if out.get("error_code") == "already-reverted" else "failed", str(out.get("error") or ""))


async def undo(source: str, change_id: str) -> dict[str, Any]:
    """Take one change back: {ok: true} or {ok: false, code, error}."""
    from .db_executor import run_in_db_thread

    async with _undoing:
        try:
            if source == SETTING:
                await _undo_setting(change_id)
                return {"ok": True}
            row = await run_in_db_thread(lambda: change_gate.audit().get(change_id))
            if row is None:
                raise Refused("gone")
            state = _undo_state({**row, "source": GATE})
            if state != "yes" or row["status"] not in ("executed", "confirmed"):
                raise Refused("changed" if state == "undone" else "gone" if row["kind"] == "scheduler.remove" else "failed")
            await UNDO[row["kind"]](row)
            await run_in_db_thread(lambda: change_gate.audit().mark_undone(change_id))
            return {"ok": True}
        except Refused as err:
            return {"ok": False, "code": err.code, "error": str(err)}
        except Exception as err:  # noqa: BLE001 - told to the user, never a dead button
            log.warning("change_log: %s was not taken back: %r", change_id, err)
            return {"ok": False, "code": "failed", "error": ""}


# ── a main window's messages ────────────────────────────────────────────────


async def _main_only(session: Any, msg_id: str, msg_type: str) -> bool:
    from . import app

    if app.is_main_window(session):
        return True
    await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "only a Navide main window can do this"))
    return False


async def ws_list(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{lang, query?, undoable?, offset?} -> {ok, changes, total}"""
    from .db_executor import run_in_db_thread

    if not await _main_only(session, msg_id, msg_type):
        return
    offset = payload.get("offset")
    rows = await run_in_db_thread(_rows)
    # A search puts every row into words: off the loop.
    result = await asyncio.to_thread(
        page, rows, lang=str(payload.get("lang") or ""), query=str(payload.get("query") or "")[:200],
        undoable=payload.get("undoable") is True, offset=offset if type(offset) is int and offset > 0 else 0)
    await session.send_json(make_response(msg_id, msg_type, result))


async def ws_undo(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{source, id} -> {ok} or {ok: false, code, error}"""
    if not await _main_only(session, msg_id, msg_type):
        return
    result = await undo(str(payload.get("source") or ""), str(payload.get("id") or ""))
    await session.send_json(make_response(msg_id, msg_type, result))


async def ws_detail(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{id} of the gate's record -> {ok, before, after} or {ok: false, code}"""
    from .db_executor import run_in_db_thread

    if not await _main_only(session, msg_id, msg_type):
        return
    row = await run_in_db_thread(lambda: change_gate.audit().get(str(payload.get("id") or "")))
    await session.send_json(make_response(
        msg_id, msg_type, detail(row) if row is not None else {"ok": False, "code": "gone"}))


HANDLERS = {"change_log.detail": ws_detail, "change_log.list": ws_list, "change_log.undo": ws_undo}
