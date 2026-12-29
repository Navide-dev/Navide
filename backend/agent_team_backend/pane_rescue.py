"""Pane rescue records (plan_c798c5 C3).

Every rescue the window runs — a click on Bring back, an agent's
cli_rescue_pane, or the window's own watch — is kept here, one JSON line per
rescue in the app data dir, so cli_rescue_scan can say what was done lately.
One the watch ran on its own is also told to the pane's commander (the pane
that opened it) and to the chats bound to the pane, its workspace or that
commander: nobody else knows it happened. A click or an agent's call is only
kept — whoever asked already has the answer.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

LOG_NAME = "pane-rescue.jsonl"
#: Past this the oldest half is dropped.
MAX_BYTES = 1_000_000

_TEXT_FIELDS = ("trigger", "by", "pane_id", "new_pane_id", "name", "workspace_path", "agent_key", "problems_text", "reason")
_LIST_FIELDS = ("problems", "done", "needs_user")


def _path() -> Path:
    from .applog import app_data_dir

    return app_data_dir() / LOG_NAME


def _clean(entry: dict[str, Any]) -> dict[str, Any]:
    """Only the fields a record has, each capped: the window sends this."""
    row: dict[str, Any] = {"at": int(entry.get("at") or 0)}
    for key in _TEXT_FIELDS:
        value = entry.get(key)
        row[key] = str(value)[:300] if value not in (None, "") else None
    for key in _LIST_FIELDS:
        value = entry.get(key)
        row[key] = [str(v)[:40] for v in value[:20]] if isinstance(value, list) else []
    row["suggest_close"] = bool(entry.get("suggest_close"))
    row["ok"] = bool(entry.get("ok"))
    row["missed_sent"] = max(0, int(entry.get("missed_sent") or 0))
    # Leaving the limit menu: whether the continue text went in. None when no
    # continue was tried, so a record never claims one either way.
    continued = entry.get("continued")
    row["continued"] = None if continued is None else bool(continued)
    # The one newer conversation a pane waits for the user to take or leave.
    choice = entry.get("newer_choice")
    if isinstance(choice, dict) and choice.get("current") and choice.get("newer"):
        row["newer_choice"] = {key: str(choice.get(key) or "")[:100] for key in ("current", "newer", "last_at")}
    return row


def _append(row: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, ensure_ascii=False) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(line)
    if path.stat().st_size > MAX_BYTES:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        kept: list[str] = []
        size = 0
        for kept_line in reversed(lines):
            size += len(kept_line.encode("utf-8"))
            if size > MAX_BYTES // 2:
                break
            kept.append(kept_line)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.writelines(reversed(kept))
        os.replace(tmp, path)


def recent(limit: int = 20, workspace_path: str = "") -> list[dict[str, Any]]:
    """The latest records, newest first; one workspace when named."""
    try:
        lines = _path().read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    rows: list[dict[str, Any]] = []
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if workspace_path and row.get("workspace_path") != workspace_path:
            continue
        rows.append(row)
        if len(rows) >= max(1, limit):
            break
    return rows


def notice_text(lang: str, row: dict[str, Any]) -> str:
    from .change_gate_text import clean
    from .channels import notice_text as chat_text, quick_menu

    pane = clean(row.get("name") or (row.get("pane_id") or "")[:8])
    if "open-elsewhere" in row["needs_user"]:
        return chat_text.text(lang, "open_failed_elsewhere", pane=pane)
    # Translated here, in the notice's own language: the window's
    # problems_text is in its UI language and is only the fallback.
    why = quick_menu.rescue_problems_text(lang, row["problems"]) or row.get("problems_text") or ""
    if row["suggest_close"]:
        return quick_menu.text(lang, "pane_rescue_suggest_close", pane=pane)
    if row["needs_user"]:
        return quick_menu.text(lang, "pane_rescue_needs_user", pane=pane, why=why)
    if not row["ok"]:
        key = "pane_rescue_backed_off" if row["reason"] == "backed-off" else "pane_rescue_failed"
        return quick_menu.text(lang, key, pane=pane, why=why)
    missed = quick_menu.text(lang, "pane_rescue_missed", count=row["missed_sent"]) if row["missed_sent"] else ""
    return quick_menu.text(lang, "pane_rescued", pane=pane, why=why, missed=missed)


def result_row(raw: dict[str, Any]) -> dict[str, Any]:
    """One pane's answer from the window's ui.pane.rescue, in snake case."""
    return {
        "pane_id": str(raw.get("paneId") or ""),
        "ok": bool(raw.get("ok")),
        "rescued": bool(raw.get("rescued")),
        "new_pane_id": str(raw.get("newPaneId") or "") or None,
        "done": list(raw.get("done") or []),
        "problems": list(raw.get("problems") or []),
        "needs_user": list(raw.get("needsUser") or []),
        "suggest_close": bool(raw.get("suggestClose")),
        "missed_sent": int(raw.get("missedSent") or 0),
        "reason": str(raw.get("reason") or "") or None,
    }


async def request(pane_id: str, workspace_path: str, *, trigger: str, by: str, caller: Any = None) -> dict[str, Any]:
    """Ask the window holding ``pane_id`` to bring it back (ui.pane.rescue), as
    ``caller`` (Navide itself when None): cli_rescue_pane and a chat notice's
    button. ``{ok, row}``, or ``{ok: false, error, error_code}`` when the window
    did not answer."""
    from .mcp_server import server as mcp

    reply = await mcp._ui_request(
        workspace_path, "invoke", caller=caller if caller is not None else mcp._Caller(kind="host"),
        route_pane_id=pane_id, action="ui.pane.rescue",
        args={"paneIds": [pane_id], "trigger": trigger, "by": by},
    )
    if not reply.get("ok"):
        return {"ok": False, "error": str(reply.get("error") or "the window owning this pane did not answer"),
                "error_code": str(reply.get("error_code") or "ui_action_failed")}
    rows = [r for r in (reply.get("result") or {}).get("results") or [] if isinstance(r, dict)]
    row = next((result_row(r) for r in rows if r.get("paneId") == pane_id), None) or result_row(
        {"paneId": pane_id, "reason": "no-answer"})
    return {"ok": True, "row": row}


# ── production seams ────────────────────────────────────────────────────────


async def _language() -> str:
    from . import channels
    from .channels import quick_menu

    manager = channels.get_manager()
    if manager is None:
        return quick_menu.DEFAULT_LANGUAGE
    return await manager._lang()


async def _send_to_commander(pane_id: str, text: str) -> None:
    from . import agent_messaging
    from .mcp_server import server as mcp

    entry = agent_messaging.current(pane_id)
    parent = entry.spawned_by if entry is not None else ""
    if not parent or agent_messaging.current(parent) is None:
        return
    answer = await mcp._send(mcp._Caller(kind="host"), "", text, pane_id=parent,
                             taint_detail=f"rescue notice about pane {pane_id}", notice=True)
    if not answer.get("ok", True):
        log.info("pane rescue: notice to %s not sent: %s", parent, answer.get("error") or answer)


async def _send_to_chats(text: str, pane_id: str, workspace_path: str,
                         buttons: list[tuple[str, str]] | None = None, kept_text: str = "") -> None:
    from . import agent_messaging, channels

    manager = channels.get_manager()
    if manager is None:
        return
    entry = agent_messaging.current(pane_id)
    await manager._notify_pane_chats(text, pane_id, workspace_path, entry.spawned_by if entry is not None else "",
                                     buttons, kept_text=kept_text)


def _choice_card(lang: str, row: dict[str, Any], pane_id: str) -> dict[str, Any]:
    """What the chats' notice adds for a pane that waits for the user's pick: when the newer
    conversation was last written to, and the two answers. Nothing unless every chat the
    notice goes to is one person's: only the user may pick."""
    from . import agent_messaging, channels
    from .change_gate_text import clean
    from .channels import notice_actions

    manager, workspace = channels.get_manager(), row.get("workspace_path") or ""
    entry = agent_messaging.current(pane_id)
    if "newer_choice" not in row or manager is None or not manager.pane_chats_are_one_person(
            pane_id, workspace, entry.spawned_by if entry is not None else ""):
        return {}
    line, buttons = notice_actions.choice_card(lang, pane_id, workspace, clean(row.get("name") or pane_id[:8]), row["newer_choice"])
    text = notice_text(lang, row)
    return {"text": f"{text}\n{line}" if line else text, "buttons": buttons, "kept_text": text}


