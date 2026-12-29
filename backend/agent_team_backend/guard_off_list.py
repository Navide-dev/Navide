"""What agents added while Guard was last off that still runs.

Read when it is asked for, from the record of changes, the schedules and what
is on now: nothing is kept for it but when Guard was off
(guard.store.last_off). Something added, turned on or changed counts, once,
under its newest change; one that is off or gone since is left out.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from . import guard_off

log = logging.getLogger(__name__)

#: The kinds of change that leave something running, and what it is.
_KINDS = {
    "channel.bind": "chat", "channel.bind_group": "chat", "channel.bind_new_chat": "chat",
    "execution.enable": "system_job",
    "mcp_server.add": "mcp", "mcp_server.command": "mcp", "mcp_server.enable": "mcp", "mcp_server.update": "mcp",
    "memory.restore": "memory", "memory.update": "memory",
    "plugin.enable": "plugin", "plugin.install": "plugin", "plugin.install_file": "plugin",
    "plugin.rollback": "plugin", "plugin.update": "plugin", "plugin_dev.reload": "plugin",
    "scheduler.enable": "schedule", "scheduler.update": "schedule",
    "share.create": "share", "share.extend": "share", "share.rekey": "share",
    "skill.create": "skill", "skill.install": "skill", "skill.restore": "skill", "skill.update": "skill",
    "webhook.create": "webhook", "webhook.create_unguarded": "webhook", "webhook.enable": "webhook",
    "webhook.unattended_on": "webhook",
}
#: An imported bundle's items are "<scope>/<id>".
_SCOPES = {"mcp": "mcp", "memory": "memory", "skills": "skill"}


def _what(row: dict[str, Any]) -> tuple[str, str] | None:
    """(type, id) of what a recorded change left running."""
    kind, target = row["kind"], row["target_id"]
    if kind in ("share.import", "share.import_command"):
        scope, _, item = target.partition("/")
        if scope not in _SCOPES:
            return None
        if scope == "memory":
            from . import sync_scopes

            item = sync_scopes.MemoryScope._resolve(item) or item
        return _SCOPES[scope], item
    # What was made had no id of its own when it was asked for.
    if kind in ("webhook.create", "webhook.create_unguarded"):
        target = str((row["after"] or {}).get("id") or "")
    elif kind in ("share.create", "share.rekey"):
        target = str((row["after"] or {}).get("linkId") or "")
    return (_KINDS[kind], target) if kind in _KINDS and target else None


# ── what is on now, by type: {id: on} ───────────────────────────────────────


async def _schedules() -> dict[str, bool]:
    from . import scheduler

    return {job["id"]: job["enabled"] for job in await scheduler.get_service().store.list_jobs()}


async def _system_jobs(ids: list[str]) -> dict[str, bool | None]:
    """A list that could not be read whole does not say one is gone."""
    from . import executions_service

    now = await executions_service.list_executions()
    crontab, agents = now["crontab"], now["launch_agents"]
    states: dict[str, list[bool | None]] = {}  # two entries may be the same line, or share a label
    for entry in crontab["entries"]:
        states.setdefault(executions_service.crontab_id(entry["raw"]), []).append(entry["enabled"])
    for agent in agents["agents"]:
        states.setdefault(f"launchagent:{agent['label']}", []).append(agent["loaded"])

    def on(job_id: str) -> bool | None:
        unsure = agents["error"] or agents["unreadable"] if job_id.startswith("launchagent:") else crontab["error"]
        found = states.get(job_id, [])
        return True if True in found else None if unsure or None in found else False

    return {i: on(i) for i in ids}


async def _servers() -> dict[str, bool]:
    from . import app

    return {s["name"]: s["enabled"] for s in await asyncio.to_thread(app.mcp_settings_store.list_servers)}


async def _webhooks() -> dict[str, bool]:
    from . import webhook_ws

    return {t["id"]: t["enabled"] for t in await asyncio.to_thread(webhook_ws._service().store.list)}


async def _skills() -> dict[str, bool]:
    from . import app

    return {s["name"]: s["enabled"] for s in (await asyncio.to_thread(app.skills_store.list_skills))["skills"]}


async def _chats() -> dict[str, bool]:
    from .mcp_server import channel_tools

    manager = channel_tools._manager()
    if manager is None:
        raise RuntimeError("chat channels are not running")
    store = manager.store
    held = await asyncio.to_thread(lambda: [*store.bindings(), *store.group_chat_bindings()])
    return {f"{b.platform}/{b.account}/{b.chat_id}": True for b in held}


async def _shares() -> dict[str, bool]:
    from . import server_link, share_links

    if server_link.link_state() != server_link.STATE_CONNECTED:
        raise RuntimeError("Navide Cloud is not connected")
    return {row["linkId"]: row["active"] for row in await share_links.list_links(share_links.ServerLinksClient())}


_NOW: dict[str, Callable[[], Awaitable[dict[str, bool]]]] = {
    "chat": _chats, "mcp": _servers, "schedule": _schedules, "share": _shares, "skill": _skills,
    "webhook": _webhooks,
}


async def _on(kind: str, ids: list[str]) -> dict[str, bool | None]:
    """Which of these are on; None where that cannot be told here (a plugin:
    the window knows), so that one is listed rather than left out."""
    if kind == "memory":
        return {i: await asyncio.to_thread(Path(i).is_file) for i in ids}
    if kind == "plugin":
        return dict.fromkeys(ids)
    try:
        if kind == "system_job":
            return await _system_jobs(ids)
        now = await _NOW[kind]()
    except Exception as error:  # noqa: BLE001 - one source is not the list
        log.warning("guard_off_list: what %s are on could not be read: %r", kind, error)
        return dict.fromkeys(ids)
    return {i: now.get(i, False) for i in ids}


async def _new_schedules(since: float, until: float) -> list[dict[str, Any]]:
    """A schedule an agent adds is not asked about, so only the job says it."""
    from . import scheduler

    return [{"type": "schedule", "id": job["id"], "name": job["name"], "ts": job["created_at"] / 1000,
             "actor": job["owner"]}
            for job in await scheduler.get_service().store.list_jobs()
            if since <= job["created_at"] / 1000 <= until and (job.get("owner") or {}).get("kind") in guard_off.ACTORS]


def _new_chats(since: float, until: float) -> list[dict[str, Any]]:
    """A pane binding itself to a chat already let in is not asked about: only
    the record of what agents did says it."""
    from . import agent_window_actions
    from .mcp_server import channel_tools

    manager, out = channel_tools._manager(), []
    for entry in reversed(agent_window_actions.recorded("channels_bind", since, until)):
        chat, who = entry["target"], entry["caller"]
        if not entry["ok"]:
            continue
        place = (chat["platform"], chat["account"], chat["chat_id"])
        named = channel_tools._chat_item(manager, *place)["chat"] if manager is not None else chat["chat_id"]
        out.append({"type": "chat", "id": "/".join(place), "name": f"{chat.get('group_chat') or chat['pane']} → {named}",
                    "ts": datetime.fromisoformat(entry["ts"]).timestamp(),
                    "actor": {"kind": "pane", "pane_id": who.get("pane_id", ""), "pane_name": who.get("address", "")}})
    return out


async def still_running() -> dict[str, Any]:
    """{since, until, items: [{type, id, name, ts, actor, on}]}, newest first;
    ``since`` None when Guard was never off."""
    from . import change_gate
    from .db_executor import run_in_db_thread
    from .guard import runtime

    off = await run_in_db_thread(lambda: runtime.store().last_off())
    if off is None:
        return {"since": None, "until": None, "items": []}
    since, until = off[0], off[1] if off[1] is not None else time.time()
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for row in await run_in_db_thread(lambda: change_gate.audit().between(since, until)):
        what = _what(row) if row["status"] in ("executed", "confirmed") and not row.get("undone_ts") else None
        if what and row["actor"].get("kind") in guard_off.ACTORS:
            found.setdefault(what, {"type": what[0], "id": what[1], "name": row["label"], "ts": row["ts"],
                                    "actor": row["actor"]})
    for new in [*await _new_schedules(since, until), *await asyncio.to_thread(_new_chats, since, until)]:
        found.setdefault((new["type"], new["id"]), new)
    items = []
    for kind in {kind for kind, _ in found}:
        on = await _on(kind, [i for k, i in found if k == kind])
        items += [{**found[kind, i], "on": state} for i, state in on.items() if state is not False]
    return {"since": off[0], "until": off[1], "items": sorted(items, key=lambda i: i["ts"], reverse=True)}
