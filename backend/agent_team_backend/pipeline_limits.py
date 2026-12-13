"""The user's pipeline ceilings (Settings → Pipelines), in the global kv store.

Five values, each a whole number or None for no limit: a reject edge's loop
budget, a node's retry tries, the wait between retries, how deep
sub-pipelines nest and how many command nodes run at once (one count for the
whole app, every workspace and window together). pipeline_graph.LIMITS holds the values in force; this
module loads them at startup and keeps them in step when the user saves.

A graph is checked against the ceilings when it is saved, so one saved under a
higher ceiling keeps its values until it is edited.
"""

from __future__ import annotations

import time
from typing import Any

from . import pipeline_graph
from .ipc import make_error, make_response

KEY = "pipeline.limits"
#: The lowest value each ceiling takes.
_LOWEST = {
    "max_loops": 1, "max_tries": 1, "max_retry_wait_ms": 0, "max_subpipeline_depth": 1, "max_parallel_commands": 1,
}


class LimitsInvalid(ValueError):
    """A value the settings refuse."""


def _normalize(raw: Any, previous: dict[str, int | None]) -> dict[str, int | None]:
    if not isinstance(raw, dict):
        raise LimitsInvalid("settings must be an object")
    unknown = set(raw) - set(_LOWEST)
    if unknown:
        raise LimitsInvalid(f"unknown setting {sorted(unknown)[0]}")
    result = dict(previous)
    for key, value in raw.items():
        if value is None:
            result[key] = None
            continue
        if not isinstance(value, int) or isinstance(value, bool) or value < _LOWEST[key]:
            raise LimitsInvalid(f"{key} must be an integer {_LOWEST[key]} or more, or null for no limit")
        result[key] = value
    return result


def read(db: Any) -> dict[str, int | None]:
    """The stored settings over the defaults; a damaged entry reads as the defaults."""
    stored = db.kv_get(KEY, {})
    try:
        return _normalize(stored if isinstance(stored, dict) else {}, dict(pipeline_graph.DEFAULT_LIMITS))
    except LimitsInvalid:
        return dict(pipeline_graph.DEFAULT_LIMITS)


def load(db: Any) -> dict[str, int | None]:
    """Put the stored settings in force."""
    settings = read(db)
    pipeline_graph.LIMITS.update(settings)
    return settings


def save(db: Any, changes: Any) -> dict[str, int | None]:
    """Change some of the settings; raises LimitsInvalid and keeps them as they were."""
    settings = _normalize(changes, read(db))
    db.kv_set(KEY, settings, now=int(time.time()))
    pipeline_graph.LIMITS.update(settings)
    from . import pipeline_command

    pipeline_command.wake_waiters()
    return settings


async def limits_get(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    from . import app

    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "settings": read(app.database)}))


async def limits_set(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """``settings`` holds the keys that change; null turns a ceiling off."""
    from . import app

    try:
        settings = save(app.database, payload.get("settings"))
    except LimitsInvalid as err:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", str(err)))
        return
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "settings": settings}))


async def stalled_notice(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The window paused a run that kept repeating one step without progress:
    the main bot's direct chats hear it too."""
    from .channels import get_manager

    manager = get_manager()
    if manager is not None:
        await manager.notify_owner(
            "pipeline_stalled", name=str(payload.get("name") or "")[:200], step=str(payload.get("step") or "")[:200],
        )
    await session.send_json(make_response(msg_id, msg_type, {"ok": True}))


HANDLERS = {
    "pipeline.limits.get": limits_get,
    "pipeline.limits.set": limits_set,
    "pipeline.stalled_notice": stalled_notice,
}