async def _send_menu_to_chats(pane_id: str, workspace_path: str) -> None:
    """The menu only the user can answer, to the chats the notice went to."""
    from . import agent_messaging, channels

    manager = channels.get_manager()
    if manager is None:
        return
    entry = agent_messaging.current(pane_id)
    await manager.relay_pane_menu_to_chats(pane_id, workspace_path, entry.spawned_by if entry is not None else "")


def notice_buttons(lang: str, row: dict[str, Any], pane_id: str) -> list[tuple[str, str]] | None:
    """A stopped pane the watch could not bring back, or a finished one: try again, or
    reclaim it, from the chat. None for a pane that came back, or one that waits for the
    user to pick its conversation, or to change over to it, or whose CLI never printed:
    neither button does that."""
    from .change_gate_text import clean
    from .channels import notice_actions

    if {"session-choice", "session-not-switched", "hung-busy"} & set(row["needs_user"]) or row["ok"] and not row["needs_user"] and not row["suggest_close"]:
        return None
    pane = clean(row.get("name") or pane_id[:8])
    return notice_actions.rescue_buttons(lang, pane_id, row.get("workspace_path") or "", pane,
                                         first=row["suggest_close"])


# One notice per pane per gap: the watch already backs off, this keeps a
# window that records in a loop from flooding the commander and the chats.
NOTICE_GAP_S = 60.0
_last_notice: dict[str, float] = {}
# The same finding only the user can settle, on the same pane, is not told again
# for this long (12-17: a pane reclaimed and woken landed on the resume menu
# again and again, each time told anew). A different finding is told at once.
RETELL_GAP_S = 30 * 60.0
_last_told: dict[str, tuple[str, float]] = {}


