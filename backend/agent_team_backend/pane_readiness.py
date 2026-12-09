"""After an automatic account switch: check the panes it moved came back.

A switch restarts or rebinds the panes on the outgoing account. Some come
back broken: the CLI exited, stopped on an error, or runs on another account
than the one it was moved to. READINESS_DELAY_S after the commit, each such
pane is rebuilt once (ui.pane.rebuild, the same path as cli_rebuild_pane) and
what was found is kept on the switch's incident (quota_failover
record_readiness). A pane at work or on a prompt is left alone: it is alive.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

log = logging.getLogger(__name__)

#: Long enough for a restarted pane to have started (a resume takes seconds),
#: short enough to catch a broken one before anybody waits on it.
READINESS_DELAY_S = 45.0
#: The states a moved pane is rebuilt from.
STUCK_STATUSES = ["error", "exited", "account_mismatch"]

_remove: Callable[[], None] | None = None
_sleep = asyncio.sleep


async def check(transaction_id: str) -> list[dict[str, Any]]:
    """Rebuild the stuck panes of one committed switch and record the rows."""
    from . import agent_messaging, app
    from .mcp_server import pane_rebuild_tool
    from .mcp_server import server as mcp

    by_workspace: dict[str, list[str]] = {}
    for pane_id in app.quota_failover.readiness_targets(transaction_id):
        entry = agent_messaging.current(pane_id)
        if entry is not None:
            by_workspace.setdefault(entry.workspace_path, []).append(entry.pane_id)
    rows: list[dict[str, Any]] = []
    for workspace, ids in by_workspace.items():
        found, failure = await pane_rebuild_tool.rebuild_in_window(
            workspace, caller=mcp._Caller(kind="host"), route_pane_id=ids[0],
            args={"paneIds": ids, "filter": {"status": STUCK_STATUSES, "workspacePath": workspace}},
        )
        if failure is not None:
            rows.extend({"pane_id": i, "ok": False, "rebuilt": False, "reason": failure["error_code"]} for i in ids)
        else:
            rows.extend(found)
    await app.quota_failover.record_readiness(transaction_id, rows)
    if rows:
        log.info("pane_readiness: switch %s: %s", transaction_id,
                 ", ".join(f"{r['pane_id'][:8]} {r.get('status') or '?'} -> "
                           f"{'rebuilt' if r['rebuilt'] else r.get('reason')}" for r in rows))
    return rows


async def on_commit(event: dict[str, Any]) -> None:
    if not event.get("automatic") or event.get("state") != "committed":
        return
    await _sleep(READINESS_DELAY_S)
    try:
        await check(str(event.get("transactionId") or ""))
    except Exception:  # noqa: BLE001 — a check must never reach the switch
        log.exception("pane_readiness: the check after switch %s failed", event.get("transactionId"))


def install() -> None:
    global _remove
    from .quota_failover import add_commit_listener

    if _remove is None:
        _remove = add_commit_listener(on_commit)


def uninstall() -> None:
    global _remove
    if _remove is not None:
        _remove()
        _remove = None
