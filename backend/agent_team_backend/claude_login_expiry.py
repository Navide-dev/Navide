"""Tell the user before a claude login reaches its hard limit.

Claude Code records when a login can no longer be renewed
(``refreshTokenExpiresAt``, 30 days after the sign-in unless the server says
otherwise). Renewals never move it, so the only fix is a new sign-in — and
until now the first sign of it was a pane printing "Login reached its time
limit". This reads that timestamp locally, for every claude account, and
tells the user once at 7 days left and once more at 2, in the window and the
main bot's chats, with a way to sign in again (identity_notice).

Only the timestamp is taken from a credential; nothing is written, copied,
logged or sent. Runs in the packaged app only, so a dev or test backend never
reads the user's real logins on its own (``NAVIDE_LOGIN_EXPIRY=1`` opts one in).
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import sys
import time
from typing import Any

log = logging.getLogger(__name__)

#: Days left at which a login's end is told; each smaller one is told again.
REMIND_DAYS = (7, 2)
DAY_MS = 86_400_000.0
#: identity_notice looks every minute; a login's end moves by days.
CHECK_EVERY_S = 30 * 60.0

_last_check: float | None = None


def enabled() -> bool:
    return bool(getattr(sys, "frozen", False)) or os.environ.get("NAVIDE_LOGIN_EXPIRY") == "1"


def notice_subject(slot_id: str) -> str:
    """Its own notice per account, apart from the "needs sign-in" one a pane
    or the quota poll raises, so neither clears the other."""
    return f"claude:{slot_id}:expiry"


def expiry_stage(ends_at_ms: float | None, now_ms: float) -> tuple[str, int] | None:
    """``(stage, days left)`` when a login ends within a reminder window, the
    stage being the smallest window it is inside; None when it is further
    off, already past, or its end is unknown."""
    if ends_at_ms is None or not math.isfinite(ends_at_ms):
        return None
    left = ends_at_ms - now_ms
    if left <= 0:
        return None
    inside = [w for w in REMIND_DAYS if left <= w * DAY_MS]
    if not inside:
        return None
    return str(min(inside)), max(1, math.ceil(left / DAY_MS))


def login_ends(vault: Any, store: Any) -> dict[str, tuple[str, float | None]]:
    """``{profile id: (name, end ms or None)}`` for every claude account that
    holds a usable login, read from its one login (``read_claude_login``:
    ``~/.claude`` for the home owner, its own config dir for any other).
    Blocking (Keychain reads)."""
    from . import api_key_accounts
    from .credential_vault import DEFAULT_SLOT_ID, claude_login_ends_at, claude_login_usable

    doc = store.list()
    accounts = [(DEFAULT_SLOT_ID, "Default")] + [
        (str(p["id"]), str(p.get("name") or p["id"]))
        for p in doc.get("profiles", [])
        if p.get("agentKey") == "claude" and not api_key_accounts.is_api_key(p)
    ]
    found: dict[str, tuple[str, float | None]] = {}
    for slot_id, name in accounts:
        try:
            # strict: a Keychain read that failed is not a sign-out, which would
            # clear the reminder and tell it again at the next look.
            secret = vault.read_claude_login(slot_id, strict=True).secret
        except Exception as err:  # noqa: BLE001 — one account must not stop the rest
            log.warning("claude login end of %s unreadable: %s", slot_id, type(err).__name__)
            continue
        found[slot_id] = (name, claude_login_ends_at(secret) if claude_login_usable(secret) else None)
    return found


async def check(*, now_ms: float | None = None, force: bool = False) -> None:
    """Tell what changed since the last look; at most every CHECK_EVERY_S
    unless ``force``. Never raises."""
    global _last_check
    if not enabled() and not force:
        return
    mono = time.monotonic()
    if not force and _last_check is not None and mono - _last_check < CHECK_EVERY_S:
        return
    _last_check = mono
    from . import app, identity_notice

    try:
        ends = await asyncio.to_thread(login_ends, app.credential_vault, app.cli_profiles_store)
    except Exception as err:  # noqa: BLE001
        log.warning("claude login ends could not be read: %s", type(err).__name__)
        return
    now = time.time() * 1000 if now_ms is None else now_ms
    for slot_id, (name, end) in ends.items():
        stage = expiry_stage(end, now)
        try:
            if stage is None:
                await identity_notice.report("cli", notice_subject(slot_id), identity_notice.OK)
            else:
                await identity_notice.report(
                    "cli", notice_subject(slot_id), identity_notice.EXPIRING, name,
                    days=stage[1], stage=stage[0], ends_at=end,
                )
        except Exception as err:  # noqa: BLE001
            log.warning("claude login end notice for %s failed: %s", slot_id, err)


def recheck() -> None:
    """A sign-in just landed: look again now rather than at the next half
    hour, so a renewed login's reminder clears at once. Never raises."""
    global _last_check
    _last_check = None
    try:
        task = asyncio.get_running_loop().create_task(check())
    except RuntimeError:
        return
    _RECHECKS.add(task)
    task.add_done_callback(_RECHECKS.discard)


_RECHECKS: set[asyncio.Task] = set()


def _reset_for_tests() -> None:
    global _last_check
    _last_check = None
