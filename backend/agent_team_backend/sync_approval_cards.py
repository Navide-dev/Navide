"""A confirmation card for each synced record waiting for the user's approval.

A skill, an MCP server or a prompt another device of the account synced in can
change what runs here, so ``sync_approvals`` holds it until the user says yes.
Settings > Sync lists the holds; this puts each one in front of the user as a
change gate card as well (kind ``sync.approve_incoming``), in the user's
direct chat (never a group) and in the window, so it can be approved or turned
down from Telegram without opening Navide.

- Nothing is pushed: a record arriving, or the app starting, puts nothing in
  front of the user (user decision 2026-12-16), as Settings > Sync shows the
  holds only when it is opened. /sync in the user's direct chat lists them in
  one message (channels/sync_menu, through ``waiting``, ``detail_text`` and
  ``decide``). There is no auto-apply: a synced record that would change
  what runs here always waits.
- A newer version of an item whose card is live replaces that card, so nobody
  presses a stale one; one with no live card stays quiet until asked.
- It names the device the record came from, what it is, and every field that
  decides what runs here in full; env and header names, never their values.
- Pressing "Go ahead" decides the hold the way the window does
  (``server_link.decide_sync_approval``): no window is needed. When that fails
  (no Navide Cloud connection, the copy here changed) the chat is told why,
  the hold keeps waiting and its card is filed again. "Don't" rejects it. No
  answer leaves it waiting.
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
_loop: asyncio.AbstractEventLoop | None = None
_lock = threading.Lock()
#: (scope, item_id) -> (the hold's digest, the gate request id of its card;
#: None while it is being filed, so a second filing at once sends nothing;
#: and the chat the user asked from, where a card filed again goes).
_cards: dict[tuple[str, str], tuple[str, str | None, dict[str, Any] | None]] = {}
#: Request id -> the text sent as a file after its card, and its name.
_attachments: dict[str, tuple[str, str]] = {}
#: Request id -> the chat that file went to: sent again only where the card moved.
_attached_to: dict[str, dict[str, Any]] = {}
#: How long a failed approval's card waits for the gate to finish with it
#: before it is filed again (rounds of REFILE_STEP_S).
REFILE_ROUNDS = 500
REFILE_STEP_S = 0.01
_tasks: set[asyncio.Future[Any]] = set()


def install(loop: asyncio.AbstractEventLoop | None = None) -> None:
    """Listen for holds; no card is filed until the user asks."""
    global _loop
    _loop = loop or asyncio.get_running_loop()
    if _on_change not in sync_approvals.listeners:
        sync_approvals.listeners.append(_on_change)
    if _on_card_posted not in change_gate.card_posted:
        change_gate.card_posted.append(_on_card_posted)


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
        with _lock:
            card = _cards.get((scope, item_id))
        if card is not None and card[1] is not None and _live(card[1]):
            # A newer version of one the user has in front of them: its card
            # is replaced. Anything else waits until asked.
            _schedule(file_card(scope, item_id, card[2]))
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
    if card is None or card[1] is None:
        return  # none, or still being filed (file_card ends it once it is)
    _forget(card[1])
    status = {"approved": "completed", "rejected": "rejected"}.get(event, "failed")
    await change_gate.settle(card[1], status, None if status != "failed" else "sync:moved_on")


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


async def _card_chat(actor: dict[str, Any], prefer: dict[str, Any] | None) -> dict[str, Any] | None:
    """The direct chat the change gate will put the card in (the kind is
    direct-chat only, routed by find_user_chat), asked ahead only to know
    whether the whole text can follow it as a file."""
    if change_gate.find_user_chat is None:
        return None
    try:
        return await change_gate.find_user_chat(dict(actor), prefer)
    except Exception:  # noqa: BLE001 - the whole text then goes on the card
        return None


def _takes_files(chat_ref: dict[str, Any] | None) -> bool:
    from . import channels

    manager = channels.get_manager()
    return bool(chat_ref) and manager is not None and manager.takes_files(chat_ref)


async def _on_card_posted(rec: Any) -> None:
    """The whole text after its card, in the chat the card is in now: once
    there, and again only when /pending moved the card to another chat."""
    from . import channels

    attach = _attachments.get(rec.request_id)
    if attach is None or not rec.chat_ref:
        return
    sent_to = _attached_to.get(rec.request_id)
    if sent_to is not None and change_gate.same_chat(sent_to, rec.chat_ref):
        return
    manager = channels.get_manager()
    if manager is not None and await manager.post_text_file(rec.chat_ref, *attach):
        _attached_to[rec.request_id] = dict(rec.chat_ref)


def _forget(request_id: str | None) -> None:
    if request_id:
        _attachments.pop(request_id, None)
        _attached_to.pop(request_id, None)


def _refile(scope: str, item_id: str) -> None:
    """File the card again once the gate is done with the one just pressed:
    a failed answer leaves the hold waiting, and a card is how it is answered
    from the chat (not the window alone)."""
    async def run() -> None:
        with _lock:
            card = _cards.get((scope, item_id))
        request_id = card[1] if card is not None else None
        for _ in range(REFILE_ROUNDS):
            if request_id is None or not _live(request_id):
                break
            await asyncio.sleep(REFILE_STEP_S)
        await file_card(scope, item_id, card[2] if card is not None else None)

    _schedule(run())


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


def _apply_for(scope: str, item_id: str, shown_digest: str):
    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from . import server_link

        def decide() -> dict[str, Any]:
            return server_link.decide_sync_approval(scope, item_id, True, shown_digest)

        try:
            out = await asyncio.to_thread(decide)
        except ConnectionError:
            error = "sync:offline"
        except sync_engine.SyncError as err:
            error = _why(str(err))
        except Exception as err:  # noqa: BLE001 - told as not written, in the user's words
            log.warning("approving a synced record failed: %s", err)
            error = "sync:not_written"
        else:
            return [{"id": item_id, "ok": True, "after": {"status": str(out.get("status") or "")}}]
        _refile(scope, item_id)  # the hold keeps waiting: so does a card for it
        return [{"id": item_id, "ok": False, "error": error}]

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
        except Exception as err:  # noqa: BLE001 - the hold keeps waiting, and so does a card
            log.info("a synced record's card was turned down, but %s", err)
            _refile(scope, item_id)

    return on_reject


async def file_card(scope: str, item_id: str, chat_ref: dict[str, Any] | None = None) -> bool:
    """Put the card of the hold of *item_id* in front of the user, in the
    direct chat they asked from (*chat_ref*, offered to the gate) or else
    theirs, unless it is no longer waiting or its card is still live. Ends the
    card of an earlier version of the same item."""
    record = sync_approvals.entry(scope, item_id)
    if record is None or record.get("status") != sync_approvals.PENDING:
        return False
    shown_digest = str(record.get("digest") or "")
    key = (scope, item_id)
    with _lock:
        old = _cards.get(key)
        if old is not None and old[0] == shown_digest and (old[1] is None or _live(old[1])):
            return False
        # Claimed before anything is awaited: a filing at the same moment (the
        # start's, and the hold's own) sees it and sends nothing.
        _cards[key] = (shown_digest, None, chat_ref)
    try:
        if old is not None and old[1] is not None:
            _forget(old[1])
            await change_gate.settle(old[1], "failed", "sync:moved_on")
        device = _device_name(str(record.get("device") or ""))
        actor = {"kind": "sync", "pane_id": "", "pane_name": device, "workspace": ""}
        target, attach = _target(scope, item_id, record, await _card_chat(actor, chat_ref))
        # A direct-chat-only kind: the gate takes chat_ref only when it is a
        # direct chat, else the user's own, and never a group.
        decision = await change_gate.authorize(
            actor, KIND, f"{scope} {target['label']}", [target], apply=_apply_for(scope, item_id, shown_digest),
            on_reject=_reject_for(scope, item_id, shown_digest), chat_ref=chat_ref,
        )
    except BaseException:
        # A claim left behind would keep the item from ever getting a card.
        with _lock:
            if _cards.get(key) == (shown_digest, None, chat_ref):
                del _cards[key]
        raise
    with _lock:
        claimed = _cards.get(key) == (shown_digest, None, chat_ref)
        if claimed and decision.decision == "request":
            _cards[key] = (shown_digest, decision.request_id, chat_ref)
        elif claimed:
            del _cards[key]
    if decision.decision != "request":
        log.warning("a synced record's card was not filed: %s", decision.reason)
        return False
    if not claimed:
        # Decided, dropped or replaced while this card was being filed.
        await change_gate.settle(decision.request_id, "failed", "sync:moved_on")
        return False
    if attach is not None:
        _attachments[decision.request_id] = attach  # sent once the card is in its chat
    return True


def _reset_for_test() -> None:
    global _loop
    _loop = None
    with _lock:
        _cards.clear()
    _attachments.clear()
    _attached_to.clear()
    _tasks.clear()
    if _on_change in sync_approvals.listeners:
        sync_approvals.listeners.remove(_on_change)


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
    return card_text({"kind": KIND, "items": [target]}, lang), attach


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
        return _why(str(err)).split(":", 1)[1]
    except Exception as err:  # noqa: BLE001 - told as not written, in the user's words
        log.warning("deciding a synced record failed: %s", err)
        return "not_written"
    if not approve:
        return "rejected"
    return "deferred" if isinstance(out, dict) and out.get("status") == sync_approvals.APPROVED else "applied"