def address_name(pane_id: str, fallback: str) -> str:
    """The name ``pane_id`` is messaged by. The window sends the title, which a second pane of
    one conversation shares with the first: used as an address, it reaches the other pane."""
    from . import agent_messaging

    entry = agent_messaging.current(pane_id)
    return entry.name if entry is not None and entry.name else fallback


async def record(entry: dict[str, Any]) -> dict[str, Any]:
    """Keep one rescue; tell the commander and chats when the watch ran it."""
    row = _clean(entry)
    row["name"] = address_name(row["new_pane_id"] or row["pane_id"] or "", row["name"] or "") or None
    try:
        _append(row)
    except OSError:
        log.warning("pane rescue: record not written", exc_info=True)
    if row["trigger"] != "auto":
        return row
    pane_id = row["new_pane_id"] or row["pane_id"] or ""
    # Keyed by what survives a rebuild (a rescued pane comes back under a new
    # id), so one pane cannot dodge the gap by changing ids.
    key = f"{row['workspace_path'] or ''}\u0000{row['name'] or pane_id}"
    now = time.monotonic()
    for old in [k for k, at in _last_notice.items() if now - at >= NOTICE_GAP_S]:
        del _last_notice[old]
    if key in _last_notice:
        return row
    for old_key in [k for k, (_f, at) in _last_told.items() if now - at >= RETELL_GAP_S]:
        del _last_told[old_key]
    finding = ",".join(sorted(row["needs_user"])) if row["needs_user"] else ""
    if finding:
        if _last_told.get(key, ("", 0.0))[0] == finding:
            return row
        _last_told[key] = (finding, now)
    _last_notice[key] = now
    lang = await _language()
    text = notice_text(lang, row)
    buttons = notice_buttons(lang, row, pane_id)
    card = {"text": text, "buttons": buttons, **_choice_card(lang, row, pane_id)}
    for send in (_send_to_commander(pane_id, text),
                 _send_to_chats(pane_id=pane_id, workspace_path=row["workspace_path"] or "", **card)):
        try:
            await send
        except Exception:  # noqa: BLE001 — a notice must never fail the record
            log.warning("pane rescue: notice failed", exc_info=True)
    if "resume-menu" in row["needs_user"]:
        try:
            await _send_menu_to_chats(pane_id, row["workspace_path"] or "")
        except Exception:  # noqa: BLE001
            log.warning("pane rescue: menu card failed", exc_info=True)
    return row
