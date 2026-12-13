"""A confirmation card for each synced record waiting for the user's approval.

A skill, an MCP server or a prompt another device of the account synced in can
change what runs here, so ``sync_approvals`` holds it until the user says yes.
Settings > Sync lists the holds; this puts each one in front of the user as a
change gate card as well (kind ``sync.approve_incoming``), in the user's
direct chat (never a group) and in the window, so it can be approved or turned
down from Telegram without opening Navide.

- A card is filed when a record starts waiting (``sync_approvals.hold``), and
  once per start for every record still waiting without a live card: a card
  that lapsed must not leave the window as the only place to answer.
- It names the device the record came from, what it is, and every field that
  decides what runs here in full; env and header names, never their values.
- Pressing "Go ahead" decides the hold the way the window does
  (``server_link.decide_sync_approval``): no window is needed. When that fails
  (no Navide Cloud connection, the copy here changed) the card says why and
  the hold keeps waiting. "Don't" rejects it. No answer leaves it waiting.
- A hold decided in Settings, replaced by a newer record or dropped by a local
  edit ends its card, so nobody presses a stale one.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import unicodedata
from types import SimpleNamespace
from typing import Any

from . import change_gate, sync_approvals, sync_engine
from .change_gate_text import SYNC_KIND, SYNC_PREVIEW_LINES, scrub

log = logging.getLogger(__name__)

KIND = SYNC_KIND
#: How long after start-up the cards still waiting are filed again: the chat
#: adapters start in the background.
REPOST_DELAY_S = 20.0

_loop: asyncio.AbstractEventLoop | None = None
_lock = threading.Lock()
#: (scope, item_id) -> (the hold's digest, the gate request id of its card).
_cards: dict[tuple[str, str], tuple[str, str]] = {}
_reposted = False
_tasks: set[asyncio.Future[Any]] = set()
_repost_task: asyncio.Task[None] | None = None


def install(loop: asyncio.AbstractEventLoop | None = None) -> None:
    """Listen for holds, and file the cards of those still waiting once."""
    global _loop
    _loop = loop or asyncio.get_running_loop()
    if _on_change not in sync_approvals.listeners:
        sync_approvals.listeners.append(_on_change)
    global _repost_task
    _repost_task = _loop.create_task(_repost_later())


async def _repost_later() -> None:
    await asyncio.sleep(REPOST_DELAY_S)
    await repost_pending()


def _schedule(coro: Any) -> None:
    loop = _loop
    if loop is None:
        coro.close()
        return
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        task: asyncio.Future[Any] = loop.create_task(coro)
    else:
        task = asyncio.run_coroutine_threadsafe(coro, loop)  # type: ignore[assignment]
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def _on_change(event: str, scope: str, item_id: str) -> None:
    """``sync_approvals`` listener; any thread."""
    if scope in sync_approvals.RETIRED_SCOPES:
        return
    if event == "held":
        _schedule(file_card(scope, item_id))
    else:
        _schedule(_end_card(scope, item_id, event))


#: Rounds ``drain`` waits for cards that file further cards before it gives up.
DRAIN_ROUNDS = 100


async def drain() -> None:
    """Wait for every card filed or ended so far (tests, shutdown). Only what
    is still running is waited on, and only for so many rounds: a future
    that finished but is still listed can never make it spin."""
    for _ in range(DRAIN_ROUNDS):
        running = [t for t in list(_tasks) if not t.done()]
        _tasks.difference_update(t for t in list(_tasks) if t.done())
        if not running:
            return
        await asyncio.gather(*[t if isinstance(t, asyncio.Future) else asyncio.wrap_future(t) for t in running],
                             return_exceptions=True)
    raise RuntimeError("the sync approval cards did not settle")


def _live(request_id: str) -> bool:
    rec = change_gate.requests.get(request_id)
    return rec is not None and rec.status in ("pending", "deciding")


async def _end_card(scope: str, item_id: str, event: str) -> None:
    with _lock:
        card = _cards.pop((scope, item_id), None)
    if card is None:
        return
    status = {"approved": "completed", "rejected": "rejected"}.get(event, "failed")
    await change_gate.settle(card[1], status, None if status != "failed" else "sync:moved_on")


async def repost_pending() -> int:
    """File a card for every record still waiting that has none live; once
    per start. How many were filed."""
    global _reposted
    if _reposted:
        return 0
    _reposted = True
    filed = 0
    for row in sync_approvals.listing(brief=True):
        if row.get("status") != sync_approvals.PENDING:
            continue
        if await file_card(str(row["scope"]), str(row["itemId"])):
            filed += 1
    return filed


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


async def _card_chat(actor: dict[str, Any]) -> dict[str, Any] | None:
    """The direct chat the change gate will put the card in (the kind is
    direct-chat only, routed by find_user_chat), asked ahead only to know
    whether the whole text can follow it as a file."""
    if change_gate.find_user_chat is None:
        return None
    try:
        return await change_gate.find_user_chat(dict(actor), None)
    except Exception:  # noqa: BLE001 - the whole text then goes on the card
        return None


def _takes_files(chat_ref: dict[str, Any] | None) -> bool:
    from . import channels

    manager = channels.get_manager()
    return bool(chat_ref) and manager is not None and manager.takes_files(chat_ref)


async def _send_text_file(chat_ref: dict[str, Any], request_id: str, text: str, filename: str) -> None:
    """The whole text after its card (the card goes in the background)."""
    from . import channels

    sending = change_gate._card_sends.get(request_id)  # noqa: SLF001 - same package
    if sending is not None:
        await asyncio.wait({sending})
    manager = channels.get_manager()
    if manager is not None:
        await manager.post_text_file(chat_ref, text, filename)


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
        masked = [scrub(line) for line in _visible(text).splitlines()]
        text = "\n".join(line for line, _ in masked)
        detail["masked"] = sum(n for _, n in masked)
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


def _apply_for(scope: str, item_id: str, shown_digest: str):
    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from . import server_link

        def decide() -> dict[str, Any]:
            return server_link.decide_sync_approval(scope, item_id, True, shown_digest)

        try:
            out = await asyncio.to_thread(decide)
        except ConnectionError:
            return [{"id": item_id, "ok": False, "error": "sync:offline"}]
        except sync_engine.SyncError as err:
            return [{"id": item_id, "ok": False, "error": _why(str(err))}]
        status = str(out.get("status") or "")
        return [{"id": item_id, "ok": True, "after": {"status": status}}]

    return apply


def _why(error: str) -> str:
    """A decide refusal as a code the card words (its message names ids)."""
    if "changed since it was shown" in error:
        return "sync:moved_on"
    if "changed here since" in error or "another approval changed" in error:
        return "sync:local_changed"
    if "cannot be shown in full" in error:
        return "sync:cannot_show"
    return "sync:not_written"


def _reject_for(scope: str, item_id: str, shown_digest: str):
    async def on_reject() -> None:
        # A "no" needs only the hold itself, not the link: it is kept as
        # rejected, as the window's "Reject" keeps it.
        def decide() -> None:
            sync_approvals.decide(SimpleNamespace(scope=scope), item_id, False, shown_digest)

        try:
            await asyncio.to_thread(decide)
        except sync_engine.SyncError as err:
            log.info("a synced record's card was turned down, but %s", err)

    return on_reject


async def file_card(scope: str, item_id: str) -> bool:
    """Put the card of the hold of *item_id* in front of the user, unless it
    is no longer waiting or its card is still live. Ends the card of an
    earlier version of the same item."""
    record = sync_approvals.entry(scope, item_id)
    if record is None or record.get("status") != sync_approvals.PENDING:
        return False
    shown_digest = str(record.get("digest") or "")
    with _lock:
        old = _cards.get((scope, item_id))
    if old is not None:
        if old[0] == shown_digest and _live(old[1]):
            return False
        await change_gate.settle(old[1], "failed", "sync:moved_on")
    device = _device_name(str(record.get("device") or ""))
    actor = {"kind": "sync", "pane_id": "", "pane_name": device, "workspace": ""}
    target, attach = _target(scope, item_id, record, await _card_chat(actor))
    # No chat_ref: the gate sends a direct-chat-only card to the user's
    # direct chat itself, and never to a group.
    decision = await change_gate.authorize(
        actor, KIND, f"{scope} {target['label']}", [target], apply=_apply_for(scope, item_id, shown_digest),
        on_reject=_reject_for(scope, item_id, shown_digest),
    )
    if decision.decision != "request":
        log.warning("a synced record's card was not filed: %s", decision.reason)
        return False
    with _lock:
        _cards[(scope, item_id)] = (shown_digest, decision.request_id)
    rec = change_gate.requests.get(decision.request_id)
    chat_ref = rec.chat_ref if rec is not None else None
    if attach is not None and chat_ref:
        _schedule(_send_text_file(chat_ref, decision.request_id, *attach))
    return True


def _reset_for_test() -> None:
    global _loop, _reposted, _repost_task
    if _repost_task is not None:
        _repost_task.cancel()
        _repost_task = None
    _loop = None
    _reposted = False
    with _lock:
        _cards.clear()
    _tasks.clear()
    if _on_change in sync_approvals.listeners:
        sync_approvals.listeners.remove(_on_change)
