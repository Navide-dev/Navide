"""What /sync shows of each synced record waiting for the user's approval.

A skill, an MCP server or a prompt another device of the account synced in can
change what runs here, so ``sync_approvals`` holds it until the user says yes.
Settings > Sync lists the holds; /sync in the user's direct chat lists them in
one message (channels/sync_menu), through ``waiting``, ``detail_text`` and
``decide`` here.

- Nothing is pushed: a record arriving, or the app starting, puts nothing in
  front of the user (user decision 2026-12-16), as Settings > Sync shows the
  holds only when it is opened. There is no auto-apply: a synced record that
  would change what runs here always waits.
- An item names the device it came from, what it is, and every field that
  decides what runs here in full; env and header names, never their values.
  Its text is masked whole before it is cut, and a long one follows as a file.
- Deciding goes the way the window does (``server_link.decide_sync_approval``,
  ``sync_approvals.decide``) at the version shown: a newer one is refused.
"""

from __future__ import annotations

import asyncio
import logging
import unicodedata
from types import SimpleNamespace
from typing import Any

from . import card_paths, card_values, sync_approvals, sync_engine
from .change_gate_text import SYNC_KIND, SYNC_PREVIEW_LINES, scrub

log = logging.getLogger(__name__)

KIND = SYNC_KIND


def _device_name(device_id: str) -> str:
    """The name the account's device directory knows *device_id* by, or ""."""
    if not device_id:
        return ""
    from . import server_link

    link = server_link._link  # noqa: SLF001 - same package
    if link is None:
        return ""
    try:
        return str(link._device_name_for(device_id) or "")  # noqa: SLF001
    except Exception:  # noqa: BLE001 - unnamed is shown as "another device"
        return ""


def _takes_files(chat_ref: dict[str, Any] | None) -> bool:
    from . import channels

    manager = channels.get_manager()
    return bool(chat_ref) and manager is not None and manager.takes_files(chat_ref)


def _skill_text(scope: str, item_id: str, summary: dict[str, Any]) -> str:
    """A held skill's SKILL.md whole (from the held files where they came with
    the record, else the review's copy), then the preview of every other file
    the review shows."""
    skill_md = summary.get("skillMd") if isinstance(summary.get("skillMd"), str) else ""
    payload = sync_approvals.held_payload(scope, item_id)
    content = payload.get("content") if isinstance(payload, dict) else None
    if isinstance(content, dict):
        from . import sync_scopes

        try:
            decoded = {str(rel): sync_scopes._skill_file_bytes(entry) for rel, entry in content.items()}  # noqa: SLF001
            name = sync_scopes._skill_md_name(decoded)  # noqa: SLF001
            raw = decoded.get(name) if name else None
            if raw:
                skill_md = raw.decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - the review's copy stands in
            pass
    parts = [skill_md]
    for preview in summary.get("previews") or []:
        if isinstance(preview, dict) and isinstance(preview.get("preview"), str):
            parts.append(f"--- {preview.get('path', '')} ---\n{preview['preview']}")
    return "\n\n".join(part for part in parts if part)


def _visible(text: str) -> str:
    """``text`` without the characters that draw as nothing (zero-width,
    bidi), which could split a secret where its pattern no longer sees it;
    its lines and indentation are kept."""
    return "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf"))


def _full_text(scope: str, item_id: str, summary: dict[str, Any]) -> tuple[str, str]:
    """A skill's or prompt's text for its card, and the file name it is attached as."""
    if scope in ("skills", "skill-files"):
        return _skill_text(scope, item_id, summary), "SKILL.md.txt"
    if scope == "prompts":
        payload = sync_approvals.held_payload(scope, item_id)
        text = payload.get("prompt") if isinstance(payload, dict) else None
        return (text if isinstance(text, str) else ""), "prompt.txt"
    return "", ""


