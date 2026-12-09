"""Pane succession: a closed pane's identity passes to the pane that took it over.

A pane is taken over when another pane carries on its work under a new id —
the "<name>-續" pane a rescue opens onto a copied conversation, then renames
back. Two moments say so:

- the close: a live, realized pane named "<name>-續" (or "<name>-續2"…) in the
  same workspace is the successor (``find_successor``);
- a rename back: a live pane renamed to the name of a pane closed within
  ``LATE_SUCCESSION_WINDOW_S`` that nobody took over yet (``find_closed_by_name``).

Either way ``hand_over`` moves what was tied to the old id: the scheduled jobs
it owned or aimed at, its chat binding, its commander identity. The children
move in the project store, under the same lock as the close (see
ProjectStore.record_manual_pane_unspawn / record_late_succession), and the
record keeps ``succeeded_by`` so a later wake follows the successor instead of
reopening the old session. The queue lives in the window, which moves it when
the unspawn answer names the successor.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

log = logging.getLogger(__name__)

SUCCESSOR_SUFFIX = "-續"
LATE_SUCCESSION_WINDOW_S = 30 * 60


def is_successor_name(candidate: str, name: str) -> bool:
    """Whether ``candidate`` is ``name`` with the successor suffix ("X-續", "X-續2", "X-續-2")."""
    if not name or not candidate:
        return False
    return re.fullmatch(re.escape(name + SUCCESSOR_SUFFIX) + r"(-?\d+)?", candidate) is not None


def find_successor(closing_pane_id: str, workspace_path: str) -> Any | None:
    """The live pane taking ``closing_pane_id`` over, or None.

    Only a pane that is on screen, realized (not a restore placeholder), its
    window connected, and in the same workspace counts. Several candidates
    resolve to the exact "<name>-續" one; otherwise none is guessed.
    """
    from . import agent_messaging

    closing = agent_messaging._PANES.get(closing_pane_id)
    if closing is None or not closing.name:
        return None
    workspace = agent_messaging._normalize_workspace(workspace_path)
    candidates = [
        e for e in agent_messaging.list_panes(workspace)
        if e.pane_id != closing_pane_id and not e.offline and e.realized
        and is_successor_name(e.name, closing.name)
    ]
    if len(candidates) == 1:
        return candidates[0]
    exact = [e for e in candidates if e.name == closing.name + SUCCESSOR_SUFFIX]
    return exact[0] if len(exact) == 1 else None


def find_closed_by_name(project: Any, name: str, pane_id: str, *, now: datetime | None = None) -> Any | None:
    """The record of a pane closed recently under ``name`` that nobody took over, or None."""
    if not name or project is None:
        return None
    now = now or datetime.now(timezone.utc)
    hits = []
    for record in project.panes:
        if record.pane_id == pane_id or record.spawn_status != "removed" or record.succeeded_by:
            continue
        if record.origin == "pipeline" or (record.custom_name or record.auto_name) != name:
            continue
        try:
            closed_at = datetime.fromisoformat(record.removed_at.replace("Z", "+00:00"))
        except ValueError:
            continue
        if (now - closed_at).total_seconds() <= LATE_SUCCESSION_WINDOW_S:
            hits.append((closed_at, record))
    return max(hits, key=lambda h: h[0])[1] if hits else None


async def hand_over(
    workspace_path: str, from_pane_id: str, to_pane_id: str, *,
    from_name: str = "", to_name: str = "",
    from_session_id: str = "", to_session_id: str = "",
) -> dict[str, Any]:
    """Move what was tied to ``from_pane_id`` onto ``to_pane_id``. Each part fails alone."""
    from . import scheduler
    from .channels import get_manager
    from .ws_handlers import _commander_follow_rebuild

    summary: dict[str, Any] = {"from": from_pane_id, "to": to_pane_id}
    try:
        summary["jobs"] = await scheduler.get_service().rebind_after_rebuild(
            from_pane_id, to_pane_id, from_session_id, to_session_id, succession=True)
    except Exception:  # noqa: BLE001
        log.exception("pane succession: jobs of %s did not follow %s", from_pane_id, to_pane_id)
    manager = get_manager()
    if manager is not None:
        try:
            summary["binding"] = (await manager.hand_over(
                from_pane_id, to_pane_id, from_name=from_name, to_name=to_name)).get("moved", False)
        except Exception:  # noqa: BLE001
            log.exception("pane succession: binding of %s did not follow %s", from_pane_id, to_pane_id)
    await _commander_follow_rebuild(to_pane_id, [from_pane_id])
    log.info("pane succession: %s (%s) taken over by %s (%s) in %s: jobs=%s binding=%s",
             from_pane_id, from_name or "?", to_pane_id, to_name or "?", workspace_path,
             summary.get("jobs"), summary.get("binding"))
    return summary


async def take_over_by_rename(workspace_path: str, pane_id: str, name: str) -> dict[str, Any] | None:
    """``pane_id`` was just renamed to ``name``: when a pane closed recently under that name
    and nobody took it over, this pane does now. None when nothing was taken over."""
    from . import agent_messaging, app
    from .db_executor import run_in_db_thread

    entry = agent_messaging._PANES.get(pane_id)
    if entry is None or entry.offline or not entry.realized:
        return None
    project = app.project_store.peek(workspace_path)
    closed = find_closed_by_name(project, name, pane_id)
    if closed is None:
        return None
    if not await run_in_db_thread(app.project_store.record_late_succession, workspace_path,
                                  closed_pane_id=closed.pane_id, successor=pane_id):
        return None
    sessions = {p.pane_id: p.session_id for p in project.panes}
    return await hand_over(workspace_path, closed.pane_id, pane_id, from_name=name, to_name=name,
                           from_session_id=closed.session_id, to_session_id=sessions.get(pane_id, ""))
