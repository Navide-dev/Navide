"""Tell the pane that opened a pane the usage limit stopped that it is back.

An account switch restarts the panes following the active account. One that
sat on the usage-limit menu comes back on its conversation and the window
tells it to carry on (App.vue armPaneContinue). Whoever opened it — a
commander waiting on its report — learns nothing from that, and on 12-06 a
commander waited two hours on a pane that had long been moved. The window
reports each such pane here; this sends the opener one line.

A notice only: it moves no account, restarts nothing, and a failure is logged
and never reaches the window's switch.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def prompt_safe_account(label: str, profile_id: str) -> str:
    """The account as it may be typed into a conversation (which reaches the
    vendor): its name, never an email — as the window's promptSafeAccountName."""
    label = label.strip()
    if label and "@" not in label:
        return label
    return "Default" if profile_id in ("", "__default__") else f"Account {profile_id[:8]}"


def opener_text(pane_name: str, account: str) -> str:
    from . import mobile_settings
    from .channels import quick_menu

    return quick_menu.text(mobile_settings.desktop_language(), "switch_resumed_opener", pane=pane_name, account=account)


async def notify_opener(
    *, pane_id: str, previous_pane_id: str, pane_name: str, account: str,
) -> str:
    """Send the opener of ``pane_id`` (or of the id it had before the restart)
    the notice. Returns the opener's pane id, or "" when there is none to tell."""
    from . import agent_messaging
    from .mcp_server import server as mcp

    ids = [pid for pid in (pane_id, previous_pane_id) if pid]
    entry = next((e for e in (agent_messaging.current(pid) for pid in ids) if e is not None), None)
    if entry is None:
        return ""
    opener_id = entry.opened_by or entry.spawned_by
    if not opener_id or opener_id in ids:
        return ""
    opener = agent_messaging.current(opener_id)
    if opener is None:
        return ""
    name = pane_name or entry.name or pane_id
    answer = await mcp._send(mcp._Caller(kind="host"), "", opener_text(name, account), pane_id=opener.pane_id,
                             notice=True)
    if not answer.get("ok", True):
        log.info("switch resume notice to %s not sent: %s", opener.pane_id, answer.get("error") or answer)
        return ""
    return opener.pane_id