def _target(scope: str, item_id: str, record: dict[str, Any],
            chat_ref: dict[str, Any] | None = None) -> tuple[dict[str, Any], tuple[str, str] | None]:
    """The card's one item: what the record is and what it would run; and the
    text to attach as a file after the card, with its name, or None."""
    try:
        row = sync_approvals.detail(scope, item_id)
    except sync_engine.SyncError:
        row = {"summary": {}, "displayable": False, "kind": record.get("kind")}
    summary = row.get("summary") if isinstance(row.get("summary"), dict) else {}
    detail: dict[str, Any] = {
        "scope": scope,
        "change": str(row.get("kind") or record.get("kind") or "new"),
        "device": _device_name(str(record.get("device") or "")),
        "displayable": bool(row.get("displayable")),
    }
    if scope == "mcp":
        for key in ("command", "transport", "url", "cwd"):
            if summary.get(key):
                detail[key] = str(summary[key])
        if isinstance(summary.get("args"), list):
            detail["args"] = [str(a) for a in summary["args"]]
        for key in ("env", "headers"):
            # Names only: a value may be a secret.
            if isinstance(summary.get(key), dict) and summary[key]:
                detail[key] = sorted(str(k) for k in summary[key])
        if detail["change"] == sync_approvals.KIND_CHANGED:
            detail["changes"] = [k for k in record.get("changed") or [] if k != "name"]
    elif scope in ("skills", "skill-files"):
        if isinstance(summary.get("files"), list):
            detail["files"] = len(summary["files"])
        if isinstance(summary.get("executable"), list) and summary["executable"]:
            detail["executable"] = [str(x) for x in summary["executable"]]
        if "targets" in summary:
            detail["targets"] = summary.get("targets")
        if "files" not in summary and isinstance(summary.get("enabled"), bool):
            detail["enabled"] = summary["enabled"]
    attach = None
    text, filename = _full_text(scope, item_id, summary)
    if text:
        # Masked whole, before it is cut into the card's first lines: both the
        # card and the attachment carry only the masked text.
        text, detail["masked"] = scrub(_visible(text))
        lines = text.splitlines()
        detail["total_lines"] = len(lines)
        if len(lines) > SYNC_PREVIEW_LINES and _takes_files(chat_ref):
            # Its first lines here, the whole of it attached.
            detail["preview"], detail["attached"] = lines[:SYNC_PREVIEW_LINES], True
            attach = (text, filename)
        else:
            # No file can go to this chat: the whole text is on the card.
            detail["preview"] = lines
    name = str(summary.get("name") or item_id)
    return {"id": item_id, "label": name, "detail": {"sync": detail}}, attach


def _why(error: str) -> str:
    """A decide refusal as a code /sync words (its message names ids)."""
    if "changed since it was shown" in error:
        return "moved_on"
    if "changed here since" in error or "another approval changed" in error:
        return "local_changed"
    if "cannot be shown in full" in error:
        return "cannot_show"
    return "not_written"


# ── /sync's list (channels/sync_menu) ─────────────────────────────────────────


def waiting(lang: str = "") -> list[dict[str, str]]:
    """Every record still waiting, oldest first: ``{scope, item_id, digest,
    device, name}``, its name masked as a card masks it."""
    from .change_gate_text import _lang, _sync_label

    code = _lang(lang)
    out: list[dict[str, str]] = []
    for row in sync_approvals.listing(brief=True):
        scope, item_id = str(row.get("scope") or ""), str(row.get("itemId") or "")
        if row.get("status") != sync_approvals.PENDING or scope in sync_approvals.RETIRED_SCOPES:
            continue
        record = sync_approvals.entry(scope, item_id)
        if record is None or record.get("status") != sync_approvals.PENDING:
            continue
        summary = row.get("summary") if isinstance(row.get("summary"), dict) else {}
        out.append({"scope": scope, "item_id": item_id, "digest": str(record.get("digest") or ""),
                    "device": _device_name(str(record.get("device") or "")),
                    "name": _sync_label({"label": str(summary.get("name") or item_id)}, code)[0]})
    return out


def current(scope: str, item_id: str, digest: str) -> bool:
    """Whether the record of *item_id* still waits at the version *digest*."""
    record = sync_approvals.entry(scope, item_id)
    return (record is not None and record.get("status") == sync_approvals.PENDING
            and str(record.get("digest") or "") == digest)


def detail_text(scope: str, item_id: str, digest: str, chat_ref: dict[str, Any] | None,
                lang: str = "") -> tuple[str, tuple[str, str] | None] | None:
    """The record's whole card text at *digest* (every field that decides what
    runs here; env and header names only), and the long text to send after it
    as a file, with its name, or None; None when it no longer waits at that
    version."""
    from .change_gate_text import card_text

    if not current(scope, item_id, digest):
        return None
    target, attach = _target(scope, item_id, sync_approvals.entry(scope, item_id) or {}, chat_ref)
    # Read in a chat only: what it runs, without the values a key could be in.
    return card_text(card_paths.short(card_values.for_sending({"kind": KIND, "items": [target]})), lang), attach


async def decide(scope: str, item_id: str, digest: str, approve: bool) -> str:
    """Decide the record of *item_id* shown at *digest*, as Settings > Sync
    does. "applied", "deferred" (approved; it lands once its files are
    here), "rejected", or why not: "moved_on", "offline", "local_changed",
    "cannot_show", "not_written". A refusal leaves it waiting."""
    from . import server_link

    if not current(scope, item_id, digest):
        return "moved_on"

    def run() -> dict[str, Any] | None:
        if approve:
            return server_link.decide_sync_approval(scope, item_id, True, digest)
        # A "no" needs only the hold, not the link: kept as rejected.
        sync_approvals.decide(SimpleNamespace(scope=scope), item_id, False, digest)
        return None

    try:
        out = await asyncio.to_thread(run)
    except ConnectionError:
        return "offline"
    except sync_engine.SyncError as err:
        return _why(str(err))
    except Exception as err:  # noqa: BLE001 - told as not written, in the user's words
        log.warning("deciding a synced record failed: %s", err)
        return "not_written"
    if not approve:
        return "rejected"
    return "deferred" if isinstance(out, dict) and out.get("status") == sync_approvals.APPROVED else "applied"
