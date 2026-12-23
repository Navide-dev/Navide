"""The user's pipeline ceilings (Settings → Pipelines), in the global kv store.

Four values, each a whole number or None for no limit: a reject edge's loop
budget, a node's retry tries, the wait between retries and how deep
sub-pipelines nest. pipeline_graph.LIMITS holds the values in force; this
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
_LOWEST = {"max_loops": 1, "max_tries": 1, "max_retry_wait_ms": 0, "max_subpipeline_depth": 1}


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


def _field(payload: dict, key: str) -> str:
    value = payload.get(key)
    return str(value)[:200] if isinstance(value, str) else ""


async def stalled_notice(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The window paused a run that kept repeating one step without progress:
    the chats hear it too (pipeline_notices), with a Continue button."""
    from . import pipeline_notices

    await pipeline_notices.stalled(_field(payload, "workspace_path"), _field(payload, "name"), _field(payload, "step"))
    await session.send_json(make_response(msg_id, msg_type, {"ok": True}))


async def gate_notice(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The run is waiting at a gate: the chats get Approve and Send back."""
    from . import pipeline_notices

    workspace, node_id = _field(payload, "workspace_path"), _field(payload, "node_id")
    if not workspace or not node_id:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} needs workspace_path and node_id"))
        return
    prompt = payload.get("prompt")
    await pipeline_notices.gate(
        workspace, _field(payload, "name"), _field(payload, "label") or node_id,
        prompt[:500] if isinstance(prompt, str) else "", node_id,
    )
    await session.send_json(make_response(msg_id, msg_type, {"ok": True}))


HANDLERS = {
    "pipeline.limits.get": limits_get,
    "pipeline.limits.set": limits_set,
    "pipeline.stalled_notice": stalled_notice,
    "pipeline.gate_notice": gate_notice,
}
