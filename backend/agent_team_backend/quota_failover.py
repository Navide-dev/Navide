"""Quota-exhaustion account failover: the backend authority.

Plan: .agent-team/plans/quota-exhaustion-auto-switch_7b3e91.html (Phase B/E).

The renderer only *reports* what it saw and *asks* for a switch; everything
that decides whether credentials move lives here:

- ``policy`` — persisted ``off`` / ``notify`` / ``auto`` (default ``notify``).
  ``automatic: true`` on a request is a provenance mark, never an authority.
- ``incidents`` — one exhaustion event per ``(agentKey, authScope,
  outgoingSlotId, epoch)``. Every pane and window that reports the same
  exhaustion lands in the same incident, so a multi-window app switches once.
- ``candidates`` — a pure ranking over the per-account usage snapshots.
- ``budget`` — automatic swaps that actually moved credentials, persisted in
  ``navide.db`` so a backend restart does not reset the 10-minute spacing.
  There is no ceiling on how many automatic swaps a window may hold: when the
  account a run switched onto runs out too, the run goes on to the next one
  with quota, and stops only when none has any. An account that ran out is not
  gone back to on a reading from before that (``_spent_since``), which is what
  keeps two accounts from bouncing; a run the spacing holds back goes on by
  itself once it has passed. Manual switches keep their own, separate 60-second rule in
  ``ws_handlers.cli_profiles_set_default``.
- ``transactions`` — a switch in flight. Hot vendors commit directly under the
  agent's ``switch_lock``; restart vendors go through prepare → ack → commit,
  and a busy pane parks the transaction in ``waiting-safe`` rather than
  cancelling it; where each account runs in its own config dir, a pane that
  is not free, or has not answered, stays behind instead and follows on its
  own (``_hold``). A target found spent before the
  credentials moved, or that could not be switched to, gives way to the next
  one, each once a run; any other failure ends the
  incident's automatic run (``notify-stopped``).

Everything about *how* a vendor switches — hot or restart, which credential
pool it shares, whether a restarted pane can resume — is read from the
vendor's ``VendorSpec.account_switch`` declaration (owned by the vendor
files). A vendor that declares nothing is unsupported here and only ever gets
a notification; it never inherits another vendor's behaviour.

Runtime seams are reached the way ``ws_handlers`` reaches them (``from .
import app`` at call time), so the same monkeypatching the profile tests use
drives this module with a temporary vault and database.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
import math
import re
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from .db import Database

log = logging.getLogger(__name__)

_COMPONENT = "quota_failover"
_POLICY_KV_KEY = "quota_failover.policy"
# Per agent: the spent account a stopped run waits for and when it resets, so
# the wait outlives a restart (the incident itself does not).
_RESET_WAITS_KV_KEY = "quota_failover.reset_waits"
# Per agent: the key the last takeover chose (QuotaFailoverStore.key_takeover).
_KEY_TAKEOVERS_KV_KEY = "quota_failover.key_takeovers"

POLICY_MODES = ("off", "notify", "auto")
DEFAULT_POLICY_MODE = "notify"

# Automatic swaps only. Persisted; a no-op or a refused switch never counts.
AUTO_MIN_GAP_S = 600.0

# How long a window has to answer a prepare (ready / busy / cannot) before the
# transaction is cancelled for an unresponsive owner.
PREPARE_ACK_DEADLINE_S = 30.0
# An automatic switch cancelled that way is tried again by itself this long
# after, twice as long each time up to PREPARE_AGAIN_MAX_S.
PREPARE_AGAIN_S = 60.0
PREPARE_AGAIN_MAX_S = 600.0
# Ceiling on waiting for busy panes to reach a safe point. Waiting costs no
# budget and never retries on a timer; when this passes the run stops and the
# user is told why.
WAIT_SAFE_MAX_S = 30 * 60.0
# After a commit: how long the incident waits for evidence that the target
# account actually works before it says "switched, quota unconfirmed".
SETTLE_TIMEOUT_S = 120.0
# A pane the commit found working (it started a turn after its ack): how often
# the backend looks again before asking its window once more.
BUSY_RECHECK_S = 15.0
BUSY_AT_COMMIT = "busy-at-commit"
# No account can be used on what is known: how long the run waits for the quota
# reading it asks for before it stops (each account is read by a CLI in turn).
REREAD_WAIT_S = 90.0
# The same before it pays for an API key: one read may take 180 s.
REREAD_BEFORE_KEY_S = 240.0
# How long a report of running out counts with no reset known: the usual quota
# window. From then on the account is tried when no other can be used.
RAN_OUT_NO_RESET_S = 5 * 3600.0
# A pane parked on a prompt (a permission box or a question) does not stop an
# automatic restart switch any more (12-20 five-hour stall; design B decided
# by the CEO (Navide指揮) under the user's authority (12-20 12:24): one such
# pane had held 32 others on a spent account for five hours). It stays on its account, the others move, and once it is
# free it alone follows the account the pool is on by then. Only where every
# account runs in its own config dir (config_dir_switch): elsewhere the switch
# moves the one shared credential and no pane can stay behind, so the old rule
# (the run stops) still holds there. A switch the user asked for leaves it
# behind too (Navide指揮, 12-26: no one pane cancels a switch); its prompt is
# never answered for them.
DEFERRED_REASON = "permission-pending"
# A newer conversation goes on without the pane (it was copied to another
# login): a restart would resume the old one. Stays behind the same way, on a
# switch the user asked for too.
DRIFTED_REASON = "session-drifted"
# What else is wrong with one Claude pane alone (text typed and not sent, a CLI
# that ended, nothing to resume, an answer without the proof a restart needs):
# it stays behind the same way.
LEFT_REASONS = frozenset({
    "input-pending", "refused", "no-session", "not-resumable", "resume-data-missing", "idle-unverified", "resume-unknown",
})
# Answers that mean the held pane is still not free: it keeps waiting.
DEFERRED_WAITING = frozenset({
    DEFERRED_REASON, DRIFTED_REASON, "busy", "input-pending", "background-work", "resume-unknown",
})
# Answers that hold back only the pane that gave them on an automatic switch
# (_may_defer), as a prompt does: a running turn, typed text or background work a
# restart would lose, no answer, and a pane that cannot be brought back.
HOLD_REASONS = DEFERRED_WAITING | LEFT_REASONS | {"no-answer"}
# At work: a switch that may not leave the pane behind waits for it.
BUSY_REASONS = frozenset({"busy", "background-work"})
# Held this long without an answer, the pane counts as stopped: it is logged
# and named in reminders on the stopped-run clock (STUCK_*) from then on. It
# still follows if it is answered later, until STUCK_EXPIRE_S.
DEFERRED_WAIT_S = 15 * 60.0
# An open incident that stopped (notify-stopped) waits for someone to act on
# it; nobody may be watching the window. The user is reminded this long after
# it stopped and again every STUCK_REMIND_EVERY_S, and the incident expires
# STUCK_EXPIRE_S after it stopped (or when the exhausted window resets, if
# that is sooner) so the next exhaustion opens a fresh, automatic run.
STUCK_REMIND_S = 15 * 60.0
STUCK_REMIND_EVERY_S = 2 * 3600.0
STUCK_EXPIRE_S = 6 * 3600.0
# Under the "notify" policy a spent account is told once and reminded of at the
# same intervals SPENT_REMINDERS_MAX times; its incident does not expire.
SPENT_REMIND_FOR_S = 6 * 3600.0
SPENT_REMINDERS_MAX = 3
# A chat hears of spent accounts and stopped runs once in this time at most;
# what comes sooner is told together when it is over.
SPENT_NOTICE_GAP_S = 10 * 60.0
# A notice that did not go is tried again after the same time, this often.
SPENT_RETRIES_MAX = 3
# A spent account stays told until it is read with headroom or its reset comes;
# with no reset known, for this long.
SPENT_TOLD_FOR_S = 24 * 3600.0
# Stop reasons with nothing to remind about: the user caused them, or the
# panes moved to another account. The incident still expires.
USER_STOP_REASONS = frozenset({
    "user-cancelled", "manual-switch", "manual-request", "api-key-takeover", "folder-login-takeover",
})
# Stops that only mean "no account had quota at that moment" (or the swap
# spacing had not passed): a later fresh-headroom reading of another account
# takes the run up again (QuotaFailoverService._rearm_recovered).
REARM_REASONS = frozenset({"no-candidate", "chained-exhaustion", "auto_budget_exhausted"})
# A pane resumed onto a new account repaints the previous account's limit
# message. Inside this window after the pool switched, limit text that would
# chain the run is believed only when the account's own reading says spent.
CLI_TEXT_REPAINT_GRACE_S = 180.0
# A run waiting for the first spent account to reset looks again this long
# after the reset it read, so the vendor's own clock has surely passed it.
RESET_GRACE_S = 60.0
# A run that stopped because a login was not known to be out (so the API key was
# not used) looks at the accounts again this often.
LOOK_AGAIN_S = 60.0
# After this long with a login that cannot be read (a locked keychain), it looks
# only this often: each look reads the keychain, and the system may ask each time.
LOOK_UNREAD_AFTER_S = 3 * 60.0
LOOK_UNREAD_S = 10 * 60.0
# Panes that start together (an app restart reopens dozens) share one ranking
# this long. Long enough for one batch; short, because a login that can be read
# again, or an account added, sends no event that would drop it.
START_RANKING_S = 10.0
# A stored sign-in that could not be read is read once more after this long.
SLOT_REREAD_S = 1.0

# Told about every switch that moved credentials (plan agent-0-2-42_3f728e P3):
# channels writes it to account_switch_log and posts the chat notice. A notice
# only: each listener runs on its own task, after the commit, and can neither
# hold nor fail the switch.
_commit_listeners: list[Callable[[dict[str, Any]], Any]] = []


def add_commit_listener(listener: Callable[[dict[str, Any]], Any]) -> Callable[[], None]:
    """Call ``listener(event)`` (a coroutine function) after each committed
    switch; returns the function that removes it."""
    _commit_listeners.append(listener)

    def remove() -> None:
        if listener in _commit_listeners:
            _commit_listeners.remove(listener)

    return remove


# Told when a stopped incident is still open past its reminder time, and once
# more when it expires (``final``). A notice only, like the commit listeners.
_stuck_listeners: list[Callable[[dict[str, Any]], Any]] = []


def add_stuck_listener(listener: Callable[[dict[str, Any]], Any]) -> Callable[[], None]:
    """Call ``listener(event)`` (a coroutine function) for each reminder about
    a stopped incident; returns the function that removes it."""
    _stuck_listeners.append(listener)

    def remove() -> None:
        if listener in _stuck_listeners:
            _stuck_listeners.remove(listener)

    return remove


# Told when a manual switch starts waiting for the user to accept a new
# conversation (state "awaiting-confirmation"), and once more when it stops
# waiting, whoever answered (the event's state is then the one it moved to).
# channels asks the same question in the bound chats. A notice only.
_confirmation_listeners: list[Callable[[dict[str, Any]], Any]] = []


def add_confirmation_listener(listener: Callable[[dict[str, Any]], Any]) -> Callable[[], None]:
    """Call ``listener(event)`` (a coroutine function) when a switch starts or
    stops waiting for its new conversation; returns the function that removes it."""
    _confirmation_listeners.append(listener)

    def remove() -> None:
        if listener in _confirmation_listeners:
            _confirmation_listeners.remove(listener)

    return remove


def _poll_report_done(task: asyncio.Task[Any]) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.warning("quota_failover: opening an incident from the usage poll failed: %s", task.exception())


def _rearm_done(task: asyncio.Task[Any]) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.warning("quota_failover: re-arming a stopped run failed: %s", task.exception())


def _accounts_told_done(task: asyncio.Task[Any]) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.warning("quota_failover: accounts refresh failed (%s)", type(task.exception()).__name__)


def _listener_done(task: asyncio.Task[Any]) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.error("quota_failover: a commit listener failed", exc_info=task.exception())
# A reading older than this is no longer "fresh" headroom.
FRESH_READING_MAX_AGE_S = 30 * 60.0
# Closed incidents (and their transactions) stay in ``state()`` this long, and
# at most this many, so a window that missed the closing broadcast still sees
# the final state/reason and has the slot ids a manual switch-back needs.
RECENT_RETENTION_S = 24 * 3600.0
RECENT_MAX = 20
#: Limit text that a resumed conversation only drew again (_cli_text_repaint_reason).
REPAINT_REASONS = frozenset({"cli-text-switch-grace", "cli-text-pane-repaint"})
# A reading stamped further into the future than this cannot be trusted as
# fresh (clock skew between the provider and this machine is tolerated).
FUTURE_STAMP_TOLERANCE_S = 5 * 60.0

# The only exhaustion signal the backend acts on. Rate limits, network errors,
# login expiry, a full context window or a payment problem are different
# things and are refused rather than folded in — but named back, so the
# renderer can show the right notice and nothing retries by itself.
TRUSTED_SIGNAL = "quota-exhausted"
NON_QUOTA_SIGNALS = ("rate-limited", "auth-expired", "payment", "network", "context-full")
# usage-window: the backend's own per-account snapshot shows the slot at 100 %.
# cli-text: the quoted text matches the vendor's declared exhaustion patterns.
# structured: the pane's OWN recorded turn end (app._pane_activity, written
# by the vendor's log reader) carries a stop reason matching those patterns —
# the renderer only points at the pane; it cannot supply the reason.
REPORT_SOURCES = ("cli-text", "usage-window", "structured")
# A structured report must name a turn end the backend recorded within this
# long of the report's own timestamp.
STRUCTURED_MATCH_WINDOW_S = 10 * 60.0

# Mirrors each renderer vendor's quotaSemantics; a contract test pins parity.
# Undeclared vendors may veto a known spent window, but cannot prove headroom.
QUOTA_SEMANTICS = {
    "claude": {"hard": ("session", "weekly"), "required": ("session", "weekly"), "scoped": ("weekly-model",)},
    "codex": {"hard": ("session", "weekly"), "required": ("session",)},
    "grok": {"hard": ("monthly",), "required": ("monthly",)},
    "copilot": {"hard": ("monthly",), "required": ("monthly",)},
    "pi": {"hard": ("credits",), "required": ("credits",)},
    "cursor": {"hard": ("cycle",), "required": ("cycle",), "alternate": ("on-demand",)},
    "kilo": {"hard": ("credits", "period"), "required": ()},
    "qwen": {"hard": ("session", "weekly", "monthly"), "required": ("session",)},
    "kimi": {"hard": ("weekly", "session"), "required": ("weekly",)},
}
EXHAUSTED_USED_PCT = 100.0
# A pane can be told its limit is reached while the reading still says 99 %.
# At or above this a window may be the one that ran out; below it, it is back.
# Only calls off a switch still waiting (Incident.spent_window_back): when one
# starts, and which account it goes to, never read this.
NEAR_SPENT_PCT = 90.0

INCIDENT_STATES = (
    "detected", "waiting-safe", "switching", "settling", "ready", "notify-stopped",
)
TRANSACTION_STATES = (
    "awaiting-confirmation", "preparing", "waiting-safe", "swapping", "committed",
    "cancelled", "failed", "partial",
)
OPEN_TRANSACTION_STATES = frozenset({"awaiting-confirmation", "preparing", "waiting-safe"})

DEFAULT_SLOT_ID = "__default__"

#: Agents whose switch moves no credential (plan fb667e, scheme A): each
#: account keeps one login in its own config dir, and the switch only changes
#: the default its following panes restart on (claude_switch_dirs).
CONFIG_DIR_SWITCH_AGENTS = frozenset({"claude"})


def config_dir_switch(agent_key: str) -> bool:
    """Whether ``agent_key``'s switch moves no credential: the agents above,
    and codex / kimi once each account has its own config home
    (``account_homes``)."""
    if agent_key in CONFIG_DIR_SWITCH_AGENTS:
        return True
    from . import account_homes, app

    vault = getattr(app, "credential_vault", None)
    return vault is not None and account_homes.config_dir_switch(vault, agent_key)


class FailoverRefused(Exception):
    """A request the authority declines. ``code`` is the WS error code."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def _now_iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(
        time.time() if ts is None else ts, tz=timezone.utc
    ).isoformat().replace("+00:00", "Z")


def _held_end(reason: str | None) -> str:
    """How a held pane's wait ended, for its final notice: never answered,
    its background work or its turn still going, no account it could move to,
    or the move itself was refused."""
    if reason in (f"pane-{DEFERRED_REASON}", "pane-input-pending"):
        return "unanswered"
    if reason == "pane-background-work":
        return "background"
    if reason in ("pane-busy", "pane-no-answer", "pane-resume-unknown"):
        return "busy"
    if reason == "no-candidate":
        return "no-account"
    return "failed"


def _parse_iso(raw: object) -> float | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


# ── Vendor capability ─────────────────────────────────────────────────────────

def capability(agent_key: str) -> dict[str, Any]:
    """What the vendor declares about switching accounts, JSON-safe.

    Reads ``VendorSpec.account_switch`` (an ``AccountSwitchSpec``: auth_scope,
    method, evidence, resume, scopes, todo …) through the registry's
    ``account_capability`` when the registry exports one, else straight off the
    spec. A vendor without the declaration is reported as unsupported — the
    legacy ``HOT_SWAP_AGENTS`` set is honoured only for the claude hot path
    that already ships, so no vendor silently gains a behaviour it never
    declared."""
    from .cli_vendors import registry

    spec = registry.vendor(agent_key)
    out: dict[str, Any] = {
        "agentKey": agent_key,
        "supported": False,
        "switchMode": "unsupported",
        "authScope": agent_key,
        "evidence": None,
        "resume": "native" if (spec is not None and spec.supports_session_resume) else "none",
        "scopes": [],
        "platforms": [],
        "verifiedVersion": "",
        # Whether the vendor can say WHICH account a credential belongs to.
        # Without it a switch cannot be verified to have landed on a different
        # account, so automatic switching is not offered and no reading is
        # ever presented as "quota confirmed" for it.
        "hasIdentity": bool(spec is not None and (spec.identity_from_secret is not None or agent_key == "claude")),
        "hasSlots": bool(spec is not None and spec.slot_file),
        "todo": "",
    }
    if spec is None:
        out["todo"] = "unknown vendor"
        return out
    # Whether this vendor's sign-in pane gets its own credential store. The
    # vault owns the rule (claude/grok are special cases); the UI must read
    # this field, never guess from login_home_env.
    out["loginIsolation"] = "isolated" if _login_isolated(agent_key) else "global"
    declared: Any = None
    getter = getattr(registry, "account_capability", None)
    if callable(getter):
        try:
            declared = getter(agent_key)
        except Exception:  # noqa: BLE001 — a broken declaration reads as none
            declared = None
    if isinstance(declared, dict):
        method = str(declared.get("method") or "")
        out.update({
            "supported": bool(declared.get("supported", method in ("hot", "restart", "manual"))),
            "switchMode": method if declared.get("supported", True) and method else "unsupported",
            "authScope": str(declared.get("authScope") or agent_key),
            "evidence": declared.get("evidence"),
            "resume": str(declared.get("resume") or out["resume"]),
            "scopes": list(declared.get("scopes") or ()),
            "platforms": list(declared.get("platforms") or ()),
            "verifiedVersion": str(declared.get("verifiedVersion") or ""),
            "hasIdentity": bool(declared.get("hasIdentity", True)),
            "todo": str(declared.get("todo") or ""),
        })
        return out
    switch = getattr(spec, "account_switch", None)
    if switch is not None:
        method = str(getattr(switch, "method", "") or "")
        out.update({
            "supported": method in ("hot", "restart", "manual"),
            "switchMode": method or "unsupported",
            "authScope": str(getattr(switch, "auth_scope", "") or agent_key),
            "evidence": getattr(switch, "evidence", None),
            "resume": str(getattr(switch, "resume", "") or out["resume"]),
            "scopes": list(getattr(switch, "scopes", ()) or ()),
            "platforms": list(getattr(switch, "platforms", ()) or ()),
            "verifiedVersion": str(getattr(switch, "verified_version", "") or ""),
            "todo": str(getattr(switch, "todo", "") or ""),
        })
        return out
    # No declaration yet. Only the hot path that already ships is known.
    if spec.slot_file and agent_key == "claude":
        out.update({"supported": True, "switchMode": "hot", "evidence": "live"})
    elif spec.slot_file:
        out["todo"] = "account_switch not declared; the live-pane gate remains manual"
    else:
        out["todo"] = "no credential slot layout declared"
    return out


def _login_isolated(agent_key: str, vault: Any = None) -> bool:
    try:
        if vault is None:
            from . import app

            vault = app.credential_vault
        isolated = getattr(vault, "_login_isolated", None)
        if callable(isolated):
            return bool(isolated(agent_key))
    except Exception:  # noqa: BLE001
        pass
    from .cli_vendors import registry

    spec = registry.vendor(agent_key)
    return agent_key in ("claude", "grok") or bool(spec is not None and spec.login_home_env is not None)


def capabilities() -> dict[str, dict[str, Any]]:
    from .cli_vendors.registry import VENDORS

    return {key: capability(key) for key in VENDORS}


def profile_scope(agent_key: str, profile: dict[str, Any] | None) -> str | None:
    """The provider scope of a profile's credentials, as the vault wants it
    (``profiles_store.profile_scope``); None for whole-file vendors."""
    from . import profiles_store

    fn = getattr(profiles_store, "profile_scope", None)
    if callable(fn):
        return fn(profile, agent_key)
    stored = (profile or {}).get("scope")
    return str(stored) if stored else None


def auth_scope_for(agent_key: str, profile: dict[str, Any] | None) -> str:
    """The credential pool a profile of ``agent_key`` lives in — derived here
    from the vendor declaration and the profile record, never taken from a
    client. A compound-file vendor's profile bound to one provider scopes to
    ``<vendorScope>:<provider>`` (``cli_vendors.base.auth_scope_for``)."""
    return auth_scope_for_scope(agent_key, profile_scope(agent_key, profile))


def auth_scope_for_scope(agent_key: str, scope: str | None) -> str:
    from .cli_vendors import base, registry

    spec = registry.vendor(agent_key)
    fn = getattr(base, "auth_scope_for", None)
    if spec is not None and callable(fn):
        resolved = fn(spec, scope)
        if resolved:
            return str(resolved)
    pool = capability(agent_key)["authScope"]
    return f"{pool}:{scope}" if scope else pool


def credential_env_vars(agent_key: str) -> tuple[str, ...]:
    """Environment variables through which this CLI takes a credential that
    outranks the file / Keychain the vault swaps: the
    ``account_switch.credential_env_vars`` the adapter names."""
    from .cli_vendors import registry

    spec = registry.vendor(agent_key)
    if spec is None:
        return ()
    switch = getattr(spec, "account_switch", None)
    names = getattr(switch, "credential_env_vars", ()) or ()
    return tuple(dict.fromkeys(n for n in names if n))


def pane_auth_scope(
    agent_key: str, profile: dict[str, Any] | None, *,
    env: dict[str, str] | None = None, env_remove: list[str] | tuple[str, ...] = (),
    account_dir: bool = False,
) -> dict[str, Any]:
    """Launch provenance recorded on a pane's terminal metadata at spawn:
    which profile it started on, that profile's provider scope, the
    credential pool those resolve to, and where the CLI actually takes its
    credential from — ``vault`` (the file / Keychain a switch swaps),
    ``env-override`` (a credential variable the CLI ranks above the file
    reached the pane) or ``account-dir`` (a claude account's own config dir,
    whose login the CLI keeps itself). Only the variable's *name* is
    recorded, never a value.
    A pane not on ``vault`` does not change account when the vault swaps, so
    the transaction must not count it as switched — nor let auto pretend it
    did. The transaction reads only this record — never the default profile of
    the moment, which may have moved on."""
    source = "vault"
    overriding: list[str] = []
    scope = profile_scope(agent_key, profile)
    removed = set(env_remove or ())
    env_names = [name for name in (env or {}) if name not in removed]
    preflight = switch_preflight(agent_key, env_names=env_names, scope=scope)
    if account_dir:
        source = "account-dir"
    else:
        for name in credential_env_vars(agent_key):
            if name in env_names:
                overriding.append(name)
        for name in preflight.get("shadowedBy") or ():
            if name not in overriding:
                overriding.append(name)
        if overriding:
            source = "env-override"
    return {
        "profileId": str((profile or {}).get("id") or DEFAULT_SLOT_ID),
        "scope": scope,
        "authScope": auth_scope_for(agent_key, profile),
        "credentialSource": source,
        "credentialEnv": overriding,
        # The vendor's own verdict on whether the vault's swap reaches the
        # credential this pane uses (cli_vendors.base.switch_preflight).
        "preflight": preflight,
    }


def switch_preflight(
    agent_key: str, *, env_names: list[str] | tuple[str, ...] = (), scope: str | None = None,
) -> dict[str, Any]:
    """``cli_vendors.base.switch_preflight`` when the tree has it, else a
    best-effort answer from the capability record. Secret-free: names only."""
    from .cli_vendors import base, registry

    spec = registry.vendor(agent_key)
    fn = getattr(base, "switch_preflight", None)
    if spec is not None and callable(fn):
        try:
            return dict(fn(spec, env_names=env_names, scope=scope))
        except Exception:  # noqa: BLE001 — a broken declaration reads as unsupported
            pass
    cap = capability(agent_key)
    if not cap["supported"]:
        return {"ok": False, "reason": "unsupported", "authScope": None,
                "method": None, "shadowedBy": []}
    return {"ok": True, "reason": None, "authScope": auth_scope_for_scope(agent_key, scope),
            "method": cap["switchMode"], "shadowedBy": []}


def scope_matches(incident_scope: str, transaction_scope: str) -> bool:
    """An incident filed on the vendor-level pool (a default-slot pane of a
    compound-file vendor has no provider of its own) belongs to a transaction
    that resolves the pool to one provider; two provider-bound scopes must be
    the same one."""
    return incident_scope == transaction_scope or transaction_scope.startswith(incident_scope + ":")


def scope_members(auth_scope: str) -> list[str]:
    """Every vendor whose declared pool is ``auth_scope`` (or the vendor part
    of a provider-bound scope). Panes of all of them run on the credentials a
    switch of that pool moves."""
    base = auth_scope.split(":", 1)[0]
    return [key for key, cap in capabilities().items() if cap["authScope"] in (auth_scope, base)]


def _whole_account_limit(agent_key: str, text: str) -> bool:
    """Whether a CLI's error says the account's own quota ran out, not one
    model's: that one leaves the rest of the account usable."""
    if not any(p.search(text) for p in quota_text_patterns(agent_key)):
        return False
    notice = re.split(r"\bresets\b", " ".join(text.split()), maxsplit=1, flags=re.I)[0]
    model = re.search(r"\(([^)]+)\)", notice)
    if model is not None and model.group(1).strip().casefold() != "all models":
        return False
    named = re.search(r"hit your (.*?)limit", re.sub(r"\([^)]*\)", " ", notice), re.I)
    return named is not None and set(named.group(1).casefold().split()) <= {
        "usage", "session", "weekly", "monthly", "5-hour"}


def quota_text_patterns(agent_key: str) -> list[re.Pattern[str]]:
    """The vendor's declared exhaustion text detectors, compiled. A vendor
    that declares none makes a ``cli-text`` report untrusted: the words
    "quota exhausted" in a payload are not evidence by themselves."""
    from .cli_vendors import registry

    spec = registry.vendor(agent_key)
    raw = getattr(spec, "quota_exhausted_patterns", None) if spec is not None else None
    out: list[re.Pattern[str]] = []
    for item in raw or ():
        try:
            out.append(item if isinstance(item, re.Pattern) else re.compile(str(item), re.I))
        except re.error:
            continue
    return out


# ── Vault helpers shared with the manual route ────────────────────────────────

def login_pending(vault: Any, agent_key: str, slot_id: str) -> bool:
    """``vault.login_pending`` (an isolated login home that still exists, or
    a non-isolated sign-in whose pre-login snapshot is parked); a vault
    without it is read by the login home alone."""
    pending = getattr(vault, "login_pending", None)
    if callable(pending):
        return bool(pending(agent_key, slot_id))
    try:
        return bool(vault.login_home_path(agent_key, slot_id).is_dir())
    except Exception:  # noqa: BLE001
        return False


def scope_of(agent_key: str, profile: dict[str, Any] | None) -> str | None:
    return profile_scope(agent_key, profile)


def scope_kwargs(fn: Any, agent_key: str, profile: dict[str, Any] | None) -> dict[str, Any]:
    """``{"scope": …}`` for a vault call about a per-provider vendor's
    profile — only when the method takes ``scope`` and the profile has one."""
    try:
        if "scope" not in inspect.signature(fn).parameters:
            return {}
    except (TypeError, ValueError):
        return {}
    scope = profile_scope(agent_key, profile)
    return {"scope": scope} if scope else {}


def secrets_equal(a: str | None, b: str | None) -> bool:
    """Two credential payloads for the same account. Compared as data when
    both are JSON (the vault may re-serialise what it merges)."""
    if a is None or b is None:
        return a is b
    try:
        import json

        return json.loads(a) == json.loads(b)
    except (TypeError, ValueError):
        return a == b


def _jwt_claims(token: object) -> dict[str, Any]:
    """The payload of a JWT, unverified — comparison of two claim sets the
    same source produced, never a trust decision."""
    import base64
    import json

    if not isinstance(token, str) or token.count(".") < 2:
        return {}
    payload = token.split(".")[1]
    try:
        decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, UnicodeDecodeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def claude_account_identity(account: dict[str, Any]) -> dict[str, str | None]:
    """``{"id", "email"}`` of a claude ``oauthAccount`` record."""
    uuid_ = str(account.get("accountUuid") or "").strip()
    org = str(account.get("organizationUuid") or "").strip()
    email = str(account.get("emailAddress") or "").strip().lower()
    return {"id": f"{uuid_}|{org}" if uuid_ else None, "email": email or None}


def same_account(a: dict[str, str | None], b: dict[str, str | None]) -> bool:
    """Whether two ``account_identity`` results name one account: by the
    stable id when both carry one (one email can hold a personal and a team
    account), else by email. Nothing comparable is not a match."""
    if a.get("id") and b.get("id"):
        return a["id"] == b["id"]
    if a.get("email") and b.get("email"):
        return a["email"] == b["email"]
    return False


def account_identity(
    vault: Any, agent_key: str, slot_id: str | None, scope: str | None, *, creds: Any = None,
) -> dict[str, str | None]:
    """``{"id", "email"}`` for the live credential (``slot_id`` None) or a
    slot's, from the vendor's own stored fields — no network:

    * claude: ``oauthAccount.accountUuid`` + ``organizationUuid`` (the account
      record the vault keeps beside the secret) and ``emailAddress``;
    * codex: auth.json ``tokens.account_id`` (a team and a personal login
      share one email but not this), else the id_token's
      ``https://api.openai.com/auth`` ``chatgpt_account_id`` claim; the email
      from the id_token;
    * every other vendor: the vault's display identity (email only).
    Whatever cannot be read is None; the caller then falls back a level."""
    kw = {"scope": scope} if scope else {}
    out: dict[str, str | None] = {"id": None, "email": None}
    try:
        if creds is None:
            creds = vault.read_live(agent_key, **kw) if slot_id is None else vault.read_slot(agent_key, slot_id, **kw)
    except Exception:  # noqa: BLE001
        return out
    try:
        if agent_key == "claude":
            account = creds.account if isinstance(getattr(creds, "account", None), dict) else {}
            return claude_account_identity(account)
        if agent_key == "codex":
            import json

            data = json.loads(creds.secret) if isinstance(creds.secret, str) else None
            tokens = (data or {}).get("tokens") if isinstance(data, dict) else None
            tokens = tokens if isinstance(tokens, dict) else {}
            # auth.json ``tokens.account_id`` (the ChatGPT-Account-Id the CLI
            # sends — see cli_vendors/codex.py read_codex_credentials) first;
            # the id_token's ``chatgpt_account_id`` claim as the fallback.
            acct = str(tokens.get("account_id") or tokens.get("accountId") or "").strip()
            if not acct:
                claims = _jwt_claims(tokens.get("id_token"))
                auth = claims.get("https://api.openai.com/auth")
                acct = str((auth or {}).get("chatgpt_account_id") or "").strip() if isinstance(auth, dict) else ""
            else:
                claims = _jwt_claims(tokens.get("id_token"))
            out["id"] = acct or None
            email = str(claims.get("email") or "").strip().lower()
            out["email"] = email or None
            return out
        identity = vault.identity(agent_key, slot_id, **kw) if slot_id is not None else vault.identity(agent_key, **kw)
        email = str((identity or {}).get("email") or "").strip().lower()
        out["email"] = email or None
    except Exception:  # noqa: BLE001
        pass
    return out


# Per-process key for live-credential fingerprints: a fingerprint identifies
# "the payload the user was shown" across a refusal and its confirming
# resend, and nothing else — it cannot be matched offline against a token.
_FINGERPRINT_KEY = uuid.uuid4().bytes


def live_fingerprint(vault: Any, agent_key: str, scope: str | None) -> str | None:
    """Opaque handle for the live credential payload as it is right now.
    Returned in a LIVE_DRIFT refusal and required back on a confirming resend,
    so the user's "it is still my account" applies to exactly the payload they
    were asked about — not to whatever is live by the time they answer."""
    import hashlib
    import hmac

    try:
        live = vault.read_live(agent_key, **({"scope": scope} if scope else {}))
    except Exception:  # noqa: BLE001
        return None
    if live.secret is None:
        return None
    return hmac.new(_FINGERPRINT_KEY, live.secret.encode("utf-8"), hashlib.sha256).hexdigest()[:24]


def live_drift(vault: Any, agent_key: str, current_slot_id: str, scope: str | None) -> str:
    """Is a DIFFERENT ACCOUNT live than the active slot's own? ``"none"``
    (same account, or nothing to compare), ``"drifted"`` (a sign-in against
    the live store put another account's credential there),
    ``"unverifiable"`` (the payload changed but no identity says whose it
    is), ``"unknown"`` (could not read).

    Compared by identity first — a stable account id when the vendor stores
    one, else the email: the CLI rotates its own tokens on refresh, so a
    changed secret under the same identity is the same account, never a
    drift.
    Only when neither side carries an identity does the raw payload decide —
    and then only for a vendor whose sign-in writes the live store; an
    isolated vendor's live store is written by the CLI and the vault alone,
    so a changed payload there can only be a refresh. Blocking — thread it."""
    kw = {"scope": scope} if scope else {}
    try:
        slot = vault.read_slot(agent_key, current_slot_id, **kw)
        if slot.secret is None:
            return "none"
        live = vault.read_live(agent_key, **kw)
    except Exception:  # noqa: BLE001
        return "unknown"
    if live.secret is None:
        return "none"
    if secrets_equal(live.secret, slot.secret):
        return "none"
    live_id = account_identity(vault, agent_key, None, scope, creds=live)
    slot_id = account_identity(vault, agent_key, current_slot_id, scope, creds=slot)
    # A stable account id beats the display email: the same email can name a
    # personal and a team identity (Claude organizationUuid, Codex
    # chatgpt_account_id), and those are different accounts.
    if live_id["id"] and slot_id["id"]:
        return "drifted" if live_id["id"] != slot_id["id"] else "none"
    if live_id["email"] and slot_id["email"]:
        return "drifted" if live_id["email"] != slot_id["email"] else "none"
    # No identity on one side: a rotated token and a foreign credential look
    # the same. Neither is assumed — the caller refuses until the user says
    # which it is (``assume_live_is_current``), never overwriting a slot with
    # a credential of unknown origin.
    return "unverifiable"


# ── Candidate ranking (pure) ──────────────────────────────────────────────────

def _binding_windows(snapshot: dict[str, Any] | None) -> list[dict[str, Any]]:
    windows = [w for w in (snapshot or {}).get("windows", []) if isinstance(w, dict)]
    semantics = QUOTA_SEMANTICS.get(str((snapshot or {}).get("provider") or ""))
    if semantics is not None:
        return [w for w in windows if w.get("kind") in semantics["hard"]]
    return [w for w in windows if not str(w.get("kind") or "").endswith("-model")]


def _window_reset_passed(window: dict[str, Any], now: float) -> bool:
    resets = _parse_iso(window.get("resetsAt"))
    return resets is not None and resets <= now


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _window_remaining(window: dict[str, Any]) -> float | None:
    balance = window.get("balance")
    if balance is not None:
        return (100.0 if balance > 0 else 0.0) if _finite_number(balance) else None
    if window.get("kind") == "credits":
        limit, usage = window.get("limit"), window.get("usage")
        if not _finite_number(limit) or limit <= 0:
            return None
        if usage is not None:
            if not _finite_number(usage) or usage < 0:
                return None
            return max(0.0, min(100.0, 100.0 * (1.0 - usage / limit)))
    used = window.get("usedPercent")
    if not _finite_number(used) or used < 0:
        return None
    return max(0.0, min(100.0, 100.0 - used))


def _used_by_window(snapshot: dict[str, Any] | None, now: float) -> dict[tuple[str, str], float]:
    """Percent used per (kind, label), single-model windows included. A window
    past its reset is left out: its figure is from before."""
    return {
        (str(w.get("kind") or ""), str(w.get("label") or "")): 100.0 - left
        for w in (snapshot or {}).get("windows", [])
        if isinstance(w, dict) and not w.get("expired") and not _window_reset_passed(w, now)
        and (left := _window_remaining(w)) is not None
    }


def _window_exhausted(window: dict[str, Any], now: float) -> bool:
    return (_window_remaining(window) == 0 and not window.get("expired")
            and not _window_reset_passed(window, now))


def _quota_verdict(snapshot: dict[str, Any] | None, now: float) -> tuple[bool, bool, float | None]:
    """One vendor verdict shared by signal validation, ranking and recovery."""
    semantics = QUOTA_SEMANTICS.get(str((snapshot or {}).get("provider") or ""))
    windows = _binding_windows(snapshot)
    current = [w for w in windows if not w.get("expired") and not _window_reset_passed(w, now)]
    spent = any(_window_exhausted(w, now) for w in windows)
    if semantics and any(
        isinstance(w, dict) and w.get("kind") in semantics.get("alternate", ())
        and not w.get("expired") and not _window_reset_passed(w, now)
        and (_window_remaining(w) or 0) > 0
        for w in (snapshot or {}).get("windows", [])
    ):
        spent = False
    remaining = [_window_remaining(w) for w in current]
    measured = [value for value in remaining if value is not None]
    # A required window is present, or a successful read proved it does not
    # exist for this account. Merely missing still says nothing about it.
    absent = (snapshot or {}).get("absentWindows") if (snapshot or {}).get("status") == "ok" else None
    accounted_for = {w.get("kind") for w in current} | set(absent or ())
    positive = bool(semantics is not None and current and not spent and None not in remaining
                    and set(semantics["required"]) <= accounted_for)
    return spent, positive, min(measured) if measured else None


def snapshot_exhausted(snapshot: dict[str, Any] | None, now: float | None = None) -> bool:
    """A binding window at 100 % whose reset has not passed."""
    now = time.time() if now is None else now
    return _quota_verdict(snapshot, now)[0]


def classify_candidate(
    snapshot: dict[str, Any] | None, *, now: float
) -> tuple[str, float | None, float | None]:
    """``(tier, headroom, fetchedAt)`` for one account's snapshot.

    fresh-headroom: a current, non-stale ok reading with every binding window
    below 100 %. reset-expected: a reading that was exhausted, but every
    exhausted window's reset has passed and no other window vetoes — a
    *possible* recovery, never a full one. stale-headroom: a stale reading with
    headroom. unknown: nothing usable. ``None`` (vetoed) is signalled with tier
    "exhausted"."""
    if not snapshot or snapshot.get("status") not in ("ok", "not-refreshed", "not-measured", "error", "rate-limited", "unavailable"):
        return "unknown", None, None
    windows = _binding_windows(snapshot)
    fetched_at = _parse_iso(snapshot.get("lastSuccessAt") or snapshot.get("fetchedAt"))
    if not windows or fetched_at is None or not math.isfinite(fetched_at):
        return "unknown", None, None
    if fetched_at > now + FUTURE_STAMP_TOLERANCE_S:
        # A reading stamped in the future is a clock problem, not freshness.
        return "unknown", None, fetched_at
    exhausted, positive, headroom = _quota_verdict(snapshot, now)
    if exhausted:
        return "exhausted", 0.0, fetched_at
    was_exhausted = any(
        _window_remaining(w) == 0
        and _window_reset_passed(w, now)
        for w in windows
    )
    if was_exhausted:
        return "reset-expected", headroom, fetched_at
    if not positive:
        return "unknown", headroom, fetched_at
    stale = bool(snapshot.get("stale") or snapshot.get("staleExpired") or snapshot.get("refreshPending")) or snapshot.get("status") != "ok" \
        or (now - fetched_at) > FRESH_READING_MAX_AGE_S
    return ("stale-headroom" if stale else "fresh-headroom"), headroom, fetched_at


def _reset_at(snapshot: dict[str, Any] | None, now: float) -> float | None:
    """When an account's quota comes back in full: the last reset among its
    spent windows, or, for one with headroom, among its current windows."""
    windows = _binding_windows(snapshot)
    pool = [w for w in windows if _window_exhausted(w, now)] or [
        w for w in windows if not w.get("expired") and not _window_reset_passed(w, now)
    ]
    times = [t for w in pool if (t := _parse_iso(w.get("resetsAt"))) is not None and math.isfinite(t)]
    return max(times) if times else None


_TIER_ORDER = {"fresh-headroom": 0, "reset-expected": 1, "stale-headroom": 2, "unknown": 3}


def rank_candidates(
    *,
    slot_ids: list[str],
    current_slot_id: str,
    snapshots: dict[str, dict[str, Any] | None],
    login_states: dict[str, str | None],
    tried: set[str],
    now: float,
    ledger_vetoes: set[str] | None = None,
    slot_order: list[str] | None = None,
    same_account_slots: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Order the accounts a switch may target. Excluded rows stay in the
    result with ``excluded`` set so the UI can say *why* nobody is eligible
    ("can sign in" / "can re-read" / "no data") instead of "all exhausted".

    ``login_states`` values: None or "ok" = usable, "signed-out", "expired",
    "login-pending". A login problem and a missing quota reading are different
    unknowns: only an account whose credential is confirmed usable may be the
    run's single "unknown quota" attempt. ``ledger_vetoes`` are slots whose
    quota ledger still holds an exhausted, un-reset cycle — newer than any
    snapshot and never overridden by one whose reset has passed. Percentages
    are never compared across vendors — the caller passes one vendor's
    slots. ``slot_order`` is the user's own ranking: an eligible account is
    placed by its position there first, accounts it does not list after
    every listed one, and the quota ranking only breaks the rest: the
    account whose quota resets soonest first, then the most headroom.
    ``same_account_slots`` are other slots holding the account already in
    use: switching to one changes nothing, so none is a target."""
    rows: list[dict[str, Any]] = []
    for slot_id in slot_ids:
        snap = snapshots.get(slot_id)
        login = login_states.get(slot_id) or "ok"
        tier, headroom, fetched_at = classify_candidate(snap, now=now)
        excluded: str | None = None
        if slot_id == current_slot_id:
            excluded = "current"
        elif slot_id in (same_account_slots or ()):
            excluded = "same-account"
        elif slot_id in tried:
            excluded = "tried"
        elif login != "ok":
            excluded = login
        elif tier == "exhausted" or slot_id in (ledger_vetoes or ()):
            excluded = "exhausted"
        rows.append({
            "slotId": slot_id,
            "tier": "unknown" if tier == "exhausted" else tier,
            "loginState": login,
            "excluded": excluded,
            "headroom": headroom,
            "fetchedAt": _now_iso(fetched_at) if fetched_at is not None else None,
            "resetsAt": _now_iso(reset) if (reset := _reset_at(snap, now)) is not None else None,
        })
    eligible = [r for r in rows if r["excluded"] is None]
    position = {slot_id: i for i, slot_id in enumerate(slot_order or ())}
    eligible.sort(key=lambda r: (
        position.get(r["slotId"], len(position)),
        _TIER_ORDER.get(r["tier"], 9),
        _parse_iso(r["resetsAt"]) or math.inf,
        -(r["headroom"] if r["headroom"] is not None else -1.0),
        -(_parse_iso(r["fetchedAt"]) or 0.0),
        r["slotId"],
    ))
    excluded_rows = [r for r in rows if r["excluded"] is not None]
    return eligible + excluded_rows


# ── Persistence ───────────────────────────────────────────────────────────────

def _create_schema(cur: sqlite3.Cursor) -> None:
    # The audit and the budget are one table: a row with swapped=1 and
    # automatic=1 is what the budget counts. No token or secret is ever
    # written here — slot ids, reasons and outcomes only.
    cur.execute(
        "CREATE TABLE quota_failover_switches ("
        " id TEXT PRIMARY KEY,"
        " agent_key TEXT NOT NULL,"
        " auth_scope TEXT NOT NULL,"
        " incident_id TEXT NOT NULL,"
        " from_slot TEXT NOT NULL,"
        " to_slot TEXT NOT NULL,"
        " automatic INTEGER NOT NULL,"
        " swapped INTEGER NOT NULL,"
        " state TEXT NOT NULL,"
        " at REAL NOT NULL,"
        " detail TEXT NOT NULL)"
    )
    cur.execute(
        "CREATE INDEX quota_failover_switches_budget"
        " ON quota_failover_switches (agent_key, auth_scope, automatic, swapped, at)"
    )


def _create_counted_index(cur: sqlite3.Cursor) -> None:
    # Only the rows the budget counts (QuotaFailoverStore._COUNTED), newest
    # last: reading the latest one, or the few inside the 10-minute gap, is an
    # index seek however long the audit history grows. The WHERE clause must
    # stay textually the one the queries use, or SQLite will not pick it.
    cur.execute(
        "CREATE INDEX quota_failover_switches_counted"
        " ON quota_failover_switches (agent_key, auth_scope, at)"
        " WHERE automatic = 1 AND (swapped = 1 OR state = 'swapping')"
    )


class QuotaFailoverStore:
    """Policy (kv) plus the swap audit / budget table in the global database."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._db.migrate(_COMPONENT, 1, _create_schema)
        self._db.migrate(_COMPONENT, 2, _create_counted_index)

    def policy(self) -> dict[str, Any]:
        doc = self._db.kv_get(_POLICY_KV_KEY)
        mode = doc.get("mode") if isinstance(doc, dict) else None
        if mode not in POLICY_MODES:
            return {"mode": DEFAULT_POLICY_MODE, "updatedAt": None}
        return {"mode": mode, "updatedAt": doc.get("updatedAt")}

    def reset_waits(self) -> dict[str, dict[str, Any]]:
        doc = self._db.kv_get(_RESET_WAITS_KV_KEY)
        return {k: v for k, v in doc.items() if isinstance(v, dict)} if isinstance(doc, dict) else {}

    def set_reset_wait(self, agent_key: str, wait: dict[str, Any] | None, *, now: float) -> None:
        waits = self.reset_waits()
        if wait is None:
            if waits.pop(agent_key, None) is None:
                return
        else:
            waits[agent_key] = wait
        self._db.kv_set(_RESET_WAITS_KV_KEY, waits, now=int(now))

    def key_takeover(self, agent_key: str) -> str | None:
        """The API key account the last takeover chose for new panes, "" once
        the user switched accounts since, or None. Kept until the active
        account reads headroom: until then every login is out the same time."""
        return (self._db.kv_get(_KEY_TAKEOVERS_KV_KEY) or {}).get(agent_key)

    def set_key_takeover(self, agent_key: str, key_id: str | None, *, now: float) -> None:
        if key_id != self.key_takeover(agent_key):
            self._db.kv_set(_KEY_TAKEOVERS_KV_KEY, {agent_key: key_id}, now=int(now))

    def set_policy(self, mode: str, *, now: float) -> dict[str, Any]:
        if mode not in POLICY_MODES:
            raise ValueError(f"unknown policy mode: {mode!r}")
        doc = {"mode": mode, "updatedAt": _now_iso(now)}
        self._db.kv_set(_POLICY_KV_KEY, doc, now=int(now))
        return doc

    def record(self, tx: "Transaction", *, now: float) -> None:
        """Write the transaction's current shape. Called once BEFORE the swap
        with ``state="swapping"`` (durable intent) and again after: a crash or
        a failed second write leaves the intent row, which the budget counts
        as a swap that may have happened — never as one that did not."""
        import json

        with self._db.transaction() as cur:
            cur.execute(
                "INSERT OR REPLACE INTO quota_failover_switches"
                " (id, agent_key, auth_scope, incident_id, from_slot, to_slot,"
                "  automatic, swapped, state, at, detail)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    tx.id, tx.agent_key, tx.auth_scope, tx.incident_id,
                    tx.from_slot_id, tx.to_slot_id, int(tx.automatic), int(tx.swapped),
                    tx.state, tx.committed_at if tx.committed_at is not None else now,
                    json.dumps({"reason": tx.reason, "error": tx.error,
                                "panes": tx.panes, "liveIdentity": tx.live_identity}),
                ),
            )

    # A row counts against the budget when the credentials moved (swapped=1)
    # OR when the intent was written and nothing came after ("swapping"): the
    # process may have died mid-swap, and a budget that assumed it did not
    # would let a restart slip past the 10-minute spacing.
    _COUNTED = "(swapped = 1 OR state = 'swapping')"

    def automatic_swaps(self, agent_key: str, auth_scope: str, *, since: float) -> list[float]:
        with self._db.transaction() as cur:
            rows = cur.execute(
                "SELECT at FROM quota_failover_switches"
                " WHERE agent_key = ? AND auth_scope = ? AND automatic = 1"
                f" AND {self._COUNTED} AND at > ? ORDER BY at",
                (agent_key, auth_scope, since),
            ).fetchall()
        return [float(r["at"]) for r in rows]

    _LAST_SWAP_SQL = (
        "SELECT at FROM quota_failover_switches"
        f" WHERE agent_key = ? AND auth_scope = ? AND automatic = 1 AND {_COUNTED}"
        " ORDER BY at DESC LIMIT 1"
    )
    _RECENT_SWAPS_SQL = (
        "SELECT COUNT(*) AS n FROM quota_failover_switches"
        f" WHERE agent_key = ? AND auth_scope = ? AND automatic = 1 AND {_COUNTED}"
        " AND at > ?"
    )

    def last_automatic_swap(self, agent_key: str, auth_scope: str) -> float | None:
        """The latest counted swap: one row off quota_failover_switches_counted."""
        with self._db.transaction() as cur:
            row = cur.execute(self._LAST_SWAP_SQL, (agent_key, auth_scope)).fetchone()
        return float(row["at"]) if row is not None else None

    def recent_automatic_swaps(self, agent_key: str, auth_scope: str, *, since: float) -> int:
        """How many counted swaps are newer than ``since`` — an index range
        over that span only, never the whole history."""
        with self._db.transaction() as cur:
            row = cur.execute(self._RECENT_SWAPS_SQL, (agent_key, auth_scope, since)).fetchone()
        return int(row["n"])

    def recent_switches(self, limit: int) -> list[dict[str, Any]]:
        """The newest switches written here, whatever became of them: the ones
        this process made and the ones before it started."""
        with self._db.transaction() as cur:
            rows = cur.execute(
                "SELECT agent_key, from_slot, to_slot, automatic, state, at"
                " FROM quota_failover_switches ORDER BY at DESC LIMIT ?", (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def unreconciled_rows(self) -> list[dict[str, Any]]:
        """Swaps whose bookkeeping never caught up with the live state: the
        default was not persisted after the credentials moved
        (``default-persist-failed``), or the intent row was written and nothing
        followed (a crash mid-swap). Each names the transaction, the slots it
        moved between and — when known — the slot that is live now."""
        import json

        with self._db.transaction() as cur:
            rows = cur.execute(
                "SELECT id, agent_key, auth_scope, from_slot, to_slot, state, detail"
                " FROM quota_failover_switches"
                " WHERE state IN ('partial', 'swapping') ORDER BY at"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            detail = json.loads(r["detail"])
            if detail.get("reconciledAt"):
                continue
            if r["state"] == "partial" and detail.get("reason") != "default-persist-failed":
                continue
            out.append({
                "transactionId": r["id"], "agentKey": r["agent_key"], "authScope": r["auth_scope"],
                "fromSlotId": r["from_slot"], "toSlotId": r["to_slot"],
                # After a persist failure the live account IS the target; after
                # a crash mid-swap nobody can say without looking.
                "liveSlotId": r["to_slot"] if r["state"] == "partial" else None,
                "reason": detail.get("reason") or ("interrupted-swap" if r["state"] == "swapping" else None),
            })
        return out

    def mark_reconciled(self, transaction_id: str, live_slot_id: str, *, now: float) -> None:
        import json

        with self._db.transaction() as cur:
            row = cur.execute(
                "SELECT detail FROM quota_failover_switches WHERE id = ?", (transaction_id,)
            ).fetchone()
            if row is None:
                return
            detail = json.loads(row["detail"])
            detail["reconciledAt"] = _now_iso(now)
            detail["reconciledLiveSlotId"] = live_slot_id
            cur.execute(
                "UPDATE quota_failover_switches SET detail = ? WHERE id = ?",
                (json.dumps(detail), transaction_id),
            )

    def scopes_seen(self) -> set[tuple[str, str]]:
        with self._db.transaction() as cur:
            rows = cur.execute(
                "SELECT DISTINCT agent_key, auth_scope FROM quota_failover_switches"
            ).fetchall()
        return {(str(r["agent_key"]), str(r["auth_scope"])) for r in rows}

    def history(self, agent_key: str | None = None) -> list[dict[str, Any]]:
        import json

        with self._db.transaction() as cur:
            if agent_key:
                rows = cur.execute(
                    "SELECT * FROM quota_failover_switches WHERE agent_key = ? ORDER BY at",
                    (agent_key,),
                ).fetchall()
            else:
                rows = cur.execute(
                    "SELECT * FROM quota_failover_switches ORDER BY at"
                ).fetchall()
        return [
            {
                "id": r["id"], "agentKey": r["agent_key"], "authScope": r["auth_scope"],
                "incidentId": r["incident_id"], "fromSlotId": r["from_slot"],
                "toSlotId": r["to_slot"], "automatic": bool(r["automatic"]),
                "swapped": bool(r["swapped"]), "state": r["state"], "at": _now_iso(r["at"]),
                **json.loads(r["detail"]),
            }
            for r in rows
        ]


# ── Records ───────────────────────────────────────────────────────────────────

class Incident:
    def __init__(self, *, agent_key: str, auth_scope: str, outgoing_slot_id: str,
                 epoch: int, now: float, trusted: bool, attribution: str,
                 resets_at: float | None, window_kind: str | None, auto_allowed: bool,
                 tried: set[str] | None = None, exhausted: set[str] | None = None) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.agent_key = agent_key
        self.auth_scope = auth_scope
        self.outgoing_slot_id = outgoing_slot_id
        self.epoch = epoch
        self.state = "detected"
        self.reason: str | None = None
        self.trusted = trusted
        self.attribution = attribution
        self.auto_allowed = auto_allowed
        # Candidates this run already attempted a switch to (never twice).
        self.tried: set[str] = set(tried or ())
        # When, for a claude account (_tried): slot id -> wall-clock time.
        self.tried_at: dict[str, float] = {}
        # Accounts that ran out in this run, chained runs included: what
        # stopped it, not what it tried. Candidates come from the readings.
        self.exhausted: set[str] = set(exhausted or ()) | {outgoing_slot_id}
        # Whether the run already asked for new readings before it stopped, and
        # the accounts whose answer it still waits for (slot -> asked at).
        self.reread = False
        self.rereading: dict[str, float] = {}
        # Opened while the account's reading still showed quota (``errored_at``):
        # it goes to a login with quota or is over, and never reaches a key.
        self.early = False
        # Accounts this run could not be switched to: not tried again.
        self.failed: set[str] = set()
        # Accounts whose recovery already re-armed this run (once each).
        self.rearmed: set[str] = set()
        self.panes: dict[str, str] = {}   # pane_id -> workspace_path
        self.reports: set[str] = set()    # idempotency keys seen
        self.transaction_ids: list[str] = []
        self.detected_at = now
        self.resets_at = resets_at
        self.window_kind = window_kind
        self.closed_at: float | None = None
        self.updated_at = now
        # When the stuck watch first saw this open incident stopped, and the
        # reminders it has sent since (see QuotaFailoverService._watch_stuck).
        self.stopped_at: float | None = None
        self.reminded_at: float | None = None
        self.reminders = 0
        # Whether the user was told that a pane still sits on the spent account
        # after a takeover, which is said once a run. None: no pane did.
        self.told_left: bool | None = None
        # The outcome of the run's last move of panes to another account.
        self.moved_as: str | None = None
        # That clock runs for the account being spent, not for a stop.
        self.spent_clock = False
        # The post-switch readiness check (pane_readiness.py): one row per
        # moved pane, what it found and whether it rebuilt the pane.
        self.readiness: list[dict[str, Any]] = []
        # Nobody answered in time and it is tried again (_again): the reminder
        # and the expiry count from the first time.
        self.again = False
        # The pane whose answer stopped the run ({paneId, workspacePath,
        # reason}), so a stuck reminder can name it; None for any other stop.
        self.blocked_pane: dict[str, str] | None = None
        # The accounts that kept an API key from being used, for the notice.
        self.key_held: list[str] = []
        # Other CLIs than claude: the run may use no API key any more (it went
        # on by itself where 0.2.59 stopped), or not on its next look.
        self.no_key = False
        # Opened for panes left behind, of which none that follows the active
        # account has reported since.
        self.unasked = False
        self.login_only = False
        # Other CLIs than claude look at the accounts again once.
        self.looked = False
        # Every account is known to have run out, and when the first is back.
        self.all_spent = False
        self.back_at: float | None = None
        # The panes still working when the wait for them ran out ("wait-timeout").
        self.busy_panes: list[dict[str, str]] = []
        # The most each window of the outgoing account was read at in this run.
        self.peaks: dict[tuple[str, str], float] = {}

    def note_usage(self, used: dict[tuple[str, str], float]) -> None:
        for key, pct in used.items():
            self.peaks[key] = max(pct, self.peaks.get(key, 0.0))

    def spent_window_back(self, used: dict[tuple[str, str], float]) -> bool:
        """Whether the window that ran out has quota again: the one read highest,
        as a pane's report does not name it and a single model can run out alone.
        False when none was read near its limit, or this reading lacks it."""
        top = max(self.peaks.values(), default=0.0)
        return top >= NEAR_SPENT_PCT and all(
            used.get(key, 100.0) < NEAR_SPENT_PCT for key, pct in self.peaks.items() if pct == top
        )

    def stuck_expires_at(self) -> float | None:
        if self.stopped_at is None:
            return None
        expires = self.stopped_at + (SPENT_REMIND_FOR_S if self.spent_clock else STUCK_EXPIRE_S)
        if self.resets_at is not None and self.stopped_at < self.resets_at < expires:
            expires = self.resets_at
        return expires

    def __setattr__(self, name: str, value: Any) -> None:
        object.__setattr__(self, name, value)
        if (name == "state" and value == "notify-stopped" and getattr(self, "early", False)
                and self.reason != "user-cancelled"):  # a "no" stands, as for any run
            self.closed_at = self.updated_at  # whatever else stopped it: the reading decides from here

    @property
    def key(self) -> tuple[str, str, str, int]:
        return (self.agent_key, self.auth_scope, self.outgoing_slot_id, self.epoch)

    @property
    def open(self) -> bool:
        return self.closed_at is None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agentKey": self.agent_key,
            "authScope": self.auth_scope,
            "outgoingSlotId": self.outgoing_slot_id,
            "epoch": self.epoch,
            "state": self.state,
            "reason": self.reason,
            "trusted": self.trusted,
            "attribution": self.attribution,
            "autoAllowed": self.auto_allowed,
            "tried": sorted(self.tried),
            "exhausted": sorted(self.exhausted),
            "panes": [{"paneId": p, "workspacePath": w} for p, w in self.panes.items()],
            "transactionIds": list(self.transaction_ids),
            "detectedAt": _now_iso(self.detected_at),
            "resetsAt": _now_iso(self.resets_at) if self.resets_at is not None else None,
            "windowKind": self.window_kind,
            "closedAt": _now_iso(self.closed_at) if self.closed_at is not None else None,
            "updatedAt": _now_iso(self.updated_at),
            "stoppedAt": _now_iso(self.stopped_at) if self.stopped_at is not None and not self.spent_clock else None,
            "expiresAt": (_now_iso(e) if (e := self.stuck_expires_at()) is not None and self.open
                          and not self.spent_clock else None),
            "remindedAt": _now_iso(self.reminded_at) if self.reminded_at is not None else None,
            "readiness": [dict(r) for r in self.readiness],
            "blockedPane": dict(self.blocked_pane) if self.blocked_pane else None,
        }


class Transaction:
    def __init__(self, *, incident: Incident, agent_key: str, auth_scope: str,
                 from_slot_id: str, to_slot_id: str, automatic: bool,
                 idempotency_key: str, switch_mode: str, restart_strategy: str,
                 epoch: int, now: float) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.incident_id = incident.id
        self.agent_key = agent_key
        self.auth_scope = auth_scope
        self.from_slot_id = from_slot_id
        self.to_slot_id = to_slot_id
        self.automatic = automatic
        self.idempotency_key = idempotency_key
        self.switch_mode = switch_mode              # hot | restart | manual
        self.restart_strategy = restart_strategy    # none | resume | new-conversation
        self.confirmation = "none"                  # none | required | confirmed
        self.state = "preparing"
        self.reason: str | None = None
        self.error: str | None = None
        self.swapped = False
        self.epoch_before = epoch
        self.epoch_after: int | None = None
        # pane_id -> {paneId, termId, workspacePath, agentKey, ack, ackReason, settle, settleReason}
        self.panes: dict[str, dict[str, Any]] = {}
        self.restart_owners: dict[str, Any] = {}
        self.restart_terms: dict[str, str] = {}
        self.retry_requested = False
        # Its target could not be used: the run goes on to the next account.
        self.try_next = False
        self.proof_after_at: float | None = None
        self.proof_after_monotonic: float | None = None
        self.hot_switched_panes: list[dict[str, Any]] = []
        self.created_at = now
        self.prepare_sent_at: float | None = None
        self.waiting_since: float | None = None
        self.committed_at: float | None = None
        self.committed_monotonic: float | None = None
        self.closed_at: float | None = None
        self.live_identity: dict[str, Any] | None = None
        # Panes of the pool whose credential reaches the CLI through the
        # environment — untouched by the swap, never restarted, shown as such.
        self.overridden_panes: list[str] = []
        # Named through an incident (automatic, or an announcement's button):
        # the target must stay an eligible candidate up to the commit.
        self.bound_to_candidates = False
        # The user's explicit answer to an unverifiable live credential: "it is
        # still my current account" (manual only; auto never assumes), bound
        # to the fingerprint of the payload they were shown.
        self.assume_live_is_current = False
        self.assumed_fingerprint: str | None = None
        self.live_fingerprint: str | None = None
        # Panes left on the outgoing account because they waited on a prompt
        # (DEFERRED_REASON), each until it follows, stays or expires.
        self.deferred_panes: dict[str, dict[str, Any]] = {}
        # A follow-up that moves one such pane: the run's transaction id.
        self.follows: str | None = None

    @property
    def open(self) -> bool:
        return self.state in OPEN_TRANSACTION_STATES

    @property
    def unsettled(self) -> bool:
        """Committed, but the incident still awaits evidence — a window that
        reconnects must align with it instead of restarting panes again."""
        return self.state in ("committed", "partial") and self.closed_at is None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "incidentId": self.incident_id,
            "agentKey": self.agent_key,
            "authScope": self.auth_scope,
            "fromSlotId": self.from_slot_id,
            "toSlotId": self.to_slot_id,
            "automatic": self.automatic,
            "idempotencyKey": self.idempotency_key,
            "switchMode": self.switch_mode,
            "restartStrategy": self.restart_strategy,
            "confirmation": self.confirmation,
            "state": self.state,
            "reason": self.reason,
            "error": self.error,
            "swapped": self.swapped,
            "epochBefore": self.epoch_before,
            "epochAfter": self.epoch_after,
            "panes": list(self.panes.values()),
            "hotSwitchedPanes": self.hot_switched_panes,
            "overriddenPanes": list(self.overridden_panes),
            "createdAt": _now_iso(self.created_at),
            "committedAt": _now_iso(self.committed_at) if self.committed_at is not None else None,
            "closedAt": _now_iso(self.closed_at) if self.closed_at is not None else None,
            "liveIdentity": self.live_identity,
            "liveFingerprint": self.live_fingerprint,
            "deferredPanes": list(self.deferred_panes.values()),
            "followsTransactionId": self.follows,
        }


# ── Service ───────────────────────────────────────────────────────────────────

class QuotaFailoverService:
    """See the module docstring. Single instance, event-loop confined; the only
    blocking work (credential I/O) goes through ``vault_to_thread`` under the
    agent's ``switch_lock`` exactly as the manual switch does."""

    def __init__(self, db: Database, *, now: Callable[[], float] = time.time) -> None:
        self.store = QuotaFailoverStore(db)
        self._now = now
        self._epochs: dict[str, int] = {}
        self.incidents: dict[str, Incident] = {}
        # (agent_key, slot_id) -> an account the user was told ran out: "at",
        # "until" and "resetsAt", and the clock of its reminders ("epoch",
        # "since", "remindedAt", "reminders"). Panes on several spent accounts
        # open one incident after another, so this outlives the incident.
        # "trusted" is False on a pane's word alone: no notice names it. "named"
        # is one told of in the notice of another, before its own incident.
        self._spent_told: dict[tuple[str, str], dict[str, Any]] = {}
        # agent_key -> what some chat still has to hear, by account: it heard
        # another notice less than SPENT_NOTICE_GAP_S ago.
        self._held_notices: dict[str, dict[str, dict[str, Any]]] = {}
        self._held_until: dict[str, float] = {}
        # Incident id -> its switch that was given up on and is not told yet ("": a run
        # taken up again that got to no switch). Not kept over a restart.
        self._given_up: dict[str, str] = {}
        self.transactions: dict[str, Transaction] = {}
        # Transactions the confirmation listeners were told are waiting.
        self._awaiting_told: set[str] = set()
        self._idempotency: dict[str, str] = {}
        self._timers: dict[str, asyncio.TimerHandle] = {}
        # Set when a post-swap audit write failed: the budget can no longer be
        # reconciled against what happened, so automatic switching stops
        # until a write succeeds again. Manual switching is unaffected.
        self.audit_degraded: str | None = None
        # agent_key -> the swap whose bookkeeping did not catch up with the
        # live state (see ``unreconciled``). While one exists no switch of
        # that agent may proceed: a switch that read the stale store default
        # as "current" would capture the live account's credentials into the
        # other account's slot, destroying the latter.
        self._unreconciled: dict[str, dict[str, Any]] = {}
        self._load_unreconciled()
        # When each agent's pool last swapped (monotonic): recorded turn ends
        # older than this belong to the outgoing account.
        self._last_commit_monotonic: dict[str, float] = {}
        # When each agent's active account last changed (wall clock, any
        # route): a usage reading taken before it is not the new account's.
        self._last_switch_at: dict[str, float] = {}
        # (agent, slot, window kind, resetsAt) the usage poll already opened
        # an incident for: one exhausted window opens at most one.
        self._poll_opened: set[tuple[str, str, str, str]] = set()
        # (agent, slot) -> when it last reported running out, its reset when
        # known, and the window.
        self._ran_out: dict[tuple[str, str], tuple[float, float | None, str | None]] = {}
        # What a pane said about an account that its own log has not confirmed
        # yet, by pane, and what it did confirm: (when, reset, window).
        self._said: dict[tuple[str, str], dict[str, tuple[float, float | None, str | None, float | None]]] = {}
        self._said_sure: dict[tuple[str, str], tuple[float, float | None, str | None]] = {}
        # Whether the last claude ranking met a login it could not read, and
        # since when a run has been waiting on one. Kept across runs.
        self._login_unread = False
        self._unread_since: float | None = None
        # The ranking panes that start share, and when it began.
        self._start_ranking: asyncio.Task[list[dict[str, Any]]] | None = None
        self._start_ranking_at = 0.0
        # The accounts signed out in each CLI's last ranking, for the notice.
        self._signed_out: dict[str, set[str]] = {}
        # Sign-in panes by terminal id: (agent, slot). What is known of an
        # account from before its last one was over may be another login's.
        self._sign_ins: dict[str, tuple[str, str]] = {}
        self._sign_ins_over: dict[tuple[str, str], float] = {}
        self._ending: set[str] = set()
        # What a CLI's log says from before this is no evidence for an API key.
        self._started_at = self._now()
        # (agent, slot) every switch since the start went to (_offer_last).
        self._gone_to: set[tuple[str, str]] = set()

    # ── sign-ins under way ────────────────────────────────────────────────

    def note_sign_in(self, term_id: str, agent_key: str, meta: dict[str, Any]) -> None:
        """A terminal was opened; when it is a sign-in pane, its account (the
        active one when it names none) is being signed in to until it is gone."""
        from .login_panes import _LOGIN_MARKERS
        from .profiles_store import SUPPORTED_AGENT_KEYS

        if agent_key in SUPPORTED_AGENT_KEYS and any(meta.get(key) for key in _LOGIN_MARKERS):
            slot_id = meta.get("login_profile_id") or (meta.get("account_dir_login") and meta.get("profile_id"))
            self._sign_ins[term_id] = (agent_key, str(slot_id or self._current_slot(agent_key)))

    def signing_in(self, agent_key: str, slot_id: str) -> bool:
        from .ws_handlers import _running_login_terminals

        return (agent_key, slot_id) in list(self._sign_ins.values()) \
            or bool(_running_login_terminals(agent_key, slot_id))

    @staticmethod
    def _terminal_open(term_id: str) -> bool:
        """Asks the terminals themselves: a window that reloads owns none."""
        from . import app

        term = app._TERMINALS.get(term_id) if app._TERMINALS is not None else None  # noqa: SLF001
        return term is not None and not term.closed

    def settle_sign_ins(self) -> None:
        """End every sign-in whose terminal is gone. Asked before each ranking
        too, so one missed exit cannot hold the key back for good."""
        for term_id in [t for t in self._sign_ins if t not in self._ending and not self._terminal_open(t)]:
            self._ending.add(term_id)
            asyncio.get_running_loop().create_task(self._end_sign_in(term_id)).add_done_callback(_rearm_done)

    async def _end_sign_in(self, term_id: str) -> None:
        """Signed in or not: what was known of the account counts no more, once
        the login the pane left is where the CLI's panes and reads find it."""
        from . import usage_service

        who = agent_key, slot_id = self._sign_ins[term_id]
        try:
            if not any(w == who and self._terminal_open(t) for t, w in self._sign_ins.items()):
                await usage_service.collect_sign_in(agent_key, slot_id)
        except Exception as err:  # noqa: BLE001 — still counts as signing in
            log.warning("quota_failover: sign-in to %s:%s not taken over (%s)", agent_key, slot_id, type(err).__name__)
            self._ending.discard(term_id)
            self._arm_timer("sign-ins", LOOK_AGAIN_S)  # one timer, however often it fails
            return
        self._ending.discard(term_id)
        del self._sign_ins[term_id]
        self._sign_ins_over[who] = self._now()
        for said in (self._ran_out, self._said, self._said_sure):
            said.pop(who, None)
        for run in self.incidents.values():
            if run.agent_key == agent_key:
                run.tried.discard(slot_id)
        usage_service.service.drop_reads(agent_key, slot_id)
        self.look_soon(agent_key)

    def _known_since(self, agent_key: str, slot_id: str) -> float:
        return self._sign_ins_over.get((agent_key, slot_id), 0.0)

    # ── policy / epoch / state ────────────────────────────────────────────

    def policy_mode(self) -> str:
        return self.store.policy()["mode"]

    # ── reconciliation of half-finished swaps ─────────────────────────────

    def _load_unreconciled(self) -> None:
        try:
            rows = self.store.unreconciled_rows()
        except Exception:  # noqa: BLE001 — a broken audit table must not stop startup
            log.exception("quota_failover: could not read unreconciled swaps")
            return
        for row in rows:
            live = row.get("liveSlotId")
            try:
                current = self._current_slot(row["agentKey"])
            except Exception:  # noqa: BLE001
                current = None
            if live is not None and current == live:
                # Someone (a restart of set_default, the user) already made
                # the store agree with the live state.
                try:
                    self.store.mark_reconciled(row["transactionId"], live, now=self._now())
                except Exception:  # noqa: BLE001
                    log.exception("quota_failover: reconcile mark failed")
                continue
            self._unreconciled[row["agentKey"]] = row

    @staticmethod
    def _live_matches_slot(agent_key: str, slot_id: str, live_identity: dict[str, Any]) -> bool | None:
        """Does the live credential belong to ``slot_id``? True / False when
        both identities carry a comparable email, None when the vendor cannot
        say (an opaque credential) — then only the two-choice rule applies.
        Blocking (Keychain) — thread it."""
        from . import app

        try:
            slot_identity = app.credential_vault.identity(agent_key, slot_id)
        except Exception:  # noqa: BLE001
            return None
        live_email = str((live_identity or {}).get("email") or "").strip().lower()
        slot_email = str((slot_identity or {}).get("email") or "").strip().lower()
        if not live_email or not slot_email:
            return None
        return live_email == slot_email

    def unreconciled(self, agent_key: str) -> dict[str, Any] | None:
        """The half-finished swap blocking this agent, or None. Read by
        ``begin_switch`` and by the manual ``cli_profiles.set_default``."""
        return self._unreconciled.get(agent_key)

    def _note_unreconciled(self, tx: Transaction) -> None:
        self._unreconciled[tx.agent_key] = {
            "transactionId": tx.id, "agentKey": tx.agent_key, "authScope": tx.auth_scope,
            "fromSlotId": tx.from_slot_id, "toSlotId": tx.to_slot_id,
            "liveSlotId": tx.to_slot_id, "reason": tx.reason,
        }

    async def reconcile(self, agent_key: str, transaction_id: str, live_slot_id: str | None = None) -> dict[str, Any]:
        """The manual recovery path: make the store's default agree with the
        account that is actually live, then lift the block. No credential
        moves. ``live_slot_id`` is required when the record cannot say which
        account is live (a swap interrupted mid-way); the UI shows the live
        identity next to every slot's so the user can name it."""
        from . import app
        from .credential_vault import vault_to_thread

        pending = self._unreconciled.get(agent_key)
        if pending is None or pending["transactionId"] != transaction_id:
            raise FailoverRefused("NOT_FOUND", "no unreconciled swap for that agent and transaction")
        known_live = str(pending.get("liveSlotId") or "")
        requested = str(live_slot_id or "")
        if known_live:
            # The record knows who is live (the swap completed, only the
            # default was not written). The server decides; a client naming a
            # different account is refused without any change.
            if requested and requested != known_live:
                raise FailoverRefused(
                    "BAD_REQUEST",
                    f"the live account is {known_live}, not {requested}",
                    {"liveSlotId": known_live},
                )
            live = known_live
        else:
            # Interrupted mid-swap: live is one of the two accounts the swap
            # moved between — never a third. The named one must also agree
            # with the live identity when the vendor can read one.
            live_identity = await vault_to_thread(app.credential_vault.identity, agent_key)
            if not requested:
                raise FailoverRefused(
                    "BAD_REQUEST", "live_slot_id is required: the record cannot say which account is live",
                    {"liveIdentity": live_identity,
                     "choices": [pending["fromSlotId"], pending["toSlotId"]]},
                )
            if requested not in (pending["fromSlotId"], pending["toSlotId"]):
                raise FailoverRefused(
                    "BAD_REQUEST", "the live account can only be one of the two the swap moved between",
                    {"choices": [pending["fromSlotId"], pending["toSlotId"]]},
                )
            verdict = await vault_to_thread(self._live_matches_slot, agent_key, requested, live_identity)
            if verdict is False:
                raise FailoverRefused(
                    "IDENTITY_MISMATCH", f"the live credential is not account {requested}",
                    {"liveIdentity": live_identity},
                )
            live = requested
        if live != DEFAULT_SLOT_ID and self._profile(agent_key, live) is None:
            raise FailoverRefused("BAD_REQUEST", f"unknown account slot: {live}")
        now = self._now()
        lock = app.credential_vault.switch_lock(agent_key)
        try:
            await asyncio.wait_for(lock.acquire(), timeout=10.0)
        except asyncio.TimeoutError as err:
            raise FailoverRefused("SWITCH_LOCK_TIMEOUT", "could not acquire the credential switch lock") from err
        try:
            if self._unreconciled.get(agent_key) is not pending:
                raise FailoverRefused("STALE_STATE", "the pending reconciliation changed")
            try:
                app.cli_profiles_store.set_default(agent_key, None if live == DEFAULT_SLOT_ID else live)
            except Exception as err:  # noqa: BLE001 — still not persisted: still blocked
                raise FailoverRefused("PERSIST_FAILED", f"could not persist the default: {err}") from err
            self.store.mark_reconciled(transaction_id, live, now=now)
            self._unreconciled.pop(agent_key, None)
            self._bump_epoch(agent_key)
            rebound = self.rebind_hot_panes(agent_key, live, pending["authScope"])
            tx = self.transactions.get(transaction_id)
            if tx is not None:
                tx.hot_switched_panes = rebound
                tx.reason = "reconciled"
                tx.closed_at = tx.closed_at or now
        finally:
            lock.release()
        try:
            from .ws_handlers import _broadcast_profiles_changed

            await _broadcast_profiles_changed("set_default", agent_key=agent_key, forced=False,
                                              hot_switched_panes=rebound)
        except Exception:  # noqa: BLE001
            log.exception("quota_failover: profiles broadcast failed")
        await self._broadcast_changed()
        return {"agentKey": agent_key, "liveSlotId": live, "transactionId": transaction_id,
                "hotSwitchedPanes": rebound}

    async def set_policy(self, mode: str) -> dict[str, Any]:
        if mode not in POLICY_MODES:
            raise FailoverRefused("BAD_REQUEST", f"unknown policy mode: {mode!r}")
        now = self._now()
        was = self.policy_mode()
        doc = self.store.set_policy(mode, now=now)
        if mode != "auto":
            # Turning auto off (or down to notify) withdraws every automatic
            # proposal that has not moved credentials yet. A committed one is
            # past the point of no return and keeps reconciling.
            for tx in list(self.transactions.values()):
                if tx.automatic and tx.open:
                    self._withdraw(tx, "policy-changed", now)
        elif was != "auto":
            # A run opened while switching was not automatic never had its
            # attempt, and nothing else starts one: it would sit on "detected"
            # for good, the user told nothing. It gets the attempt a run
            # opened under "auto" gets, by the same rules. One waiting for new
            # readings goes on when they are in: decided now, on the old ones,
            # it could stop, or pay for an API key, with a login usable.
            for incident in list(self.incidents.values()):
                if not (incident.open and incident.state == "detected" and incident.auto_allowed
                        and not incident.rereading
                        and incident.epoch == self.epoch(incident.agent_key)
                        and not any(self.transactions[t].open for t in incident.transaction_ids
                                    if t in self.transactions)):
                    continue
                # The run may be old: its account is switched away from only
                # while it is still known to be out. Back, the run ends as it
                # does when a reading says so. With no reset known and no
                # reading that says it is out, it is taken at its word only
                # for as long as an account that ran out is.
                if not self._still_out(incident):
                    self._close_incident(incident, "ready", "outgoing-recovered", now)
                    continue
                if (incident.resets_at is None and now >= incident.detected_at + RAN_OUT_NO_RESET_S
                        and self._slot_tier(incident.agent_key, incident.outgoing_slot_id) != "exhausted"):
                    continue
                try:
                    await self._try_automatic(incident)
                except Exception:  # noqa: BLE001 - the policy is saved either way
                    log.exception("quota_failover: incident %s could not be started", incident.id)
        await self._broadcast_changed()
        return doc

    def epoch(self, agent_key: str) -> int:
        return self._epochs.get(agent_key, 0)

    def _bump_epoch(self, agent_key: str) -> int:
        self._epochs[agent_key] = self._epochs.get(agent_key, 0) + 1
        self._start_ranking = None
        self._last_switch_at[agent_key] = self._now()
        return self._epochs[agent_key]

    def budget(self, agent_key: str, auth_scope: str | None = None) -> dict[str, Any]:
        scope = auth_scope or capability(agent_key)["authScope"]
        now = self._now()
        # Two index reads, independent of how long the audit history is:
        # the latest swap (for the gap) and how many fall inside the gap.
        last = self.store.last_automatic_swap(agent_key, scope)
        next_allowed = last + AUTO_MIN_GAP_S if last is not None else 0.0
        return {
            "agentKey": agent_key,
            "authScope": scope,
            # Automatic swaps inside the last minGapSec, not a lifetime count.
            "used": self.store.recent_automatic_swaps(agent_key, scope, since=now - AUTO_MIN_GAP_S),
            "minGapSec": int(AUTO_MIN_GAP_S),
            "nextAllowedAt": _now_iso(next_allowed) if next_allowed > now else None,
        }

    def _budget_retry_after(self, agent_key: str, auth_scope: str) -> float:
        info = self.budget(agent_key, auth_scope)
        nxt = _parse_iso(info["nextAllowedAt"])
        return max(0.0, nxt - self._now()) if nxt is not None else 0.0

    def _known_scopes(self, caps: dict[str, dict[str, Any]]) -> set[tuple[str, str]]:
        """Every (agentKey, resolved auth scope) a budget can be filed under:
        each declared provider scope of a slot vendor (a single-scope vendor
        resolves to ``kilo:kilo``, a whole-file one to its bare pool), plus
        whatever the audit table already holds."""
        out: set[tuple[str, str]] = set()
        for key, cap in caps.items():
            if not cap["hasSlots"] or not cap["supported"]:
                continue
            if cap["scopes"]:
                for scope in cap["scopes"]:
                    out.add((key, auth_scope_for_scope(key, scope)))
            else:
                out.add((key, cap["authScope"]))
        try:
            out.update(self.store.scopes_seen())
        except Exception:  # noqa: BLE001
            pass
        return out

    def state(self) -> dict[str, Any]:
        caps = capabilities()
        return {
            "policy": self.store.policy(),
            "auditDegraded": self.audit_degraded,
            # Half-finished swaps by agent: every switch of that agent is
            # refused (UNRECONCILED_STATE) until quota_failover.reconcile.
            "unreconciled": dict(self._unreconciled),
            "capabilities": caps,
            # Keyed by the RESOLVED pool the ledger counts under — the same
            # string a transaction's authScope carries — so a UI reading the
            # budget for a kilo switch looks up "kilo:kilo" and sees the swap
            # it just made, not a bare "kilo" that is forever at 0.
            "budget": {
                scope: self.budget(agent, scope) for agent, scope in sorted(self._known_scopes(caps))
            },
            "epochs": dict(self._epochs),
            # The account in use, when it ran out too: what a switch offered on
            # an incident about another account leaves from. One with quota left
            # is not named, and that switch stays refused.
            "currentSlots": {i.agent_key: slot for i in self.incidents.values()
                             if i.open and (slot := self._spent_current(i.agent_key))},
            "incidents": [i.to_dict() for i in self.incidents.values() if i.open],
            # Open (awaiting-confirmation / preparing / waiting-safe) and
            # committed-but-unsettled: a window that reconnects reads these
            # to resume waiting or to see a restart it must not repeat.
            "transactions": [
                t.to_dict() for t in self.transactions.values() if t.open or t.unsettled
            ],
            # Final states, newest first: the announcement stays readable after
            # ready / notify-stopped and a switch-back knows what to undo.
            "recentIncidents": [i.to_dict() for i in self._recent_incidents()],
            "recentTransactions": [
                t.to_dict() for t in self.transactions.values()
                if t.closed_at is not None and any(
                    t.incident_id == i.id for i in self._recent_incidents()
                )
            ],
        }

    def _recent_incidents(self) -> list[Incident]:
        self._prune_recent()
        closed = [i for i in self.incidents.values() if not i.open]
        closed.sort(key=lambda i: i.closed_at or 0.0, reverse=True)
        return closed[:RECENT_MAX]

    def _prune_recent(self) -> None:
        """Forget closed incidents past the retention window, with their
        transactions (the audit rows in the database stay)."""
        cutoff = self._now() - RECENT_RETENTION_S
        for incident in [i for i in self.incidents.values() if not i.open and (i.closed_at or 0) < cutoff]:
            for tid in incident.transaction_ids:
                tx = self.transactions.pop(tid, None)
                if tx is not None:
                    self._idempotency.pop(tx.idempotency_key, None)
            self.incidents.pop(incident.id, None)

    async def _broadcast_changed(self) -> None:
        self._watch_stuck()
        self._tell_confirmations()
        try:
            from . import app
            from .ipc import make_event

            await app.broadcast(make_event("quota_failover.changed", self.state()))
        except Exception:  # noqa: BLE001 — a broadcast failure never breaks the authority
            log.exception("quota_failover: broadcast failed")

    def _tell_confirmations(self) -> None:
        """Tell the confirmation listeners about each switch that started or
        stopped waiting for its new conversation since the last broadcast."""
        changed: list[Transaction] = []
        for tx_id in list(self._awaiting_told):
            tx = self.transactions.get(tx_id)
            if tx is None or tx.state != "awaiting-confirmation":
                self._awaiting_told.discard(tx_id)
                if tx is not None:
                    changed.append(tx)
        for tx in self.transactions.values():
            if tx.state == "awaiting-confirmation" and tx.id not in self._awaiting_told:
                self._awaiting_told.add(tx.id)
                changed.append(tx)
        for tx in changed:
            event = {
                "transactionId": tx.id, "agentKey": tx.agent_key,
                "fromSlotId": tx.from_slot_id, "toSlotId": tx.to_slot_id,
                "automatic": tx.automatic, "state": tx.state,
                "paneIds": sorted({str(p.get("paneId") or "") for p in tx.panes.values()} - {""}),
            }
            for listener in list(_confirmation_listeners):
                try:
                    asyncio.ensure_future(listener(dict(event))).add_done_callback(_listener_done)
                except Exception:  # noqa: BLE001 — a notice must never reach the switch
                    log.exception("quota_failover: a confirmation listener could not start")

    # ── reports → incidents ───────────────────────────────────────────────

    def _open_incident_for_scope(self, agent_key: str, auth_scope: str) -> Incident | None:
        for inc in self.incidents.values():
            if inc.open and inc.agent_key == agent_key and (
                scope_matches(inc.auth_scope, auth_scope) or scope_matches(auth_scope, inc.auth_scope)
            ):
                return inc
        return None

    def _current_slot(self, agent_key: str) -> str:
        from . import app

        return str(app.cli_profiles_store.list()["defaults"].get(agent_key) or DEFAULT_SLOT_ID)

    def _profile(self, agent_key: str, slot_id: str) -> dict[str, Any] | None:
        from . import app

        if slot_id == DEFAULT_SLOT_ID:
            return None
        profile = app.cli_profiles_store.get(slot_id)
        return profile if profile and profile.get("agentKey") == agent_key else None

    def _verify_signal(
        self, agent_key: str, slot_id: str, source: str, text: str,
        window_kind: str | None, *, pane_id: str = "", at: float | None = None,
    ) -> tuple[bool, str]:
        """Is this exhaustion report evidence the backend can stand behind?

        ``usage-window``: the backend's own per-account snapshot for that slot
        must show a binding window at 100 % (the renderer only points at it).
        ``cli-text``: the vendor must have declared exhaustion text patterns
        and the quoted text must match one. ``structured``: the pane's own
        recorded turn end carries a detail matching those patterns, was
        recorded near the report's time and after the pool's last swap.
        Anything else is recorded as an untrusted incident that only ever
        notifies."""
        if source == "structured":
            return self._verify_structured(agent_key, pane_id, at)
        if source == "usage-window":
            if snapshot_exhausted(self._reading(agent_key, slot_id), self._now()):
                return True, "usage-window"
            return False, "usage-window-disagrees"
        patterns = quota_text_patterns(agent_key)
        if not patterns:
            return False, "no-declared-detector"
        if not (text and any(p.search(text) for p in patterns)):
            return False, "text-did-not-match"
        last_commit = self._last_commit_at(agent_key)
        if at is not None and last_commit is not None and at <= last_commit:
            # Text seen before the pool last switched accounts was the
            # previous account's: it cannot speak for the one live now.
            return False, "cli-text-stale-epoch"
        return True, "cli-text"

    def _last_commit_at(self, agent_key: str) -> float | None:
        """Wall-clock time the pool last changed accounts: a committed swap of
        this module, or a switch made anywhere else (settings, a chat command,
        an agent), which moves the epoch the same way."""
        committed = max((tx.committed_at for tx in self.transactions.values()
                         if tx.agent_key == agent_key and tx.swapped and tx.committed_at is not None),
                        default=None)
        switched = self._last_switch_at.get(agent_key)
        if committed is None or switched is None:
            return committed if switched is None else switched
        return max(committed, switched)

    def _cli_text_contradicted(self, agent_key: str, auth_scope: str, slot_id: str,
                               errored_at: float | None = None) -> bool:
        """A ``cli-text`` report that would chain onto an earlier run (and so
        stop automatic switching) while the account's own usage reading, taken
        after the pool last switched, shows quota left. A pane resumed onto
        the new account repaints the previous one's limit message (12-08: an
        account at 62 % was chained as exhausted); the reading wins, unless the
        limit ended a turn of the pane after it was taken (``errored_at``): the
        reading can lag the limit by minutes, and a repaint ends no turn."""
        prior = self._open_incident_for_scope(agent_key, auth_scope)
        if prior is not None and self._supersedable(prior, slot_id):
            prior = None
        if prior is not None:
            chains = prior.outgoing_slot_id != slot_id
        else:
            chains = self._switched_onto(agent_key, auth_scope, slot_id) is not None
        if not chains:
            return False
        now = self._now()
        tier, _headroom, fetched_at = classify_candidate(self._reading(agent_key, slot_id), now=now)
        last_commit = self._last_commit_at(agent_key)
        if last_commit is not None and now - last_commit < CLI_TEXT_REPAINT_GRACE_S and tier != "exhausted":
            # Right after a switch, before the new account has a reading of
            # its own: the text is most likely the previous account's,
            # repainted by the resume. The usage poll reads the new account
            # next and opens the run itself if it really is spent.
            return True
        if tier != "fresh-headroom" or fetched_at is None:
            return False
        if errored_at is not None and errored_at > max(fetched_at, last_commit or 0.0):
            return False
        return last_commit is None or fetched_at >= last_commit

    def _reading(self, agent_key: str, slot_id: str) -> dict[str, Any] | None:
        """The account's own usage reading, from after its last sign-in."""
        from .usage_service import service

        snap = service.account_snapshots.get(agent_key, {}).get(slot_id)
        if snap is None and slot_id == self._current_slot(agent_key):
            snap = service.snapshots.get(agent_key)
        return None if service.unread.get((agent_key, slot_id)) else snap

    def _slot_tier(self, agent_key: str, slot_id: str) -> str:
        """``classify_candidate``'s tier for the account's own usage reading."""
        return classify_candidate(self._reading(agent_key, slot_id), now=self._now())[0]

    def _read_spent(self, agent_key: str, slot_id: str) -> bool:
        """Its reading says the account ran out, one taken since Navide started:
        until then the account may have been signed in to with another login."""
        from .usage_service import service

        return (agent_key, slot_id) not in service.unread and self._slot_tier(agent_key, slot_id) == "exhausted"

    def _spent_current(self, agent_key: str) -> str | None:
        """The account in use, if it ran out."""
        slot_id = self._current_slot(agent_key)
        return slot_id if self._read_spent(agent_key, slot_id) or self._spent_since(agent_key, slot_id) else None

    def _note_ran_out(self, agent_key: str, slot_id: str, at: float, resets_at: float | None,
                      window_kind: str | None) -> None:
        last = self._ran_out.get((agent_key, slot_id))
        if last is not None and at < last[0]:
            return
        if resets_at is None or resets_at <= at:
            # Said without a (sensible) reset: one already known still holds.
            resets_at = last[1] if last is not None and last[1] is not None and last[1] > at else None
        self._ran_out[(agent_key, slot_id)] = (at, resets_at, window_kind)

    def _ran_out_reset(self, agent_key: str, slot_id: str) -> tuple[float, float | None]:
        """When the account reported running out, and when that window resets:
        as reported, or as the account's reading has it for the window named.
        None when neither says; never another window's reset (a week's for a
        spent five hours)."""
        at, resets_at, window_kind = self._ran_out[(agent_key, slot_id)]
        if resets_at is None:
            resets_at = self._window_reset(agent_key, slot_id, window_kind, at)
        return at, resets_at

    def _window_reset(self, agent_key: str, slot_id: str, window_kind: str | None, at: float) -> float | None:
        """The next reset after ``at`` that the account's reading has for that window."""
        return next((
            t for w in _binding_windows(self._reading(agent_key, slot_id)) if w.get("kind") == window_kind
            and (t := _parse_iso(w.get("resetsAt"))) is not None and t > at
        ), None) if window_kind else None

    def _ran_out_state(self, agent_key: str, slot_id: str) -> str | None:
        """"spent": the account reported running out, its reset has not passed
        and no later reading shows quota. The reading from before that still
        shows some; with the reads failing, a run took it at its word and moved
        between two spent accounts every ten minutes.
        "unsure": the same with no reset known, and long enough ago to try."""
        if (agent_key, slot_id) not in self._ran_out:
            return None
        at, resets_at = self._ran_out_reset(agent_key, slot_id)
        now = self._now()
        if resets_at is not None and resets_at <= now:
            return None
        tier, _headroom, read_at = classify_candidate(self._reading(agent_key, slot_id), now=now)
        if tier not in ("exhausted", "unknown") and read_at is not None and read_at > at:
            return None
        return "unsure" if resets_at is None and now >= at + RAN_OUT_NO_RESET_S else "spent"

    def _spent_since(self, agent_key: str, slot_id: str) -> bool:
        return self._ran_out_state(agent_key, slot_id) == "spent"

    def known_spent(self, agent_key: str, slot_id: str) -> bool:
        """Whether the account surely ran out, which is what an API key that
        charges waits for: its last reading says so until the reset, also when
        newer reads fail, or its CLI said so (``_own_word``) and the reset is
        known and ahead. With no reset known it may be back."""
        if self._read_spent(agent_key, slot_id):
            return True
        word = self._own_word(agent_key, slot_id)
        return word is not None and word[1] is not None

    def surely_ran_out(self, agent_key: str, slot_id: str) -> bool:
        """``known_spent`` for the account a run is about, which just ran out:
        its CLI saying so is enough without a reset."""
        return self._read_spent(agent_key, slot_id) or self._own_word(agent_key, slot_id) is not None

    def out_for_key(self, incident: Incident) -> bool:
        """Whether an API key may be paid for in place of the run's account."""
        return self._still_out(incident) and self.surely_ran_out(incident.agent_key, incident.outgoing_slot_id)

    def _own_word(self, agent_key: str, slot_id: str) -> tuple[float, float | None] | None:
        """When the account's CLI itself said the account ran out, and the
        reset, while that holds. What a pane shows is not enough: it may quote
        or reprint an old message. Its own log must hold that error as the end
        of a turn, written within ``STRUCTURED_MATCH_WINDOW_S`` of the report
        and since the last switch before it, the last sign-in and Navide's
        start: a resumed pane reprints an older one. The log can be read later
        than the screen, so it is asked for here, not when the report came."""
        from . import app
        from .usage_service import service

        since = max(self._started_at, self._known_since(agent_key, slot_id))
        said = self._said.get((agent_key, slot_id), {})
        for pane_id, (at, resets_at, window_kind, switched) in list(said.items()):
            end = (app.pane_activity(pane_id) or {}).get("error_end") or {}
            wall = end.get("wall")
            if (wall is None or wall < since or abs(wall - at) > STRUCTURED_MATCH_WINDOW_S
                    or (switched is not None and wall <= switched)
                    or not _whole_account_limit(agent_key, str(end.get("text") or ""))):
                continue
            del said[pane_id]
            if at >= self._said_sure.get((agent_key, slot_id), (0.0, None, None))[0]:
                self._said_sure[(agent_key, slot_id)] = (at, resets_at, window_kind)
        if (agent_key, slot_id) not in self._said_sure:
            return None
        at, resets_at, window_kind = self._said_sure[(agent_key, slot_id)]
        if resets_at is None or resets_at <= at:
            resets_at = None if (agent_key, slot_id) in service.unread else self._window_reset(
                agent_key, slot_id, window_kind, at)
        now = self._now()
        if (resets_at if resets_at is not None else at + RAN_OUT_NO_RESET_S) <= now:
            return None
        tier, _headroom, read_at = classify_candidate(self._reading(agent_key, slot_id), now=now)
        if tier not in ("exhausted", "unknown") and read_at is not None and read_at > at:
            return None
        return at, resets_at

    def _pane_started_at(self, pane_id: str) -> float | None:
        """Wall-clock time the pane's live terminal (its running CLI process)
        started, or None for a pane with no live terminal or no start time."""
        from . import app

        if not pane_id:
            return None
        for tid, owner in list(app._PTY_OWNERS.items()):  # noqa: SLF001
            lookup = getattr(getattr(owner, "terminals", None), "get", None)
            term = lookup(tid) if callable(lookup) else None
            if term is None or getattr(term, "closed", False) or getattr(term, "pane_id", None) != pane_id:
                continue
            started = float(getattr(term, "started_monotonic", 0.0) or 0.0)
            if started <= 0.0:
                return None
            return self._now() - max(0.0, time.monotonic() - started)
        return None

    def _cli_text_repaint_reason(self, agent_key: str, slot_id: str, pane_id: str, at: float | None) -> str | None:
        """Limit text a pane shows within CLI_TEXT_REPAINT_GRACE_S of the
        account it runs on taking over is a repaint of what its session showed
        before: a resumed Claude Code reprints the conversation, the previous
        account's limit message with it. Two moments count: the pool switching
        onto ``slot_id`` (any switch, manual or automatic, chained or not —
        12-14 18:25:50, 2 s after a manual switch), and the pane's own process
        starting (a rebuild or resume minutes after the switch — 12-14
        11:29:50). Believed all the same when the account's own reading says
        it is spent; otherwise the usage poll, which reads the account next,
        opens the run itself if it really is. None: not a repaint."""
        from .profiles_store import SUPPORTED_AGENT_KEYS

        if at is None or agent_key not in SUPPORTED_AGENT_KEYS:
            return None
        reason = None
        last_switch = self._last_commit_at(agent_key)
        if (last_switch is not None and at - last_switch < CLI_TEXT_REPAINT_GRACE_S
                and slot_id == self._current_slot(agent_key)):
            reason = "cli-text-switch-grace"
        else:
            started = self._pane_started_at(pane_id)
            if started is not None and at - started < CLI_TEXT_REPAINT_GRACE_S:
                reason = "cli-text-pane-repaint"
        if reason is None or self._slot_tier(agent_key, slot_id) == "exhausted":
            return None
        return reason

    def cli_text_repaint(self, agent_key: str, slot_id: str, *, pane_id: str = "", at: float | None = None,
                         errored_at: float | None = None) -> bool:
        """Whether a pane's limit message attributed to ``slot_id`` must not
        stamp the quota ledger (tokens.quota_exhausted): the pane's running
        process is on another account, the text is a repaint right after a
        switch or the pane's own start (``_cli_text_repaint_reason``), or it
        is judged a repaint of another account's (``_cli_text_contradicted``)."""
        running = self._running_account(pane_id)
        if running is not None and running != slot_id:
            return True
        if self._cli_text_repaint_reason(agent_key, slot_id, pane_id, at) is not None:
            return True
        since = self._known_since(agent_key, slot_id)
        if since and pane_id and (self._pane_started_at(pane_id) or 0.0) <= since:
            return True  # its CLI may still run on the login from before the sign-in
        auth_scope = auth_scope_for(agent_key, self._profile(agent_key, slot_id))
        return self._cli_text_contradicted(agent_key, auth_scope, slot_id, errored_at)

    def _verify_structured(self, agent_key: str, pane_id: str, at: float | None) -> tuple[bool, str]:
        from . import app

        patterns = quota_text_patterns(agent_key)
        if not patterns:
            return False, "no-declared-detector"
        activity = app.pane_activity(pane_id) if pane_id else None
        if activity is None or activity.get("event_type") != "turn_complete":
            return False, "no-recorded-turn-end"
        detail = str(activity.get("detail") or "")
        if not detail or not any(p.search(detail) for p in patterns):
            return False, "detail-did-not-match"
        ts = float(activity.get("ts_monotonic") or 0.0)
        if at is not None:
            # Map the report's wall-clock stamp onto the monotonic clock the
            # activity store uses and require the two to be close.
            report_mono = time.monotonic() - max(0.0, self._now() - at)
            if abs(ts - report_mono) > STRUCTURED_MATCH_WINDOW_S:
                return False, "turn-end-too-old"
        last_commit = self._last_commit_monotonic.get(agent_key)
        if last_commit is not None and ts <= last_commit:
            # A turn that ended before the pool last switched accounts is the
            # previous account's exhaustion; it cannot open an incident on the
            # one live now.
            return False, "structured-stale-epoch"
        return True, "structured"

    @staticmethod
    def _running_account(pane_id: str) -> str | None:
        """The account the pane's running process was started on, as its live
        terminal records it (the spawn writes ``profile_id`` / the account dir
        and nothing rewrites it for the life of the process). That is who the
        CLI is spending, whatever the pane's bookkeeping pin says: the pin can
        name an account the pane left days ago, or one since deleted. None for
        a pane with no live terminal or one that records no account (the
        history answers those)."""
        if not pane_id:
            return None
        try:
            from .mcp_server.pane_accounts import _account_dir_profile

            account, _fixed = _account_dir_profile(pane_id)
        except Exception:  # noqa: BLE001 — attribution falls back to the history
            return None
        return account or None

    @staticmethod
    def _pane_fixed(pane_id: str) -> bool:
        """The pane's live terminal runs fixed in its account's own folder."""
        try:
            from .mcp_server.pane_accounts import _account_dir_profile

            return _account_dir_profile(pane_id)[1]
        except Exception:  # noqa: BLE001 — unknown reads as following
            return False

    async def report(self, payload: dict[str, Any], *, _slot_id: str | None = None) -> tuple[Incident, bool]:
        from . import app
        from .pane_account_history import UNKNOWN_PROFILE_ID
        from .profiles_store import SUPPORTED_AGENT_KEYS

        agent_key = str(payload.get("agent_key") or "")
        pane_id = str(payload.get("pane_id") or "")
        signal = str(payload.get("signal") or "")
        source = str(payload.get("source") or "")
        idem = str(payload.get("idempotency_key") or "")
        if signal != TRUSTED_SIGNAL:
            # Classified, never acted on: the renderer gets the class back for
            # its notice, and no incident (so no candidate, no retry) exists.
            raise FailoverRefused(
                "BAD_SIGNAL", f"{signal!r} is not a quota exhaustion signal",
                {"accepted": [TRUSTED_SIGNAL],
                 "classified": signal if signal in NON_QUOTA_SIGNALS else "unknown",
                 "action": "notify-only"},
            )
        if source not in REPORT_SOURCES:
            raise FailoverRefused("BAD_REQUEST", f"unknown report source: {source!r}")
        from .cli_vendors.registry import VENDORS

        if agent_key not in VENDORS:
            raise FailoverRefused("BAD_REQUEST", f"unknown vendor: {agent_key!r}")
        now = self._now()
        at = _parse_iso(payload.get("at")) or now
        errored_at = _parse_iso(payload.get("errored_at"))
        resets_at = _parse_iso(payload.get("resets_at"))
        window_kind = str(payload.get("window_kind") or "") or None
        workspace_path = str(payload.get("workspace_path") or "")

        # Attribution: the account the pane was pinned to when it saw the
        # message — a late signal from an old pane must not land on a default
        # that has since moved on.
        slot_id = app.pane_account_history.profile_at(pane_id, at) if pane_id else UNKNOWN_PROFILE_ID
        attribution = "pane-history"
        running = self._running_account(pane_id) if agent_key in SUPPORTED_AGENT_KEYS else None
        if _slot_id is not None:
            # The usage poll's own reading of the active account.
            slot_id, attribution = _slot_id, "usage-poll"
        elif running is not None:
            slot_id, attribution = running, "terminal"
        if slot_id == UNKNOWN_PROFILE_ID:
            if agent_key in SUPPORTED_AGENT_KEYS:
                attribution = "unknown"
            else:
                # A vendor without accounts has exactly one — the default.
                slot_id = DEFAULT_SLOT_ID
                attribution = "single-account"
        if (source == "usage-window" and payload.get("pin_release") is True
                and agent_key == "claude" and pane_id and attribution == "terminal"
                and self.policy_mode() == "auto"
                and slot_id != self._current_slot(agent_key) and self._pane_fixed(pane_id)):
            # A pane fixed to its own account, not the active one, whose
            # account ran out: no switch reaches it and none is needed — under
            # the automatic policy the window puts that pane back on the active
            # account. Opening a run here chained one per pane and tried to
            # move the pool off a usable account (12-21, six chained-exhaustion
            # runs). Only when the window says it will move this pane
            # (pin_release: claude, automatic policy, a local pane it can
            # rebuild): otherwise nothing moves the pane, so the run opens and
            # the user is told as before.
            raise FailoverRefused(
                "PANE_FIXED", "the pane is fixed to a spent account that is not the active one",
                {"slotId": slot_id, "action": "release-pin"},
            )
        profile = self._profile(agent_key, slot_id) if attribution != "unknown" else None
        auth_scope = auth_scope_for(agent_key, profile)
        epoch = self.epoch(agent_key)
        trusted, why = (False, "unattributed")
        if attribution != "unknown":
            trusted, why = self._verify_signal(
                agent_key, slot_id, source, str(payload.get("text") or ""), window_kind,
                pane_id=pane_id, at=at,
            )
        if trusted and source == "cli-text":
            repaint = self._cli_text_repaint_reason(agent_key, slot_id, pane_id, at)
            if repaint is not None:
                trusted, why = False, repaint
            elif self._cli_text_contradicted(agent_key, auth_scope, slot_id, errored_at):
                trusted, why = False, "cli-text-usage-has-headroom"
        ran_out_now = trusted and not self.cli_text_repaint(
            agent_key, slot_id, pane_id=pane_id, at=at, errored_at=errored_at)
        if errored_at is not None:
            if not (ran_out_now and await self._login_to_go_to(agent_key, auth_scope, slot_id, pane_id, errored_at)):
                raise FailoverRefused(
                    "READING_FIRST", "no other login has quota: the account's own reading decides", {"slotId": slot_id})
            ran_out_now = False  # nothing is noted before the switch: see _commit_once
        if ran_out_now and not (window_kind or "").split(":", 1)[0].endswith("-model"):
            self._note_ran_out(agent_key, slot_id, at, resets_at, window_kind)
            if source == "cli-text" and pane_id:
                self._said.setdefault((agent_key, slot_id), {})[pane_id] = (
                    at, resets_at, window_kind, self._last_commit_at(agent_key))
            elif source == "structured":
                self._said_sure[(agent_key, slot_id)] = (at, resets_at, window_kind)
        # Only an exact reset time stamps, and only past the same repaint
        # checks tokens.quota_exhausted asks: a trusted structured report is
        # not screened for a repaint above, and a wrong stamp vetoes the
        # account until a newer reading lands (12-14 / 12-17 no-candidate).
        if ran_out_now and payload.get("reset_precision") == "exact":
            try:
                updated = await asyncio.to_thread(
                    app.quota_ledger.mark_exhausted, agent_key, slot_id, at, resets_at,
                    window_kind=window_kind, reset_precision="exact",
                )
            except Exception:  # noqa: BLE001 — the ledger is bookkeeping, not the decision
                updated = []
            for kind in updated:
                from .ipc import make_event

                await app.broadcast(make_event("tokens.quota_cycles_changed", {
                    "agent_key": agent_key, "profile_id": slot_id, "window_kind": kind,
                }))

        if not trusted:
            # Unverified notices cannot chain/close an authoritative incident
            # or poison the tried set that drives later candidate selection.
            incident = next((inc for inc in self.incidents.values()
                             if not inc.trusted and inc.agent_key == agent_key
                             and inc.outgoing_slot_id == slot_id and idem in inc.reports), None) if idem else None
            created = incident is None
            if incident is None:
                incident = Incident(agent_key=agent_key, auth_scope=auth_scope, outgoing_slot_id=slot_id,
                                    epoch=epoch, now=now, trusted=False, attribution=attribution,
                                    resets_at=resets_at, window_kind=window_kind, auto_allowed=False)
                incident.reason, incident.closed_at = why, now
                if why in REPAINT_REASONS:
                    # Every pane a switch restarts may show one: kept, they
                    # push the real runs out of the RECENT_MAX closed ones.
                    log.info("quota_failover: old limit text from pane %s on %s:%s ignored (%s)",
                             pane_id, agent_key, slot_id, why)
                    return incident, True
                self.incidents[incident.id] = incident
            if idem:
                incident.reports.add(idem)
            if pane_id:
                incident.panes[pane_id] = workspace_path
            if (created and why == "no-declared-detector" and self.policy_mode() == "auto"
                    and self._open_incident_for_scope(agent_key, auth_scope) is None
                    and self._slot_tier(agent_key, slot_id) not in ("exhausted", "fresh-headroom")):
                # A CLI whose words the backend cannot check: nothing switches,
                # and with no reading either nothing else would tell the user.
                self._notify_stuck(incident, why, now, final=False, about=[slot_id])
            await self._broadcast_changed()
            return incident, created
        from . import api_key_accounts

        # 0.2.59 opened no run for this (PANE_FIXED above): with a key active the
        # window moves the pane no more, and the run is about no other pane.
        only_itself = (source == "usage-window" and agent_key == "claude" and bool(pane_id)
                       and self._pane_fixed(pane_id) and api_key_accounts.is_active_claude_key(self))
        prior = self._open_incident_for_scope(agent_key, auth_scope)
        created = False
        if prior is not None and self._supersedable(prior, slot_id):
            # The earlier run stopped before it ever proposed a switch (it was
            # filed under an account that is not the active one, or found no
            # target then). The active account running out is not a chain
            # from it: it gets its own run, with its own automatic attempt.
            log.info("quota_failover: incident %s (%s) superseded by exhaustion of active %s",
                     prior.id, prior.outgoing_slot_id, slot_id)
            self._close_incident(prior, "notify-stopped", "superseded", now)
            prior = None
        current = self._current_slot(agent_key)
        if prior is not None and (prior.outgoing_slot_id == slot_id or slot_id != current and (
                prior.outgoing_slot_id == current and self.policy_mode() == "auto"
                or prior.state in ("waiting-safe", "switching", "settling"))):
            # The same account running out again — including a window's late
            # report of the exhaustion that was already switched away from
            # (its epoch moved, the account did not) — is the same incident.
            # So is a pane still on an account the pool left earlier, while
            # the run for the account it is on now is open: that run moves
            # the pane too, and must not end for it. Only under the automatic
            # policy: with no switch to come, each account is told on its own.
            incident = prior
            if idem and idem in incident.reports:
                return incident, False
            if incident.unasked and pane_id and not only_itself:
                # 0.2.59 opened a run for this report, which could use the key
                # unless it chained or came within the spacing.
                incident.unasked = False
                incident.no_key = (self._switched_onto(agent_key, auth_scope, slot_id) is not None
                                   or self._budget_retry_after(agent_key, auth_scope) > 0)
        else:
            tried: set[str] = set()
            exhausted: set[str] = set()
            auto_allowed = trusted
            chained_from = prior or self._switched_onto(agent_key, auth_scope, slot_id)
            if chained_from is not None:
                # Exhaustion on a different account while the earlier incident
                # is unresolved, or on the very account an earlier run switched
                # onto: the run continues, it does not start over, and the
                # tried and exhausted sets carry over. Under the automatic
                # policy it goes on to the next account with quota: it
                # stops only when every account is spent. An account that ran out is not "tried": once its
                # reading shows quota again it is a candidate like any other.
                tried = set(chained_from.tried)
                exhausted = set(chained_from.exhausted)
                auto_allowed = self.policy_mode() == "auto"
                if chained_from.open:
                    self._close_incident(chained_from, "notify-stopped", "chained-exhaustion", now)
            prior = chained_from
            tried_at = dict(chained_from.tried_at) if chained_from is not None else {}
            incident = Incident(
                agent_key=agent_key, auth_scope=auth_scope, outgoing_slot_id=slot_id,
                epoch=epoch, now=now, trusted=trusted, attribution=attribution,
                resets_at=resets_at, window_kind=window_kind, auto_allowed=auto_allowed,
                tried=tried, exhausted=exhausted,
            )
            incident.tried_at = tried_at
            incident.early = errored_at is not None and not self._read_spent(agent_key, slot_id)
            if chained_from is not None or only_itself:
                self._key_stops_here(incident)
                incident.unasked = incident.no_key and chained_from is None
            if not trusted:
                incident.reason = why
            elif prior is not None and not auto_allowed:
                incident.state = "notify-stopped"
                incident.reason = "chained-exhaustion"
            from .usage_service import service

            incident.note_usage(_used_by_window(service.account_snapshots.get(agent_key, {}).get(slot_id), now))
            self.incidents[incident.id] = incident
            created = True
        if idem:
            incident.reports.add(idem)
        if pane_id:
            incident.panes[pane_id] = workspace_path
        incident.updated_at = now

        if created:
            log.info("quota_failover: incident %s opened for %s:%s (%s, %s, auto=%s)",
                     incident.id, agent_key, slot_id, source, attribution, incident.auto_allowed)
        if created and incident.auto_allowed and self.policy_mode() == "auto":
            await self._try_automatic(incident)
        await self._broadcast_changed()
        return incident, created

    async def _login_to_go_to(self, agent_key: str, auth_scope: str, slot_id: str, pane_id: str,
                              errored_at: float) -> bool:
        """Whether a pane that ran out ahead of its account's reading may move
        the pool now: its own log holds that error, newer than the reading, and
        another login is read to have quota. If not, the report changes nothing."""
        from . import api_key_accounts, app

        end = (app.pane_activity(pane_id) or {}).get("error_end") or {}
        wall = end.get("wall") or 0.0
        _tier, _headroom, read_at = classify_candidate(self._reading(agent_key, slot_id), now=self._now())
        if (agent_key != "claude" or abs(wall - errored_at) > 1.0 or wall <= (read_at or 0.0)
                or wall < max(self._started_at, self._known_since(agent_key, slot_id))
                or not _whole_account_limit(agent_key, str(end.get("text") or ""))
                or self.policy_mode() != "auto" or slot_id != self._current_slot(agent_key)
                or self._budget_retry_after(agent_key, auth_scope) > 0):
            return False
        prior = self._open_incident_for_scope(agent_key, auth_scope)
        if prior is not None:
            return prior.early and prior.outgoing_slot_id == slot_id  # another pane of the same run
        try:
            ranked = await self.candidates(agent_key)
        except Exception as err:  # noqa: BLE001 - no login is known to have quota
            log.warning("quota_failover: candidates unavailable (%s)", type(err).__name__)
            return False
        return any(map(self._has_quota, api_key_accounts.switch_targets(agent_key, ranked)))

    @staticmethod
    def _has_quota(row: dict[str, Any]) -> bool:
        return row["excluded"] is None and row["tier"] == "fresh-headroom" and not row.get("lastTry")

    def _supersedable(self, prior: Incident, slot_id: str) -> bool:
        """An open run that stopped before it ever proposed a switch, filed
        under another account, while ``slot_id`` — the active account — ran
        out: that exhaustion gets a run of its own instead of chaining."""
        return (prior.outgoing_slot_id != slot_id and not prior.transaction_ids
                and prior.state == "notify-stopped"
                and slot_id == self._current_slot(prior.agent_key))

    def _switched_onto(self, agent_key: str, auth_scope: str, slot_id: str) -> Incident | None:
        """The most recent incident (open or retained) whose committed
        transaction moved the pool onto ``slot_id`` — the account now reported
        exhausted was a switch target, so this exhaustion chains onto that run
        rather than opening a fresh one."""
        best: Incident | None = None
        for incident in self.incidents.values():
            if incident.agent_key != agent_key:
                continue
            if not (scope_matches(incident.auth_scope, auth_scope)
                    or scope_matches(auth_scope, incident.auth_scope)):
                continue
            if any(
                self.transactions[t].swapped and self.transactions[t].to_slot_id == slot_id
                for t in incident.transaction_ids if t in self.transactions
            ) and (best is None or incident.updated_at > best.updated_at):
                best = incident
        return best

    async def _try_automatic(self, incident: Incident) -> None:
        """One automatic attempt per incident. Every refusal is recorded on
        the incident as ``notify-stopped`` with the reason; nothing retries."""
        cap = capability(incident.agent_key)
        if cap["switchMode"] not in ("hot", "restart"):
            self._stop_incident(incident, "unsupported" if not cap["supported"] else "manual-only")
            return
        if not self._platform_supported(cap):
            self._stop_incident(incident, "platform-unsupported")
            return
        if not cap.get("hasIdentity", True):
            self._stop_incident(incident, "identity-unknown")
            return
        if cap["switchMode"] == "restart" and cap["resume"] != "native":
            self._stop_incident(incident, "no-resume")
            return
        # An account an earlier part of the run switched to is judged by its
        # own reading now: with quota again it is a candidate (without it a run
        # could stop, or pay for an API key, while a subscription is usable),
        # and spent, its reset is waited for like any other's.
        incident.tried = {s for s in incident.tried if self._slot_tier(incident.agent_key, s) in ("unknown", "exhausted")
                          and not self._read_spent(incident.agent_key, s)}
        try:
            ranked = await self.candidates(incident.agent_key)
        except FailoverRefused as refused:
            self._stop_incident(incident, refused.code.lower())
            return
        except Exception as err:  # noqa: BLE001 — no account is known to be out, or to have quota
            if incident.agent_key != "claude":
                raise
            log.warning("quota_failover: candidates unavailable (%s)", type(err).__name__)
            self._key_stops_here(incident)
            self._stop_incident(incident, "no-candidate")
            self._look_again(incident)
            return
        expected_current = incident.outgoing_slot_id
        current = self._current_slot(incident.agent_key)
        from . import api_key_accounts

        if (incident.outgoing_slot_id != current and incident.agent_key == "claude"
                and api_key_accounts.is_active_claude_key(self)):
            await api_key_accounts.move_left_behind(self, incident)
            return
        if incident.outgoing_slot_id != current:
            # The run is for an account the pool already left: panes a switch
            # did not restart still run on it. The active account is never a
            # candidate, so this stopped on "no-candidate" with the active
            # account at 90 % (12-17 09:58). With the active account usable
            # those panes join it; with it spent too, the pool moves on to the
            # next account in the user's order, and the panes with it.
            if await self._slot_usable(incident.agent_key, current, ranked):
                if incident.panes and api_key_accounts.is_api_key(self._profile(incident.agent_key, current)):
                    # The user made a key active. Only they put a pane that
                    # ran out on it: this one stays, and they are told.
                    incident.all_spent = False
                    others = [c for c in ranked if c["excluded"] is None and not api_key_accounts.is_api_key(
                        self._profile(incident.agent_key, c["slotId"]))]
                    self._stop_incident(incident, "left-on-spent" if others else "no-candidate")
                    return
                if await self._move_to_current(incident, current):
                    return
                # Nothing on the spent account follows the active one (the
                # panes left there are fixed to it; the window moves those
                # itself). The active account has quota: the pool stays.
                # Switching it here would carry every following pane off a
                # usable account, and ``expected_current`` still names the
                # spent one, so the switch is refused as stale anyway (12-21).
                log.info("quota_failover: incident %s (%s:%s): active %s has quota, pool stays",
                         incident.id, incident.agent_key, incident.outgoing_slot_id, current)
                self._close_incident(incident, "notify-stopped", "current-usable", self._now())
                return
            else:
                expected_current = current
        key_waits, incident.key_held = False, []
        tried = self._tried(incident) | incident.failed
        eligible = [c for c in ranked if c["excluded"] is None and c["slotId"] not in tried]
        eligible = api_key_accounts.switch_targets(incident.agent_key, eligible)
        if incident.early:
            eligible = [c for c in eligible if self._has_quota(c)]
            if not eligible:
                self._stop_incident(incident, "no-candidate")
                return
        if eligible and api_key_accounts.key_must_wait(self, incident, eligible[0]["slotId"], ranked):
            # Only a key is left, and some login has quota or may have.
            eligible, key_waits = [], True
        if (not eligible or eligible[0].get("lastTry")) and self._reread_first(incident, ranked):
            return
        if not eligible:
            if incident.failed:
                self._stop_incident(incident, "swap-failed")
                return
            if await api_key_accounts.take_over(self, incident):
                return
            # Why each account was passed over: slot ids, reasons and tiers
            # only, so a "no-candidate" stop can be explained afterwards.
            log.info("quota_failover: incident %s (%s:%s) candidates: %s",
                     incident.id, incident.agent_key, incident.outgoing_slot_id,
                     ", ".join(
                         f"{c['slotId']}={c['excluded'] or ('tried' if c['slotId'] in tried else 'eligible')}"
                         f"/{c['tier']}/{c['loginState']}"
                         for c in ranked
                     ) or "none")
            self._note_all_spent(incident, ranked)
            self._stop_incident(incident, "no-candidate")
            self._wait_for_reset(incident, ranked)
            if key_waits:
                self._look_again(incident)
            return
        target = eligible[0]
        if target["tier"] == "unknown" and any(
            c["tier"] == "unknown" for c in eligible[1:]
        ):
            # An unknown candidate may be the incident's single attempt; there
            # is nothing to choose between several of them.
            pass
        try:
            await self.begin_switch({
                "agent_key": incident.agent_key,
                "to_slot_id": target["slotId"],
                "incident_id": incident.id,
                "expected_current_slot_id": expected_current,
                "expected_epoch": incident.epoch,
                # A second try of an account is a switch of its own.
                "idempotency_key": f"auto:{incident.id}:{target['slotId']}"
                                   + (f":{incident.tried_at[target['slotId']]:.0f}"
                                      if target["slotId"] in incident.tried_at else ""),
                "automatic": True,
            }, _internal=True)
        except FailoverRefused as refused:
            if refused.details.get("excluded") == "exhausted":
                # It ran out since the ranking: on to the next account.
                await self._go_on(incident)
                return
            self._stop_incident(incident, refused.code.lower())

    def _reread_first(self, incident: Incident, ranked: list[dict[str, Any]]) -> bool:
        """No account can be used on what is known, and some reading is older
        than the account's report of running out: ask for new ones, once a
        run, and look again when they are in or the wait has passed:
        ``REREAD_WAIT_S``, or ``REREAD_BEFORE_KEY_S`` where an API key would be
        paid for next (it is not left by itself once a login has quota).
        Only claude: of any other CLI just the active account is ever read."""
        from . import api_key_accounts
        from .usage_service import service

        slots = [
            row["slotId"] for row in ranked
            if row.get("lastTry") or (row["excluded"] in ("exhausted", "tried")
                                      and self._slot_tier(incident.agent_key, row["slotId"]) != "exhausted")
        ]
        if incident.reread or not slots or incident.agent_key != "claude" or not service.enabled:
            return False
        if self._budget_retry_after(incident.agent_key, incident.auth_scope) > 0:
            self._key_stops_here(incident)
        incident.reread = True
        incident.rereading = dict.fromkeys(slots, self._now())
        for slot_id in slots:
            service.request_refresh(provider="claude", slot_id=slot_id)
        key_next = not incident.no_key and api_key_accounts.key_to_take_over(self, incident)
        self._arm_timer(f"reread:{incident.id}", REREAD_BEFORE_KEY_S if key_next else REREAD_WAIT_S)
        log.info("quota_failover: incident %s asks for new quota readings of %s", incident.id, ", ".join(slots))
        return True

    async def _reread_done(self, incident: Incident) -> None:
        self._disarm_timer(f"reread:{incident.id}")
        incident.rereading = {}
        await self._go_on(incident, reread=True)
        await self._broadcast_changed()

    @staticmethod
    def _key_stops_here(incident: Incident) -> None:
        """0.2.59 ended the run here: what it goes on to now is a login. Of
        claude only until the user decides (``KEY_USED_PAST_0259``)."""
        from . import api_key_accounts

        if incident.agent_key != "claude" or not api_key_accounts.KEY_USED_PAST_0259:
            incident.no_key = True

    async def _go_on(self, incident: Incident, *, reread: bool = False) -> None:
        """The run looks for its next account, unless it was ended meanwhile:
        cancelled, automatic turned off, or the account switched by hand.
        ``reread``: it only waited for new readings, no account was tried."""
        if not incident.open or incident.state != "detected":
            return
        if self.policy_mode() != "auto":
            self._settle_stopped(incident, "policy-changed", self._now())
        elif incident.epoch != self.epoch(incident.agent_key):
            self._settle_stopped(incident, "stale-state", self._now())
        else:
            if not reread:
                self._key_stops_here(incident)
            await self._try_automatic(incident)

    def _tried(self, incident: Incident) -> set[str]:
        """The accounts the run does not go to again. A claude one counts for
        as long as automatic switches are spaced: it may have quota, and an API
        key that charges is only for when every login is out."""
        since = self._now() - AUTO_MIN_GAP_S
        return {slot for slot in incident.tried if incident.tried_at.get(slot, math.inf) > since}

    async def _slot_usable(self, agent_key: str, slot_id: str, ranked: list[dict[str, Any]]) -> bool:
        """Signed in, its own reading not spent and no un-reset ledger stamp
        newer than that reading: the account can take panes."""
        row = next((r for r in ranked if r["slotId"] == slot_id), None)
        if row is None or row["loginState"] != "ok" or self._slot_tier(agent_key, slot_id) == "exhausted":
            return False
        snap = self._reading(agent_key, slot_id)
        vetoed = await asyncio.to_thread(self._ledger_vetoes, agent_key, [slot_id], {slot_id: snap})
        return slot_id not in vetoed

    def _panes_left_on(self, incident: Incident, *, fixed: bool = False) -> list[str]:
        """The panes still running on the incident's spent account that an
        account switch moves, not the ones fixed to their own account unless
        ``fixed``."""
        spent = incident.outgoing_slot_id
        asked = {"", self._current_slot(incident.agent_key), *([spent] if fixed else [])}
        sources = ("vault", "account-dir") if fixed else ("vault",)
        return [
            row["paneId"] for row in self._affected_terminals(incident.auth_scope)
            if row.get("paneId") and row.get("credentialSource") in sources
            and self._running_account(row["paneId"]) == spent
            and self._spawn_request(row["termId"]) in asked
            and not (fixed and self._runs_elsewhere(row["termId"]))
        ]

    def _runs_elsewhere(self, term_id: str) -> bool:
        """The terminal's CLI runs on another host or in a container, on an
        account that is signed in there."""
        owner = self._owner_of(term_id)
        term = owner.terminals.get(term_id) if owner is not None else None
        metadata = getattr(term, "metadata", None) or {}
        return bool(metadata.get("remote") or metadata.get("ssh_remote"))

    def _still_out(self, incident: Incident) -> bool:
        """Whether the run's account is still known to be out: its reading says
        so, or none since the run began says otherwise and it has not reset."""
        from .usage_service import service

        tier = self._slot_tier(incident.agent_key, incident.outgoing_slot_id)
        if tier == "exhausted":
            return True
        snap = service.account_snapshots.get(incident.agent_key, {}).get(incident.outgoing_slot_id) or {}
        if tier == "fresh-headroom" and (_parse_iso(snap.get("fetchedAt")) or 0.0) > incident.detected_at:
            return False
        return incident.resets_at is None or self._now() < incident.resets_at

    async def _move_to_current(self, incident: Incident, target: str, pane_ids: list[str] | None = None,
                               *, ends_run: bool = True) -> bool:
        """Reopen the panes left on the incident's spent account
        (``_panes_left_on``, or just ``pane_ids``) on ``target``, resuming
        their conversations. No credential moves and the default stays: the
        windows reopen the panes the way an account takeover does
        (api_key_accounts.take_over), and on the active account the panes keep
        following it. Counts against the automatic spacing like any swap.
        False when no such pane is live."""
        from . import api_key_accounts, app, failover_notice
        from .ipc import make_event

        if pane_ids is None:
            waiting = {
                p["termId"] for tx in self.transactions.values() if tx.swapped
                for p in tx.deferred_panes.values() if not p.get("follow")
            }
            waiting = {row["paneId"] for row in self._affected_terminals(incident.auth_scope) if row["termId"] in waiting}
            panes = [pane_id for pane_id in self._panes_left_on(incident) if pane_id not in waiting]
        else:
            panes = pane_ids
        if not panes:
            # Nothing that follows the active account: nothing is recorded or
            # spent, and the run goes on as before (usually no-candidate).
            return False
        if self.audit_degraded:
            self._stop_incident(incident, "auto_budget_unverifiable")
            return True
        if self._budget_retry_after(incident.agent_key, incident.auth_scope) > 0:
            self._stop_incident(incident, "auto_budget_exhausted")
            return True
        profile = self._profile(incident.agent_key, target)
        paid = api_key_accounts.is_api_key(profile)
        outcome = "api-key-takeover" if paid else "folder-login-takeover"
        try:
            api_key_accounts._record_move(self, incident, target)  # noqa: SLF001
        except Exception as err:  # noqa: BLE001 — a move that cannot be counted is not made
            log.warning("quota_failover: move to the active account not recorded (%s)", type(err).__name__)
            self._stop_incident(incident, f"{outcome}-unrecorded")
            return True
        incident.moved_as = outcome
        name = (profile or {}).get("name") or (
            app.cli_profiles_store.list().get("defaultNames", {}).get(incident.agent_key) or "")
        log.info("quota_failover: incident %s (%s:%s): %d pane(s) moved to %s",
                 incident.id, incident.agent_key, incident.outgoing_slot_id, len(panes), target)
        if ends_run:
            self._close_incident(incident, "notify-stopped", outcome, self._now())
        await app.broadcast_main_windows(make_event(api_key_accounts.TAKEOVER_EVENT, {
            "agentKey": incident.agent_key, "profileId": target, "name": name, "paneIds": panes,
            "paid": paid, "follow": target == self._current_slot(incident.agent_key),
            "offLimitMenu": not paid or api_key_accounts.KEY_USED_PAST_0259,
        }))
        failover_notice.panes_moved(incident, panes, paid=paid)
        return True

    def _spawn_request(self, term_id: str) -> str | None:
        """The account the window asked for when it spawned this terminal
        ("" — none: the pane follows the active account), or None when the
        spawn did not record it. The backend keeps no follow list; a pane the
        window pinned to an account asks for it again when reopened, so only
        a pane that asked for none, or for ``target``, lands on ``target``."""
        owner = self._owner_of(term_id)
        term = owner.terminals.get(term_id) if owner is not None else None
        if term is None or "requested_profile_id" not in term.metadata:
            return None
        return str(term.metadata.get("requested_profile_id") or "")

    def _note_all_spent(self, incident: Incident, ranked: list[dict[str, Any]]) -> None:
        """For the notice: whether each other account (at least one) ran out,
        and the first reset when every one of them is known."""
        agent_key, now = incident.agent_key, self._now()
        others = [r for r in ranked if r["excluded"] not in ("current", "same-account")
                  and not r.get("neverSignedIn")]
        incident.all_spent = bool(others) and not incident.key_held and all(
            r["excluded"] == "exhausted"
            or (r["excluded"] == "tried" and (self._spent_since(agent_key, r["slotId"])
                                            or self._slot_tier(agent_key, r["slotId"]) == "exhausted"))
            for r in others)
        resets = [incident.resets_at]
        for r in others:
            slot_id = r["slotId"]
            resets.append(self._ran_out_reset(agent_key, slot_id)[1]
                          if self._spent_since(agent_key, slot_id) and self._slot_tier(agent_key, slot_id) != "exhausted"
                          else _parse_iso(r["resetsAt"]))
        known = [t for t in resets if t is not None and t > now]
        incident.back_at = min(known) if len(known) == len(resets) else None

    def _wait_for_reset(self, incident: Incident, ranked: list[dict[str, Any]]) -> None:
        """Every account is spent: when the first of them resets, the run
        takes it up again, without waiting for a usage reading to show it."""
        if self.policy_mode() != "auto" or incident.state != "notify-stopped":
            return
        now = self._now()
        due = sorted(
            (at, row["slotId"]) for row in ranked
            if row["excluded"] == "exhausted" and row["slotId"] not in incident.rearmed
            and (at := _parse_iso(row.get("resetsAt"))) is not None and at > now
        )
        if due:
            at, slot_id = due[0]
            self._arm_timer(f"reset:{incident.id}:{slot_id}", at - now + RESET_GRACE_S)
            self.store.set_reset_wait(incident.agent_key, {
                "slotId": slot_id, "from": incident.outgoing_slot_id, "at": at,
            }, now=now)

    async def _take_up_left_behind(self, ended: Incident) -> None:
        """The user's switch to a claude key is over. A pane it did not reopen
        that ran out meanwhile was filed under that run, and says it only once:
        it gets a run of its own."""
        from . import api_key_accounts

        if (ended.agent_key != "claude" or not ended.trusted or self.policy_mode() != "auto"
                or not api_key_accounts.is_active_claude_key(self)
                or not api_key_accounts.left_behind(self, ended)):
            return
        run = Incident(
            agent_key=ended.agent_key, auth_scope=ended.auth_scope, outgoing_slot_id=ended.outgoing_slot_id,
            epoch=self.epoch(ended.agent_key), now=self._now(), trusted=True, attribution=ended.attribution,
            resets_at=ended.resets_at, window_kind=ended.window_kind, auto_allowed=True,
        )
        self.incidents[run.id] = run
        self._key_stops_here(run)
        run.unasked = run.no_key
        await self._try_automatic(run)

    def _look_in(self) -> float:
        """Seconds until the accounts are ranked again, after a ranking."""
        if not self._login_unread:
            return LOOK_AGAIN_S
        if self._unread_since is None:
            self._unread_since = self._now()
        return LOOK_AGAIN_S if self._now() - self._unread_since < LOOK_UNREAD_AFTER_S else LOOK_UNREAD_S

    def _look_again(self, incident: Incident) -> None:
        """Other CLIs than claude look once, and only for a login: 0.2.59
        stopped there, so no key is used on a look nobody asked for. Of claude
        it stopped there while the spacing had not passed."""
        if incident.agent_key == "claude":
            if self._budget_retry_after(incident.agent_key, incident.auth_scope) > 0:
                self._key_stops_here(incident)
            self._arm_timer(f"look:{incident.id}", self._look_in())
        elif not incident.looked:
            incident.looked = incident.login_only = True
            self._arm_timer(f"look:{incident.id}", AUTO_MIN_GAP_S + 1.0)

    def look_soon(self, agent_key: str | None = None) -> None:
        """A sign-in was completed: every waiting run looks LOOK_AGAIN_S from
        now, however long it was to wait. Not at once: the sign-in pane is
        still open when this is told, and would read as still signing in.
        ``agent_key``: only the runs of the CLI signed in to; not known, no run
        may use a key that it could not use before."""
        self._start_ranking = None
        for run in self.incidents.values():
            if agent_key in (None, run.agent_key) and f"look:{run.id}" in self._timers:
                self._arm_timer(f"look:{run.id}", LOOK_AGAIN_S)
            if (run.agent_key == agent_key != "claude" and run.looked and run.open
                    and run.state == "notify-stopped" and run.reason == "no-candidate"):
                # What it waited for may have come: the key counts again too.
                run.login_only = run.looked = False
                self._arm_timer(f"look:{run.id}", LOOK_AGAIN_S)

    async def _look_due(self, incident: Incident) -> None:
        """Take a run that ``_look_again`` left waiting up again, once the
        logins can be told apart. Until then nothing is said again.

        A run that ended in a takeover looks too: a pane that was busy then, or
        started on the spent login since because no other was known to have
        quota, is moved by nothing else."""
        from . import api_key_accounts

        def waiting() -> bool:
            # The same epoch: the active account is still the one it stopped on.
            return (incident.open and incident.state == "notify-stopped"
                    and incident.reason in ("no-candidate", "auto_budget_exhausted")
                    and incident.epoch == self.epoch(incident.agent_key))

        took_over = str(incident.reason).endswith("-takeover") or incident.told_left is not None
        if took_over and incident.open and incident.state == "notify-stopped" and incident.reason != "user-cancelled":
            left, keyed = self._panes_left_on(incident), api_key_accounts.pane_default_slot("claude")
            incident.reason = "no-candidate" if left else incident.moved_as or (
                "api-key-takeover" if keyed else "folder-login-takeover")
            if not left:
                self._arm_timer(f"look:{incident.id}", LOOK_AGAIN_S)  # no login was read
                return
            if incident.told_left is None:
                incident.told_left, incident.stopped_at, incident.reminded_at = False, self._now(), None
                self._spent_told.pop((incident.agent_key, incident.outgoing_slot_id), None)
                self._arm_timer(f"stuck:{incident.id}", STUCK_REMIND_S)
        if not waiting():
            return
        if self.policy_mode() != "auto" or self._budget_retry_after(incident.agent_key, incident.auth_scope) > 0:
            self._arm_timer(f"look:{incident.id}", LOOK_AGAIN_S)  # no login was read
            return
        if not await api_key_accounts.logins_known(self, incident):
            self._look_again(incident)
            return
        if not waiting():
            return
        log.info("quota_failover: incident %s looks at the accounts again", incident.id)
        incident.state, incident.reason, incident.updated_at = "detected", None, self._now()
        await self._retry_automatic(incident)

    def restore_reset_waits(self) -> None:
        """At startup: arm again every wait a stopped run left before the
        restart; one whose reset has already passed is looked at now."""
        now = self._now()
        for agent_key, wait in self.store.reset_waits().items():
            at = wait.get("at")
            if not _finite_number(at):
                self.store.set_reset_wait(agent_key, None, now=now)
                continue
            self._arm_timer(f"reset-wait:{agent_key}", max(0.0, at + RESET_GRACE_S - now))

    def _take_reset_wait(self, agent_key: str) -> None:
        """A wait restored from before a restart is due. The run it belonged
        to is gone, so if the pool is still on the spent account it left,
        a fresh run opens from that account's reading, as the usage poll
        would open one, and takes the account that has reset."""
        from .usage_service import service

        wait = self.store.reset_waits().get(agent_key)
        now = self._now()
        self.store.set_reset_wait(agent_key, None, now=now)
        current = self._current_slot(agent_key)
        if wait is None or self.policy_mode() != "auto" or wait.get("from") != current:
            return
        snapshot = service.account_snapshots.get(agent_key, {}).get(current) \
            or service.snapshots.get(agent_key)
        fetched = _parse_iso((snapshot or {}).get("fetchedAt"))
        if snapshot is None or fetched is None or not snapshot_exhausted(snapshot, now):
            return
        self._open_from_reading(agent_key, current, snapshot, fetched, now)

    @staticmethod
    def _platform_supported(cap: dict[str, Any]) -> bool:
        """The adapter declares this platform (an empty declaration means
        every platform). ``evidence`` is deliberately NOT a gate: it records
        how the layout was established for the acceptance record, and the
        pending real-machine verification stays listed as pending."""
        from . import osplat

        platforms = cap.get("platforms") or ()
        return not platforms or osplat.platform_id in platforms

    def _stop_incident(self, incident: Incident, reason: str) -> None:
        if incident.state == "notify-stopped" and incident.reason:
            # Already stopped with a more specific reason (a transaction's
            # own failure); the refusal that follows adds nothing.
            return
        incident.state = "notify-stopped"
        incident.reason = reason
        incident.updated_at = self._now()
        log.info("quota_failover: incident %s (%s:%s) stopped: %s",
                 incident.id, incident.agent_key, incident.outgoing_slot_id, reason)
        if reason == "auto_budget_exhausted":
            # Only the spacing held it back: it goes on when that has passed.
            wait = self._budget_retry_after(incident.agent_key, incident.auth_scope)
            self._arm_timer(f"gap:{incident.id}", wait + 1.0)
        if reason in ("no-candidate", "swap-failed", "left-on-spent"):
            # Nothing to switch to: the panes stay where they are (no limit
            # menu option is ever chosen), and the user hears it now, not at
            # the first reminder.
            self._tell_stopped(incident, incident.updated_at)

    def _close_incident(self, incident: Incident, state: str, reason: str | None, now: float) -> None:
        incident.state = state
        if reason is not None:
            incident.reason = reason
        incident.closed_at = now
        incident.updated_at = now
        for tid in incident.transaction_ids:
            tx = self.transactions.get(tid)
            if tx is not None and tx.open:
                self._close_transaction(tx, "cancelled", reason or "incident-closed", now)
            elif tx is not None and tx.unsettled:
                tx.closed_at = now

    # ── candidates ────────────────────────────────────────────────────────

    async def candidates(self, agent_key: str) -> list[dict[str, Any]]:
        from . import app
        from .credential_vault import vault_to_thread
        from .profiles_store import SUPPORTED_AGENT_KEYS

        if agent_key not in SUPPORTED_AGENT_KEYS:
            raise FailoverRefused("UNSUPPORTED", f"{agent_key!r} has no account slots")
        self.settle_sign_ins()
        doc = app.cli_profiles_store.list()
        current = str(doc["defaults"].get(agent_key) or DEFAULT_SLOT_ID)
        slot_ids = [DEFAULT_SLOT_ID] + [
            str(p["id"]) for p in doc["profiles"] if p.get("agentKey") == agent_key and p.get("id")
        ]
        snapshots = {slot_id: self._reading(agent_key, slot_id) for slot_id in slot_ids}
        # One thread hop for every blocking read (Keychain-backed slot reads,
        # the ledger): the ranking is consulted on the hot path of a report.
        def _blocking() -> tuple[dict[str, str | None], set[str], set[str], set[str]]:
            from . import claude_switch_dirs

            states = {slot_id: self._login_state(agent_key, slot_id) for slot_id in slot_ids}
            unread = {
                slot_id for slot_id, state in states.items() if agent_key == "claude" and state == "signed-out"
                and not self._read_spent(agent_key, slot_id)
                and claude_switch_dirs.sign_in_unknown(app.credential_vault, slot_id)
            }
            return states, unread, self._ledger_vetoes(agent_key, slot_ids, snapshots), \
                self._same_account_slots(agent_key, slot_ids, current)

        login_states, unread, vetoes, same = await vault_to_thread(_blocking)
        from . import api_key_accounts

        never = False
        if api_key_accounts.key_open_to_auto(doc, agent_key):
            unread |= await self._reread_slots(agent_key, current, login_states)
            never = (current != DEFAULT_SLOT_ID and login_states[DEFAULT_SLOT_ID] == "signed-out"
                     and DEFAULT_SLOT_ID not in unread
                     and await vault_to_thread(self._never_signed_in, agent_key))
        if agent_key == "claude":
            self._login_unread = bool(unread)
            if not unread:
                self._unread_since = None
        self._signed_out[agent_key] = {
            slot_id for slot_id, state in login_states.items() if state in ("signed-out", "expired")} - unread
        incident = self._open_incident_for_scope(agent_key, capability(agent_key)["authScope"])
        tried = self._tried(incident) if incident is not None else set()
        ranked = rank_candidates(
            slot_ids=slot_ids, current_slot_id=current, snapshots=snapshots,
            login_states=login_states, tried=tried, now=self._now(), ledger_vetoes=vetoes,
            slot_order=doc.get("slotOrder", {}).get(agent_key),
            same_account_slots=same,
        )
        for row in ranked:
            if row["slotId"] in unread:
                # Still no account to switch to, but not known to be signed out.
                row["loginUnread"] = True
            if never and row["slotId"] == DEFAULT_SLOT_ID:
                row["neverSignedIn"] = True
        for row in ranked:
            if (row["excluded"] == "exhausted" and self._spent_since(agent_key, row["slotId"])
                    and self._slot_tier(agent_key, row["slotId"]) != "exhausted"):
                # Known spent from its report, not its reading: so is when it
                # can be used again.
                at, resets_at = self._ran_out_reset(agent_key, row["slotId"])
                row["resetsAt"] = _now_iso(resets_at or at + RAN_OUT_NO_RESET_S)
        if api_key_accounts.key_open_to_auto(doc, agent_key):
            self._offer_last(agent_key, ranked)
        # Not known to be back: only when no other account can be used.
        return sorted(ranked, key=lambda row: (
            row["excluded"] is not None, self._ran_out_state(agent_key, row["slotId"]) == "unsure"))

    def _offer_last(self, agent_key: str, ranked: list[dict[str, Any]]) -> None:
        """With only an API key left, an account spent by nothing but what is
        known from before Navide started is tried before it, once each start.
        Only the active account of a CLI other than claude is ever read, so
        nothing else would tell until the reset, which can be days away."""
        from .api_key_accounts import is_api_key

        logins = [row for row in ranked if not is_api_key(self._profile(agent_key, row["slotId"]))]
        if self.policy_mode() != "auto" or any(row["excluded"] is None for row in logins):
            return
        for row in logins:
            who = agent_key, row["slotId"]
            if (row["excluded"] in ("exhausted", "tried") and row["loginState"] == "ok" and who not in self._gone_to
                    and not self.known_spent(*who) and not self._spent_since(*who)):
                row["lastTry"] = True
                row["excluded"] = None if row["excluded"] == "exhausted" else "tried"

    async def _reread_slots(self, agent_key: str, current: str, states: dict[str, str | None]) -> set[str]:
        """The accounts that read as signed out only because their stored login
        could not be read, for a CLI whose key is switched to like a login:
        that is no reason to pay for the key. One that reads now is "ok" in
        ``states``. A second look follows ``SLOT_REREAD_S`` later. Only
        automatic switching asks; the user's own switch judges as before."""
        from . import api_key_accounts, app
        from .credential_vault import vault_to_thread

        present = getattr(app.credential_vault, "slot_document_present", None)
        if agent_key not in api_key_accounts._SLOT_KEY_AGENTS or config_dir_switch(agent_key) or present is None:  # noqa: SLF001
            return set()
        left = {
            slot_id for slot_id, state in states.items() if state == "signed-out" and slot_id != current
            and not self._read_spent(agent_key, slot_id)
        }

        def look() -> set[str]:
            unread = set()
            for slot_id in sorted(left):
                try:
                    if present(agent_key, slot_id):
                        states[slot_id] = "ok"
                except Exception as err:  # noqa: BLE001 - not known to be signed out
                    log.warning("quota_failover: sign-in of %s:%s could not be read (%s)",
                                agent_key, slot_id, type(err).__name__)
                    unread.add(slot_id)
            return unread

        left = await vault_to_thread(look) if left else left
        if left:
            await asyncio.sleep(SLOT_REREAD_S)
            left = await vault_to_thread(look)
        return left

    def _never_signed_in(self, agent_key: str) -> bool:
        """Whether nobody ever signed in to the built-in account, which cannot
        be removed: then it is no subscription that may have quota. Any trace
        of a login, or a record that cannot be read or was never kept, says it
        may have been. Usage of no known account is no trace: a turn read after
        its pane closed, or run outside of Navide, is filed like that. Blocking."""
        from . import app
        from .usage_service import service

        try:
            vault, known = app.credential_vault, app.quota_ledger.identities()
            if not service.enabled or not known or (agent_key, DEFAULT_SLOT_ID) in known:
                return False
            if (service.account_snapshots.get(agent_key, {}).get(DEFAULT_SLOT_ID) or {}).get("windows"):
                return False
            if any(agent == agent_key and slot == DEFAULT_SLOT_ID
                   for agent, slot, _day, _bucket in app.tokens_store.account_day_rows()):
                return False
            if agent_key == "claude" and vault.claude_login_identity(DEFAULT_SLOT_ID):
                return False
            identity = vault.identity(agent_key, DEFAULT_SLOT_ID)
            if identity["signedIn"] or identity["email"] or vault.read_slot(agent_key, DEFAULT_SLOT_ID).secret:
                return False
            folder = vault.slot_dir(agent_key, DEFAULT_SLOT_ID)
            return not folder.exists() or not any(entry.is_file() for entry in folder.iterdir())
        except Exception as err:  # noqa: BLE001 - not known
            log.warning("quota_failover: built-in %s account not judged (%s)", agent_key, type(err).__name__)
            return False

    def login_signs(self) -> Any:
        """What changes when a claude account may have quota again: spent or
        not, a sign-in under way, and when its login was last written. Reads
        no login, only its date, so the keychain has nothing to ask. Blocking."""
        from . import app, credential_watcher

        vault, profiles = app.credential_vault, app.cli_profiles_store.list()["profiles"]
        slots = [DEFAULT_SLOT_ID, *(str(p["id"]) for p in profiles if p.get("agentKey") == "claude")]
        return self._ledger_vetoes("claude", slots), [(
            slot, self._slot_tier("claude", slot), self.signing_in("claude", slot), self._known_since("claude", slot),
            vault._is_macos and vault._keychain_item_stamp(vault.claude_login_service(slot)),
            credential_watcher._stamp(vault.claude_config_dir(slot) / ".credentials.json")) for slot in slots]

    async def _rank_for_start(self) -> tuple[Any, list[dict[str, Any]]]:
        return await asyncio.to_thread(self.login_signs), await self.candidates("claude")

    async def candidates_for_start(self, stale: Any = None) -> tuple[Any, list[dict[str, Any]]]:
        """The claude ranking, only for whether a pane that starts may use the
        API key, and the ``login_signs`` from just before it: the key costs
        money, so it is used only while they are still the same. Panes that
        ask together wait for one ranking. A failed one is not kept, and one
        from before an account switch, a sign-in or a usage reading answers
        nobody; nor does the one whose signs are ``stale``. What switches
        accounts asks ``candidates``."""
        while True:
            task = self._start_ranking
            if task is None or task.done() and (
                    task.cancelled() or task.exception() or task.result()[0] is stale
                    or self._now() - self._start_ranking_at >= START_RANKING_S):
                task = self._start_ranking = asyncio.create_task(self._rank_for_start())
                self._start_ranking_at = self._now()
            rows = await asyncio.shield(task)
            if task is self._start_ranking:
                return rows

    def _slot_identity(self, agent_key: str, slot_id: str) -> dict[str, str | None]:
        """Whose login a slot's panes run on: a claude account signed in
        inside its own config dir runs on that login, any other slot on its
        stored credential. Blocking (Keychain) — thread it."""
        from . import app

        vault = app.credential_vault
        if agent_key == "claude" and slot_id != DEFAULT_SLOT_ID and self._runs_in_own_dir(slot_id):
            return claude_account_identity(vault.account_dir_identity(slot_id) or {})
        return account_identity(vault, agent_key, slot_id, scope_of(agent_key, self._profile(agent_key, slot_id)))

    @staticmethod
    def _runs_in_own_dir(slot_id: str) -> bool:
        from . import app, claude_switch_dirs

        vault = app.credential_vault
        return claude_switch_dirs.signed_in(vault, slot_id) and not claude_switch_dirs.is_home(vault, slot_id)

    def _same_account_slots(self, agent_key: str, slot_ids: list[str], current: str) -> set[str]:
        """Slots other than ``current`` that hold the account ``current``
        runs on: its own identity, and the live login when its panes run on
        that. Unreadable identities match nothing. Blocking — thread it."""
        from . import app

        try:
            in_use = [self._slot_identity(agent_key, current)]
            if not (agent_key == "claude" and current != DEFAULT_SLOT_ID and self._runs_in_own_dir(current)):
                scope = scope_of(agent_key, self._profile(agent_key, current))
                in_use.append(account_identity(app.credential_vault, agent_key, None, scope))
        except Exception:  # noqa: BLE001
            log.exception("quota_failover: reading the account in use failed")
            return set()
        same: set[str] = set()
        for slot_id in slot_ids:
            if slot_id == current:
                continue
            try:
                identity = self._slot_identity(agent_key, slot_id)
            except Exception:  # noqa: BLE001
                continue
            if any(same_account(identity, used) for used in in_use):
                same.add(slot_id)
        return same

    async def holds_limit_notice(self, agent_key: str) -> bool:
        """Whether a chat should hold its "wait for the reset" notice for a pane of
        ``agent_key``: a switch is under way (an open incident that has not stopped),
        or the policy switches automatically and the candidate ranking has an account
        to switch to. A stopped incident, another policy or no candidate: False."""
        for incident in self.incidents.values():
            if incident.open and incident.agent_key == agent_key:
                return incident.state != "notify-stopped"
        if self.policy_mode() != "auto" or capability(agent_key)["switchMode"] not in ("hot", "restart"):
            return False
        try:
            ranked = await self.candidates(agent_key)
        except FailoverRefused:
            return False
        return any(c["excluded"] is None for c in ranked)

    def _ledger_vetoes(
        self, agent_key: str, slot_ids: list[str],
        snapshots: dict[str, dict[str, Any] | None] | None = None,
    ) -> set[str]:
        """Slots whose quota ledger holds an open cycle that ran out and has
        not reset. The ledger is stamped by the panes' own limit messages, so
        it can know about an exhaustion newer than the last usage read. A
        usage reading in ``snapshots`` taken after the stamp is newer evidence
        than the stamp: the reading decides that slot, not the ledger. A report
        the ledger could not stamp counts the same way (``_spent_since``)."""
        from . import app

        out = {slot_id for slot_id in slot_ids if self._spent_since(agent_key, slot_id)}
        ledger = getattr(app, "quota_ledger", None)
        if ledger is None:
            return out
        for slot_id in slot_ids:
            try:
                cycles = ledger.cycles(agent_key, slot_id, now=self._now())
            except Exception:  # noqa: BLE001 — bookkeeping cannot block a candidate list
                continue
            # The ledger keys a window "kind:label". A "-model" one is a single
            # model group's quota, which `_binding_windows` does not count either.
            stamps = [
                _parse_iso(c.get("exhausted_at")) for c in cycles
                if not c.get("closed") and c.get("exhausted_at")
                and not str(c.get("window_kind") or "").split(":", 1)[0].endswith("-model")
            ]
            since = self._known_since(agent_key, slot_id)
            stamps = [s for s in stamps if s is None or s > since]
            if not stamps:
                continue
            snap = (snapshots or {}).get(slot_id) or {}
            read_at = _parse_iso(snap.get("lastSuccessAt") or snap.get("fetchedAt"))
            if (read_at is not None and read_at <= self._now() + FUTURE_STAMP_TOLERANCE_S
                    and all(s is not None and read_at > s for s in stamps)):
                continue
            out.add(slot_id)
        return out

    @staticmethod
    def _login_state(agent_key: str, slot_id: str) -> str:
        """"ok" / "signed-out" / "expired" / "login-pending" for a slot, using
        the same judgement the manual switch makes (``_slot_login_reason``)
        plus the isolated login home check. Blocking — thread it."""
        from . import app
        from .api_key_accounts import held_from_auto_switch
        from .ws_handlers import _running_login_terminals, _slot_login_reason

        if held_from_auto_switch(slot_id):
            return "api-key-auto-off"
        if config_dir_switch(agent_key):
            from . import account_homes

            if slot_id != DEFAULT_SLOT_ID and _running_login_terminals(agent_key, slot_id):
                return "login-pending"
            return "ok" if account_homes.signed_in(app.credential_vault, agent_key, slot_id) else "signed-out"
        if slot_id != DEFAULT_SLOT_ID:
            try:
                # A running sign-in pane for the slot means its credential is
                # still being written — for every vendor, with or without a
                # login home. A finished, unharvested sign-in counts too; a
                # home its pane left empty does not.
                vault, profile = app.credential_vault, app.cli_profiles_store.get(slot_id)
                written = getattr(vault, "login_secret_present", None)
                if app.quota_failover.signing_in(agent_key, slot_id) or login_pending(vault, agent_key, slot_id) and (
                        agent_key == "claude" or written is None
                        or written(agent_key, slot_id, **scope_kwargs(written, agent_key, profile))):
                    return "login-pending"
            except Exception:  # noqa: BLE001
                pass
        return _slot_login_reason(agent_key, slot_id) or "ok"

    @staticmethod
    def _store_matches(agent_key: str, metadata: dict) -> bool:
        from . import app

        stores = getattr(app.credential_vault, "stores", None)
        return stores is None or not stores.enabled(agent_key) or stores.matches(agent_key, metadata)

    # ── switch transactions ───────────────────────────────────────────────

    def _affected_terminals(self, auth_scope: str) -> list[dict[str, Any]]:
        """Every live regular pane running on the credential pool — across
        windows and workspaces, and across every vendor sharing the pool.

        For a provider-bound pool (``opencode:anthropic``) a pane belongs only
        when the account it was pinned to at launch (pane_account_history) is
        bound to that provider; a pane of the same CLI on another provider is
        left alone. A pane whose pin is unknown cannot be placed either way and
        is returned with ``scopeUnknown`` — the caller stops rather than
        guess (``_scope_unknown_panes``)."""
        from . import app

        members = set(scope_members(auth_scope))
        bound = ":" in auth_scope
        out: list[dict[str, Any]] = []
        for tid, owner in list(app._PTY_OWNERS.items()):
            term = owner.terminals.get(tid)
            if (
                term is None or getattr(term, "closed", False)
                or term.agent_key not in members
                or term.metadata.get("login_profile_id")
            ):
                continue
            pane_id = str(getattr(term, "pane_id", "") or "")
            scope_unknown = False
            recorded = str(term.metadata.get("auth_scope") or "")
            if bound:
                # Only the pool recorded at launch places a pane. A pane older
                # than provenance, or one launched on the default slot of a
                # multi-provider store (it may use any provider in the file and
                # nothing observes which), cannot be placed and stops the run.
                if not recorded or ":" not in recorded:
                    scope_unknown = True
                elif recorded != auth_scope:
                    continue
            elif recorded and recorded.split(":", 1)[0] != auth_scope.split(":", 1)[0]:
                continue
            out.append({
                "scopeUnknown": scope_unknown or not self._store_matches(term.agent_key, term.metadata),
                "credentialStoreId": term.metadata.get("credential_store_id"),
                # Recorded at launch; a pane older than provenance says "vault"
                # only because nothing else could have put it elsewhere.
                "credentialSource": str(term.metadata.get("credential_source") or "vault"),
                "paneId": pane_id,
                "termId": tid,
                "agentKey": term.agent_key,
                "workspacePath": str(term.metadata.get("workspace_path") or getattr(term, "cwd", "") or ""),
                "ack": None,
                "ackReason": None,
                "settle": None,
                "settleReason": None,
            })
        return out

    def _owner_of(self, term_id: str):
        from . import app

        return app._PTY_OWNERS.get(term_id)

    def _term_open(self, term_id: str) -> bool:
        owner = self._owner_of(term_id)
        term = owner.terminals.get(term_id) if owner is not None else None
        return term is not None and not getattr(term, "closed", False)

    def rebind_hot_panes(self, agent_key: str, slot_id: str, auth_scope: str) -> list[dict[str, Any]]:
        """Re-pin proven hot vault consumers; the caller holds the switch lock."""
        from . import app

        if capability(agent_key)["switchMode"] != "hot":
            return []
        rebound = []
        for term_id, owner in list(app._PTY_OWNERS.items()):
            lookup = getattr(getattr(owner, "terminals", None), "get", None)
            term = lookup(term_id) if callable(lookup) else None
            if term is None or getattr(term, "closed", False) or term.agent_key != agent_key:
                continue
            meta = term.metadata
            if (meta.get("login_profile_id") or meta.get("credential_source") != "vault"
                    or meta.get("auth_scope") != auth_scope
                    or not self._store_matches(agent_key, meta)):
                continue
            meta["launch_profile_id"] = slot_id
            app.pane_account_history.pin(term.pane_id, slot_id, ts=self._now())
            rebound.append({"paneId": term.pane_id, "termId": term_id,
                            "profileId": None if slot_id == DEFAULT_SLOT_ID else slot_id})
        return rebound

    def _pane_busy(self, pane_id: str, *, acked: float | None = None, asks: bool = False) -> bool:
        """Backend-side defence for a pane its window called idle: a turn still
        open, or anything newer than that answer (``acked``). The window stops
        waiting for a turn that has long been silent, so an open one counts here
        however long that is. A finished turn does not, whatever was recorded
        after it (12-24: five idle panes held a switch for 30 minutes, and
        nothing was switched). Nor does a turn its window found parked on the
        agent's question (``asks``), which is asked again after the restart."""
        from . import app

        activity = app.pane_activity(pane_id)
        if not activity or activity.get("event_type") != "agent_active":
            return False
        if acked is not None and activity["ts_monotonic"] > acked:
            return True
        if asks:
            return False
        return activity.get("turn_open") is not False

    async def begin_switch(self, payload: dict[str, Any], *, _internal: bool = False) -> Transaction:
        from .profiles_store import SUPPORTED_AGENT_KEYS

        agent_key = str(payload.get("agent_key") or "")
        to_slot = str(payload.get("to_slot_id") or DEFAULT_SLOT_ID)
        automatic = bool(payload.get("automatic"))
        idem = str(payload.get("idempotency_key") or "")
        if agent_key not in SUPPORTED_AGENT_KEYS:
            raise FailoverRefused("UNSUPPORTED", f"{agent_key!r} has no account slots")
        if not idem:
            raise FailoverRefused("BAD_REQUEST", "idempotency_key is required")
        if payload.get("force"):
            # The manual route's force means "restart my panes for me". This
            # authority never forces: a busy pane waits, it is not restarted.
            raise FailoverRefused("BAD_REQUEST", "force is not accepted by quota_failover.switch")
        if "expected_current_slot_id" not in payload or "expected_epoch" not in payload:
            raise FailoverRefused(
                "BAD_REQUEST", "expected_current_slot_id and expected_epoch are required",
            )
        existing_id = self._idempotency.get(idem)
        if existing_id is not None and existing_id in self.transactions:
            return self.transactions[existing_id]
        from . import app
        from .credential_vault import vault_to_thread
        guard = getattr(app.credential_vault, "require_store_mutation", None)
        if guard is not None:
            try:
                await vault_to_thread(guard, agent_key)
            except ValueError as err:
                raise FailoverRefused("CREDENTIAL_STORE_UNVERIFIED", str(err)) from err
        cap = capability(agent_key)
        if not cap["supported"]:
            raise FailoverRefused("UNSUPPORTED", cap["todo"] or f"{agent_key} declares no account switch")
        login_block = self._live_login_block(agent_key)
        if login_block is not None:
            # A sign-in against the live credential store is under way (or its
            # result is not parked yet): the live credential is nobody's own
            # until the vault harvests or discards it.
            raise FailoverRefused(
                "LOGIN_IN_PROGRESS",
                f"a {agent_key} sign-in is rewriting the live credential; wait for it to finish",
                login_block,
            )
        pending = self.unreconciled(agent_key)
        if pending is not None:
            # The store's default and the live account disagree. Reading the
            # default as "current" here would capture the live credentials
            # into the wrong slot — refuse until the user reconciles.
            raise FailoverRefused(
                "UNRECONCILED_STATE",
                "an earlier switch moved the credentials but its bookkeeping did not "
                "finish; reconcile it before switching again",
                dict(pending),
            )
        if automatic and not _internal:
            # A renderer may propose, never authorise: the persisted policy is
            # the only thing that makes a switch automatic.
            if self.policy_mode() != "auto":
                raise FailoverRefused("AUTO_DISABLED", "automatic switching is not enabled")
        if automatic and cap["switchMode"] == "manual":
            raise FailoverRefused("MANUAL_ONLY", f"{agent_key} switches accounts manually only")
        if to_slot != DEFAULT_SLOT_ID and self._profile(agent_key, to_slot) is None:
            raise FailoverRefused("BAD_REQUEST", f"profile not found for {agent_key}: {to_slot}")
        profile_to = self._profile(agent_key, to_slot)
        now = self._now()
        current = self._current_slot(agent_key)
        if str(payload.get("expected_current_slot_id") or DEFAULT_SLOT_ID) != current:
            raise FailoverRefused(
                "STALE_STATE", "the active account changed since this was proposed",
                {"currentSlotId": current},
            )
        try:
            expected_epoch = int(payload.get("expected_epoch"))
        except (TypeError, ValueError):
            raise FailoverRefused("BAD_REQUEST", "expected_epoch must be an integer") from None
        if expected_epoch != self.epoch(agent_key):
            raise FailoverRefused(
                "STALE_EPOCH", "an account switch already happened",
                {"epoch": self.epoch(agent_key)},
            )
        if to_slot == current:
            raise FailoverRefused("NOOP", "that account is already active")
        # The pool the swap moves. The built-in default slot has no profile
        # record and so no provider of its own: it takes the scope of the
        # profile on the other side (scoped A -> default and default -> A both
        # swap A's provider entry). Two profiles must name the same one.
        profile_from = self._profile(agent_key, current)
        scope_from = profile_scope(agent_key, profile_from)
        scope_to = profile_scope(agent_key, profile_to)
        if profile_from is not None and profile_to is not None and scope_from != scope_to:
            raise FailoverRefused(
                "SCOPE_MISMATCH", "the target account belongs to a different credential pool",
            )
        tx_scope = scope_to if profile_to is not None else scope_from
        auth_scope = auth_scope_for_scope(agent_key, tx_scope)
        if capability(agent_key)["scopes"] and not tx_scope:
            # A multi-provider store with no provider named on either side:
            # the vault would have to guess which entry to move.
            raise FailoverRefused(
                "SCOPE_UNKNOWN", "neither account names the provider whose credential moves",
            )
        preflight = switch_preflight(agent_key, scope=tx_scope)
        if not preflight.get("ok"):
            reason = str(preflight.get("reason") or "unsupported")
            raise FailoverRefused(
                reason.upper().replace("-", "_"), f"{agent_key} account switch refused: {reason}",
                {"preflight": preflight},
            )
        incident = None
        incident_id = str(payload.get("incident_id") or "")
        if incident_id:
            incident = self.incidents.get(incident_id)
            if incident is None or not incident.open:
                raise FailoverRefused("STALE_INCIDENT", "that incident is no longer open")
            if incident.agent_key != agent_key or not scope_matches(incident.auth_scope, auth_scope):
                raise FailoverRefused("BAD_REQUEST", "incident does not belong to this account pool")
            if (not automatic and current != incident.outgoing_slot_id and self._spent_current(agent_key) is None
                    and not any(self.transactions[t].swapped for t in incident.transaction_ids if t in self.transactions)):
                # The window learned that the account in use ran out from an
                # earlier state; it has quota again. A switch back goes on.
                raise FailoverRefused(
                    "STALE_STATE", "the account in use has quota left", {"currentSlotId": current},
                )
        else:
            incident = self._open_incident_for_scope(agent_key, auth_scope)
            if incident is None:
                incident = Incident(
                    agent_key=agent_key, auth_scope=auth_scope, outgoing_slot_id=current,
                    epoch=self.epoch(agent_key), now=now, trusted=False,
                    attribution="manual", resets_at=None, window_kind=None,
                    auto_allowed=False,
                )
                incident.reason = "manual-request"
                self.incidents[incident.id] = incident
        for tid in incident.transaction_ids:
            other = self.transactions.get(tid)
            if other is not None and other.open:
                if other.to_slot_id == to_slot:
                    # Same proposal from another window — one result for both.
                    self._idempotency[idem] = other.id
                    return other
                raise FailoverRefused(
                    "TRANSACTION_ACTIVE", "another switch for this account pool is in flight",
                    {"transactionId": other.id},
                )
        if automatic:
            if to_slot in self._tried(incident):
                raise FailoverRefused("ALREADY_TRIED", "that account was already tried in this run")
            if not incident.auto_allowed:
                raise FailoverRefused("AUTO_STOPPED", incident.reason or "automatic run already stopped")
            if not self._platform_supported(cap):
                raise FailoverRefused(
                    "PLATFORM_UNSUPPORTED", f"{agent_key} account switching is not declared for this platform",
                )
            if not cap.get("hasIdentity", True):
                raise FailoverRefused(
                    "IDENTITY_UNKNOWN",
                    f"{agent_key} credentials carry no readable identity; a switch cannot be verified",
                )
            if self.audit_degraded:
                raise FailoverRefused(
                    "AUTO_BUDGET_UNVERIFIABLE",
                    "an earlier switch could not be recorded; automatic switching is "
                    "paused until the budget can be reconciled",
                    {"error": self.audit_degraded},
                )
            retry_after = self._budget_retry_after(agent_key, auth_scope)
            if retry_after > 0:
                raise FailoverRefused(
                    "AUTO_BUDGET_EXHAUSTED",
                    f"automatic switches are spaced; next allowed in {retry_after:.0f}s",
                    {"retryAfter": retry_after, "budget": self.budget(agent_key, auth_scope)},
                )
        bound_to_candidates = bool(automatic or incident_id)
        if bound_to_candidates:
            # An automatic pick and an announcement's button both name a
            # candidate; neither may name one the ranking excludes (a weekly
            # or ledger veto, a login problem, an already-tried slot). A
            # deliberate manual switch (no incident named) may pick any
            # account that can sign in.
            await self._require_eligible(agent_key, to_slot, auto_run=incident if automatic else None)
        restart_strategy = "none"
        if cap["switchMode"] in ("restart", "manual"):
            restart_strategy = "resume" if cap["resume"] == "native" else "new-conversation"
        if automatic and restart_strategy == "new-conversation":
            raise FailoverRefused("NO_RESUME", f"{agent_key} panes cannot resume after a restart")

        tx = Transaction(
            incident=incident, agent_key=agent_key, auth_scope=auth_scope,
            from_slot_id=current, to_slot_id=to_slot, automatic=automatic,
            idempotency_key=idem, switch_mode=cap["switchMode"],
            restart_strategy=restart_strategy, epoch=self.epoch(agent_key), now=now,
        )
        tx.bound_to_candidates = bound_to_candidates
        tx.assume_live_is_current = bool(payload.get("assume_live_is_current")) and not automatic
        # A confirming resend answers exactly the refused state: expected_*
        # (mandatory above) plus the live payload's fingerprint from the
        # cancelled transaction — the epoch cannot see a CLI rewriting the live
        # store during the dialog.
        tx.assumed_fingerprint = str(payload.get("live_fingerprint") or "") or None
        if tx.assume_live_is_current and not tx.assumed_fingerprint:
            raise FailoverRefused(
                "BAD_REQUEST", "assume_live_is_current requires the live_fingerprint from the refusal",
            )
        self.transactions[tx.id] = tx
        self._idempotency[idem] = tx.id
        incident.transaction_ids.append(tx.id)
        incident.updated_at = now
        if automatic:
            incident.tried.add(to_slot)
            if agent_key == "claude" or to_slot in incident.tried_at:
                incident.tried_at[to_slot] = now

        affected = self._affected_terminals(auth_scope)
        tx.panes = {p["paneId"] or p["termId"]: p for p in affected}
        overridden = self._overridden_panes(affected)
        if overridden and automatic and len(overridden) == len(affected):
            # Every pane takes its credential from the environment: the swap
            # would change nobody's account. With any vault-backed pane in the
            # pool the swap goes ahead for those (below) and the rest are
            # named, one by one, as untouched.
            self._fail(tx, incident, "cancelled", "credential-override", now)
            await self._broadcast_changed()
            raise FailoverRefused(
                "CREDENTIAL_OVERRIDE",
                "some panes take their credential from the environment; the swap "
                "would not change their account",
                {"panes": overridden, "transactionId": tx.id},
            )
        if overridden:
            # The swap proceeds for the vault-backed panes; the others are
            # listed as untouched so nobody reads them as switched.
            tx.overridden_panes = overridden
            tx.panes = {k: p for k, p in tx.panes.items() if (p["paneId"] or p["termId"]) not in overridden}
        unknown = self._scope_unknown_panes(affected)
        if unknown:
            # Panes that may or may not run on this pool: nobody can say whether
            # the swap would pull their credentials, so nothing moves.
            self._fail(tx, incident, "cancelled", "pane-scope-unknown", now)
            await self._broadcast_changed()
            raise FailoverRefused(
                "SCOPE_UNKNOWN", "some panes cannot be placed in a credential pool",
                {"panes": unknown, "transactionId": tx.id},
            )
        if cap["switchMode"] == "hot":
            # Hot panes are never restarted; they are listed so the evidence
            # of who was affected — and later, who completed a turn under the
            # new account — is checkable.
            await self._commit(tx, incident)
        else:
            if restart_strategy == "new-conversation" and not payload.get("confirmed"):
                # Work in those panes cannot be carried over. The user must say
                # so before credentials move; auto never reaches this branch.
                tx.state = "awaiting-confirmation"
                tx.confirmation = "required"
                incident.state = "waiting-safe"
            elif not affected:
                await self._commit(tx, incident)
            else:
                if payload.get("confirmed"):
                    tx.confirmation = "confirmed"
                await self._send_prepare(tx, incident)
        await self._broadcast_changed()
        return tx

    @staticmethod
    def _live_login_block(agent_key: str) -> dict[str, Any] | None:
        """``{"agentKey", "profileId"}`` when a live-store sign-in of this
        agent is running or has left an unharvested pre-login snapshot."""
        from . import app
        from .ws_handlers import _live_login_pending, _running_live_login_terminals

        running = _running_live_login_terminals(agent_key)
        if running:
            term = None
            owner = app._PTY_OWNERS.get(running[0])
            lookup = getattr(getattr(owner, "terminals", None), "get", None)
            term = lookup(running[0]) if callable(lookup) else None
            profile = str(getattr(term, "metadata", {}).get("login_profile_id") or "") if term else ""
            return {"agentKey": agent_key, "profileId": profile or None, "state": "running"}
        if _live_login_pending(agent_key):
            return {"agentKey": agent_key, "profileId": None, "state": "pending"}
        return None

    async def _require_eligible(self, agent_key: str, to_slot: str, *, allow_tried: bool = False,
                                auto_run: Incident | None = None) -> None:
        """``allow_tried``: the commit's own re-check — the slot was marked
        tried when this very transaction was proposed, which hid whether it
        ran out meanwhile; an automatic one (``auto_run``) asks that apart."""
        from . import api_key_accounts

        ranked = await self.candidates(agent_key)
        row = next((c for c in ranked if c["slotId"] == to_slot), None)
        if row is None:
            raise FailoverRefused("BAD_REQUEST", f"unknown account slot: {to_slot}")
        if auto_run is not None and api_key_accounts.key_must_wait(self, auto_run, to_slot, ranked):
            auto_run.tried_at[to_slot] = self._now() - AUTO_MIN_GAP_S  # not used, so not "tried"
            self._look_again(auto_run)
            raise FailoverRefused("no-candidate", "a login is not known to be out")
        if row["excluded"] == "tried" and allow_tried:
            if auto_run is None or row.get("lastTry") or await self._slot_usable(agent_key, to_slot, ranked):
                return
            row["excluded"] = "exhausted"
        if row["excluded"] is not None:
            raise FailoverRefused(
                "CANDIDATE_EXCLUDED", f"account {to_slot} is not eligible: {row['excluded']}",
                {"excluded": row["excluded"], "candidate": row},
            )

    @staticmethod
    def _scope_unknown_panes(panes: list[dict[str, Any]]) -> list[str]:
        return [p["paneId"] or p["termId"] for p in panes if p.get("scopeUnknown")]

    @staticmethod
    def _overridden_panes(panes: list[dict[str, Any]]) -> list[str]:
        """Panes whose credential comes from the environment, not the vault:
        the swap does not change their account. Auto refuses rather than
        count a switch that changed nothing for them."""
        return [
            p["paneId"] or p["termId"] for p in panes
            if p.get("credentialSource", "vault") != "vault"
        ]

    async def confirm(self, transaction_id: str) -> Transaction:
        tx = self.transactions.get(transaction_id)
        if tx is None:
            raise FailoverRefused("NOT_FOUND", "unknown transaction")
        if tx.state != "awaiting-confirmation":
            raise FailoverRefused("BAD_STATE", f"transaction is {tx.state}, not awaiting confirmation")
        incident = self.incidents[tx.incident_id]
        tx.confirmation = "confirmed"
        tx.panes = {p["paneId"] or p["termId"]: p for p in self._affected_terminals(tx.auth_scope)}
        if not tx.panes:
            await self._commit(tx, incident)
        else:
            await self._send_prepare(tx, incident)
        await self._broadcast_changed()
        return tx

    async def _send_prepare(self, tx: Transaction, incident: Incident) -> None:
        """Ask every window owning an affected pane whether that pane can be
        stopped and resumed. Panes nobody owns cannot be restarted by anyone:
        they stay behind where a pane may, else the transaction cannot proceed."""
        from .ipc import make_event

        now = self._now()
        tx.state = "preparing"
        tx.prepare_sent_at = now
        incident.state = "waiting-safe"
        by_owner: dict[Any, list[dict[str, Any]]] = {}
        for key, pane in list(tx.panes.items()):
            owner = self._owner_of(pane["termId"])
            if owner is None or getattr(owner, "dead", False):
                if self._may_defer(tx, "no-answer"):
                    self._hold(tx, incident, key, "no-answer", now)
                    continue
                self._close_transaction(tx, "cancelled", "pane-unowned", now)
                incident.state = "notify-stopped"
                incident.reason = "pane-unowned"
                return
            by_owner.setdefault(owner, []).append(pane)
            tx.restart_owners[pane["paneId"]] = owner
        if not by_owner:
            await self._commit(tx, incident)
            return
        deadline = now + PREPARE_ACK_DEADLINE_S
        # Running before anything is sent, and every window sent to at once: one
        # that does not take the message keeps neither the others nor the clock.
        self._arm_timer(tx.id, PREPARE_ACK_DEADLINE_S)
        await asyncio.gather(*(
            owner.send_json(make_event("quota_failover.prepare", {
                "transactionId": tx.id,
                "incidentId": incident.id,
                "agentKey": tx.agent_key,
                "authScope": tx.auth_scope,
                "fromSlotId": tx.from_slot_id,
                "toSlotId": tx.to_slot_id,
                "restartStrategy": tx.restart_strategy,
                "automatic": tx.automatic,
                "deadlineAt": _now_iso(deadline),
                "panes": [
                    {"paneId": p["paneId"], "termId": p["termId"],
                     "agentKey": p["agentKey"], "workspacePath": p["workspacePath"]}
                    for p in panes
                ],
            }))
            for owner, panes in by_owner.items()
        ))

    async def ack(self, payload: dict[str, Any]) -> Transaction:
        """A window's answer for one pane. ``ready=true`` marks it safe to
        stop; ``ready=false`` with a reason in ``BUSY_REASONS`` parks the transaction in
        waiting-safe (the window re-acks when the pane reaches a turn
        boundary); any other reason — no session, not resumable, unsupported,
        refused — ends the transaction. Where a pane may stay behind for its
        reason (``_may_defer``), it holds only that pane: it is
        left on its account and answers again once it is free, before the
        commit (it rejoins) or after it (``_follow_deferred``)."""
        tx = self.transactions.get(str(payload.get("transaction_id") or ""))
        if tx is None:
            raise FailoverRefused("NOT_FOUND", "unknown transaction")
        pane_id = str(payload.get("pane_id") or "")
        if pane_id in tx.deferred_panes and tx.swapped:
            return await self._follow_deferred(tx, pane_id, payload)
        if not tx.open or tx.state == "awaiting-confirmation":
            raise FailoverRefused("BAD_STATE", f"transaction is {tx.state}")
        incident = self.incidents[tx.incident_id]
        pane = tx.panes.get(pane_id)
        if pane is None and pane_id in tx.deferred_panes:
            if not payload.get("ready"):
                return tx
            # Answered before the switch went through: it moves with the rest.
            pane = tx.panes[pane_id] = tx.deferred_panes.pop(pane_id)
        if pane is None:
            raise FailoverRefused("BAD_REQUEST", f"pane {pane_id} is not part of this transaction")
        now = self._now()
        ready, reason, resume = self._ack_readiness(tx, payload)
        deferred = not ready and self._may_defer(tx, reason)
        if deferred:
            # Nothing stops here: the stop log line and blocked_pane (the
            # reminder naming it) are kept for a run that really stops, and
            # for this pane once its wait runs out (_deferred_due).
            self._hold(tx, incident, pane_id, reason, now)
        else:
            pane["ack"] = "ready" if ready else ("busy" if reason in BUSY_REASONS else "refused")
            pane["ackReason"] = None if ready else (reason or "refused")
            pane["ackedMonotonic"] = time.monotonic()
            pane["asks"] = ready and payload.get("asks") is True
        if resume.get("session_id"):
            pane["sessionId"] = str(resume["session_id"])
        self._mark_fresh(pane, ready, resume)
        if not ready and reason not in BUSY_REASONS and not deferred:
            self._close_transaction(tx, "cancelled", f"pane-{reason or 'refused'}", now)
            incident.state = "notify-stopped"
            incident.reason = tx.reason
            incident.blocked_pane = {
                "paneId": pane_id, "workspacePath": str(pane.get("workspacePath") or ""),
                "reason": reason or "refused",
            }
            log.info(
                "quota_failover: incident %s stopped (%s): pane %s (%s) is not ready; transaction %s cancelled",
                incident.id, tx.reason, pane_id, incident.blocked_pane["workspacePath"], tx.id,
            )
            await self._broadcast_changed()
            return tx
        if all(p["ack"] == "ready" for p in tx.panes.values()):
            self._disarm_timer(tx.id)
            await self._commit(tx, incident)
        elif any(p["ack"] == "busy" for p in tx.panes.values()) and all(
            p["ack"] in ("ready", "busy") for p in tx.panes.values()
        ):
            if tx.state != "waiting-safe":
                tx.state = "waiting-safe"
                tx.waiting_since = now
                self._arm_timer(tx.id, WAIT_SAFE_MAX_S)
        await self._broadcast_changed()
        return tx

    @staticmethod
    def _hold(tx: Transaction, incident: Incident, pane_id: str, reason: str, now: float) -> None:
        """The pane stays on its account; the others move without it."""
        pane = tx.deferred_panes[pane_id] = tx.panes.pop(pane_id)
        pane["ack"], pane["ackReason"], pane["deferredAt"] = "deferred", reason, now
        log.info(
            "quota_failover: incident %s: pane %s (%s) is held (%s); it stays on %s and the "
            "others move (transaction %s)",
            incident.id, pane_id, str(pane.get("workspacePath") or ""), reason, tx.from_slot_id, tx.id,
        )

    @staticmethod
    def _ack_readiness(tx: Transaction, payload: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        """``(ready, reason, resume)`` of a window's answer for one pane."""
        ready = bool(payload.get("ready"))
        reason = str(payload.get("reason") or "")
        resume = payload.get("resume") if isinstance(payload.get("resume"), dict) else {}
        if ready and tx.restart_strategy == "resume":
            # Ready means "this pane can be stopped and brought back on its
            # conversation": the window must say so explicitly and name the
            # session. Missing data is not readiness.
            if resume.get("fresh") is True and not resume.get("session_id"):
                # Nothing was ever said in it: it is brought back as a new
                # conversation, where a pane may be answered for on its own.
                if not QuotaFailoverService._may_defer(tx, "no-session"):
                    ready, reason = False, "no-session"
            elif resume.get("resumable") is not True or not str(resume.get("session_id") or ""):
                ready, reason = False, (
                    "not-resumable" if resume.get("resumable") is False else "resume-data-missing"
                )
        if ready and tx.automatic and str(payload.get("idle") or "") != "turn-boundary":
            # Automatic stops nothing on a guess: the window has to have seen a
            # turn boundary, not silence.
            ready, reason = False, "idle-unverified"
        return ready, reason, resume

    @staticmethod
    def _mark_fresh(pane: dict[str, Any], ready: bool, resume: dict[str, Any]) -> None:
        """Whether the pane comes back as a new conversation, by its window's
        last answer: one said to be new may have a conversation by the next."""
        pane.pop("fresh", None)
        if ready and resume.get("fresh") is True and not resume.get("session_id"):
            pane["fresh"], pane["sessionId"] = True, ""

    @staticmethod
    def _may_defer(tx: Transaction, reason: str) -> bool:
        """Whether a pane answering ``reason`` may stay behind while the others
        move: a restart switch that resumes, of an agent whose accounts each
        run in their own config dir. One at work or not answering stays behind
        on an automatic switch only; the user's own waits for it. A pane left on the old
        account then keeps running on it; with one shared credential it could
        not."""
        alone = reason in (DEFERRED_REASON, DRIFTED_REASON) or (
            reason in LEFT_REASONS and tx.agent_key in CONFIG_DIR_SWITCH_AGENTS) or (
            tx.automatic and reason in HOLD_REASONS)
        return (alone and tx.switch_mode == "restart" and tx.restart_strategy == "resume"
                and config_dir_switch(tx.agent_key))

    async def _follow_deferred(self, tx: Transaction, pane_id: str, payload: dict[str, Any]) -> Transaction:
        """A pane the switch left on its account (it waited on a prompt)
        answers again. Still not free: nothing changes. Free: it alone moves
        to the account the pool is on NOW, resuming its conversation, as a
        follow-up transaction of the same incident whose restart is proven and
        settled like any other. No credential moves and the default stays, so
        the follow-up is not an automatic swap and never counts against the
        spacing (the run's one swap already did). An account that cannot take
        the pane (spent, signed out) is never used: the pane stays and the user
        is told. While the active account is a claude key the user chose, the
        pane goes there only by the rule of ``place_left_behind``."""
        from . import api_key_accounts, app
        from .ipc import make_event

        pane = tx.deferred_panes[pane_id]
        incident = self.incidents.get(tx.incident_id)
        if pane.get("follow") or incident is None:
            return tx
        now = self._now()
        ready, reason, resume = self._ack_readiness(tx, payload)
        if not ready and (reason in DEFERRED_WAITING or reason == pane.get("ackReason")):
            return tx
        if now >= self._deferred_expires(incident, pane):
            return await self._end_deferral(tx, incident, pane_id, "stayed", "stuck-expired", now)
        if not ready:
            return await self._end_deferral(tx, incident, pane_id, "stayed", f"pane-{reason or 'refused'}", now)
        if tx.automatic and self.policy_mode() != "auto":
            return await self._end_deferral(tx, incident, pane_id, "stayed", "policy-changed", now)
        target = self._current_slot(tx.agent_key)
        held_on = pane.get("heldFrom") or tx.from_slot_id
        if target != held_on and (
                any(t.open and t.agent_key == tx.agent_key for t in self.transactions.values())
                or any(i.open and i.agent_key == tx.agent_key and i.outgoing_slot_id == target
                       for i in self.incidents.values())):
            # The pool is leaving that account too (or waits to): the pane
            # moves with it, once, instead of onto a spent account first.
            return tx
        if target == held_on:
            # The pool is back on the pane's own account: nothing to move.
            return await self._end_deferral(tx, incident, pane_id, "current", None, now)
        if tx.agent_key == "claude" and api_key_accounts.is_active_claude_key(self):
            # The user made a key active while the pane waited.
            if not self._still_out(incident):
                # Its own account is not known to be out: it goes on there.
                return await self._end_deferral(tx, incident, pane_id, "current", None, now)
            if now < pane.get("lookAt", 0.0):
                return tx
            pane["lookAt"] = now + LOOK_AGAIN_S
            try:
                place = await api_key_accounts.place_left_behind(self, tx.from_slot_id)
            except api_key_accounts.AccountsUnclear:
                pane["lookAt"] = now + self._look_in()
                return tx  # its window asks again
            if not place:
                return await self._end_deferral(tx, incident, pane_id, "stayed", "no-candidate", now)
            if self._budget_retry_after(tx.agent_key, tx.auth_scope) > 0:
                return tx
            # The windows say what the account they reopen it on costs.
            await self._move_to_current(incident, place, [pane_id], ends_run=False)
            return await self._end_deferral(tx, incident, pane_id, "current", f"moved-to:{place}", now)
        try:
            ranked = await self.candidates(tx.agent_key)
        except FailoverRefused as refused:
            return await self._end_deferral(tx, incident, pane_id, "stayed", refused.code.lower(), now)
        if not await self._slot_usable(tx.agent_key, target, ranked):
            return await self._end_deferral(tx, incident, pane_id, "stayed", "no-candidate", now)
        follow = Transaction(
            incident=incident, agent_key=tx.agent_key, auth_scope=tx.auth_scope,
            from_slot_id=tx.from_slot_id, to_slot_id=target, automatic=False,
            idempotency_key=f"follow:{tx.id}:{pane_id}", switch_mode=tx.switch_mode,
            restart_strategy=tx.restart_strategy, epoch=self.epoch(tx.agent_key), now=now,
        )
        follow.follows = tx.id
        follow.state, follow.swapped, follow.epoch_after = "committed", True, self.epoch(tx.agent_key)
        follow.committed_at, follow.committed_monotonic = now, time.monotonic()
        moved = {k: v for k, v in pane.items() if k != "deferredAt"}
        moved.update(ack="ready", ackReason=None, sessionId=str(resume.get("session_id") or ""))
        self._mark_fresh(moved, ready, resume)
        follow.panes = {pane_id: moved}
        if pane_id in tx.restart_owners:
            follow.restart_owners[pane_id] = tx.restart_owners[pane_id]
        self.transactions[follow.id] = follow
        self._idempotency[follow.idempotency_key] = follow.id
        incident.transaction_ids.append(follow.id)
        pane["follow"], pane["followTransactionId"] = "moved", follow.id
        self._disarm_timer(f"deferred:{tx.id}:{pane_id}")
        log.info("quota_failover: incident %s: pane %s answered its prompt; it follows to %s (transaction %s)",
                 incident.id, pane_id, target, follow.id)
        try:
            self.store.record(follow, now=now)
        except Exception:  # noqa: BLE001 — the audit must not mask the outcome
            log.exception("quota_failover: audit write failed for %s", follow.id)
        await app.broadcast(make_event("quota_failover.commit", self._commit_payload(follow, "ok")))
        await self._broadcast_changed()
        return tx

    async def _end_deferral(self, tx: Transaction, incident: Incident, pane_id: str, outcome: str,
                            reason: str | None, now: float) -> Transaction:
        """The held pane will not follow: ``current`` (the pool is back on its
        account), ``closed`` (it is gone) or ``stayed`` (it keeps its account;
        the user hears why, once)."""
        pane = tx.deferred_panes[pane_id]
        pane["follow"], pane["followReason"] = outcome, reason
        self._disarm_timer(f"deferred:{tx.id}:{pane_id}")
        log.info("quota_failover: incident %s: pane %s does not follow (%s, %s)",
                 incident.id, pane_id, outcome, reason)
        if outcome == "stayed" and reason != "policy-changed":
            # The user turned automatic switching off themselves: no notice.
            self._notify_stuck(incident, f"pane-{pane['ackReason']}" if reason == "stuck-expired" else reason,
                               now, final=True, pane=pane)
        await self._broadcast_changed()
        return tx

    @staticmethod
    def _deferred_expires(incident: Incident, pane: dict[str, Any]) -> float:
        """A held pane waits as long as a stopped run does (STUCK_EXPIRE_S, or
        until the spent window resets, if sooner), counted from when it was
        found waiting."""
        at = float(pane["deferredAt"])
        expires = at + STUCK_EXPIRE_S
        if incident.resets_at is not None and at < incident.resets_at < expires:
            expires = incident.resets_at
        return expires

    def _arm_deferred(self, tx: Transaction, pane_id: str) -> None:
        """A held pane is looked at again when its wait runs out
        (DEFERRED_WAIT_S after it was found waiting): from then it counts as
        stopped and is reminded about like a stopped run, every
        STUCK_REMIND_EVERY_S, until it expires."""
        pane = tx.deferred_panes[pane_id]
        incident = self.incidents.get(tx.incident_id)
        if incident is None or pane.get("follow"):
            return
        reminded = pane.get("remindedAt")
        remind = (float(pane["deferredAt"]) + DEFERRED_WAIT_S if reminded is None
                  else float(reminded) + STUCK_REMIND_EVERY_S)
        due = min(remind, self._deferred_expires(incident, pane))
        self._arm_timer(f"deferred:{tx.id}:{pane_id}", max(0.0, due - self._now()))

    async def _deferred_due(self, tx_id: str, pane_id: str, now: float) -> None:
        tx = self.transactions.get(tx_id)
        pane = tx.deferred_panes.get(pane_id) if tx is not None else None
        incident = self.incidents.get(tx.incident_id) if tx is not None else None
        if tx is None or pane is None or incident is None or pane.get("follow"):
            return
        if not self._term_open(pane["termId"]):
            await self._end_deferral(tx, incident, pane_id, "closed", None, now)
        elif now >= self._deferred_expires(incident, pane):
            await self._end_deferral(tx, incident, pane_id, "stayed", "stuck-expired", now)
        else:
            if now >= float(pane.get("remindedAt") or pane["deferredAt"]) + (
                    DEFERRED_WAIT_S if pane.get("remindedAt") is None else STUCK_REMIND_EVERY_S):
                if pane.get("remindedAt") is None:
                    # The wait ran out: for this pane the run stands still.
                    log.info(
                        "quota_failover: incident %s stopped (pane-%s): pane %s (%s) is still not ready "
                        "after %ds; it stays on %s (transaction %s)",
                        incident.id, pane.get("ackReason") or DEFERRED_REASON, pane_id,
                        str(pane.get("workspacePath") or ""),
                        round(now - float(pane["deferredAt"])), tx.from_slot_id, tx.id,
                    )
                pane["remindedAt"] = now
                pane["reminders"] = int(pane.get("reminders") or 0) + 1
                if pane["ackReason"] == DEFERRED_REASON:
                    # The reminder says the pane waits for an answer; for
                    # another reason the mark on the pane tells the user.
                    self._notify_stuck(incident, f"pane-{DEFERRED_REASON}", now, final=False, pane=pane)
            self._arm_deferred(tx, pane_id)

    async def cancel(self, transaction_id: str, reason: str = "user-cancelled") -> Transaction:
        tx = self.transactions.get(transaction_id)
        if tx is None:
            raise FailoverRefused("NOT_FOUND", "unknown transaction")
        if not tx.open:
            raise FailoverRefused("BAD_STATE", f"transaction is {tx.state}")
        now = self._now()
        self._withdraw(tx, reason, now)
        await self._broadcast_changed()
        return tx

    async def cancel_confirmation(self, transaction_id: str) -> Transaction:
        """A "no" to the new-conversation question. It cancels only while the question is
        still open: once another side (the window's dialog or a chat card) said yes, a late
        no is refused instead of undoing a switch already under way."""
        tx = self.transactions.get(transaction_id)
        if tx is None:
            raise FailoverRefused("NOT_FOUND", "unknown transaction")
        if tx.state != "awaiting-confirmation":
            raise FailoverRefused("BAD_STATE", f"transaction is {tx.state}, not awaiting confirmation")
        return await self.cancel(transaction_id)

    def _withdraw(self, tx: Transaction, reason: str, now: float) -> None:
        """Cancel an un-committed transaction AND settle its incident: an
        incident left in waiting-safe / switching with no open transaction
        would read as "switching" forever and swallow the next report."""
        self._close_transaction(tx, "cancelled", reason, now)
        incident = self.incidents.get(tx.incident_id)
        if incident is not None and incident.open and incident.state in (
            "detected", "waiting-safe", "switching",
        ):
            incident.reason = reason
            incident.state = "notify-stopped"
            incident.updated_at = now

    def _close_transaction(self, tx: Transaction, state: str, reason: str, now: float) -> None:
        self._disarm_timer(tx.id)
        self._disarm_timer(f"recommit:{tx.id}")
        self._given_up[tx.incident_id] = tx.id
        tx.state = state
        tx.reason = reason
        tx.closed_at = now
        try:
            self.store.record(tx, now=now)
        except Exception:  # noqa: BLE001 — the audit must not mask the outcome
            log.exception("quota_failover: audit write failed for %s", tx.id)

    async def _commit(self, tx: Transaction, incident: Incident) -> None:
        """``_commit_once``; an automatic run whose target could not be used
        goes on to the next account (with the switch lock released)."""
        await self._commit_once(tx, incident)
        if tx.try_next:
            tx.try_next = False
            await self._go_on(incident)

    async def _commit_once(self, tx: Transaction, incident: Incident) -> None:
        """Move the credentials. Under the agent's switch_lock: re-read the
        active account and the epoch, re-list the pool's panes (a pane spawned
        after the prepare must not slip across the commit boundary), re-check
        the target can sign in, then swap. Never forces, never kills."""
        from . import app
        from .credential_vault import vault_to_thread
        from .usage_service import service
        from .ws_handlers import _running_login_terminals

        vault = app.credential_vault
        now = self._now()
        incident.state = "switching"
        incident.updated_at = now
        lock = vault.switch_lock(tx.agent_key)
        try:
            await asyncio.wait_for(lock.acquire(), timeout=10.0)
        except asyncio.TimeoutError:
            if tx.open:
                self._fail(tx, incident, "failed", "switch-lock-timeout", now)
            else:
                self._settle_stopped(incident, tx.reason or "switch-lock-timeout", now)
            return
        try:
            guard = getattr(vault, "require_store_mutation", None)
            if guard is not None:
                try:
                    await vault_to_thread(guard, tx.agent_key)
                except ValueError:
                    self._fail(tx, incident, "failed", "credential-store-unverified", now)
                    return
            # The wait for the lock (and every await below) is a window in
            # which the user may have cancelled, switched by hand or turned
            # auto off. Nothing here may revive a closed transaction.
            refused = self._recheck_locked(tx)
            if refused is not None:
                if tx.open:
                    self._fail(tx, incident, "cancelled", refused, now)
                else:
                    self._settle_stopped(incident, tx.reason or refused, now)
                return
            if tx.switch_mode != "hot":
                # A pane held on a prompt stays where it is: it is neither
                # waited for nor moved by this commit.
                held = {p["termId"] for p in tx.deferred_panes.values()}
                live = [
                    p for p in self._affected_terminals(tx.auth_scope)
                    if (p["paneId"] or p["termId"]) not in tx.overridden_panes and p["termId"] not in held
                ]
                known = {p["termId"] for p in tx.panes.values()}
                spawned = [p for p in live if p["termId"] not in known]
                if spawned:
                    # A pane opened (or rebuilt) after the prepare joins the
                    # queue rather than cancelling the switch (12-11): it is
                    # parked like a busy pane and asked once it is free, so
                    # nothing crosses the commit boundary unasked.
                    for p in spawned:
                        tx.panes[p["paneId"] or p["termId"]] = dict(p)
                    if not self._may_defer(tx, "busy"):
                        self._park_busy(tx, incident, spawned, now)
                        return
                    for p in spawned:
                        self._hold(tx, incident, p["paneId"] or p["termId"], "busy", now)
                    live = [p for p in live if p not in spawned]
                if self._scope_unknown_panes(live):
                    self._fail(tx, incident, "cancelled", "pane-scope-unknown", now)
                    return
                answers = {p["paneId"]: tx.panes.get(p["paneId"], {}) for p in live}
                busy = [
                    p for p in live if p["paneId"] and self._pane_busy(
                        p["paneId"], acked=answers[p["paneId"]].get("ackedMonotonic"),
                        asks=answers[p["paneId"]].get("asks") is True)
                ]
                if busy and not self._may_defer(tx, "busy"):
                    # A pane started a turn after its window said it was idle.
                    # Busy waits, as it does at the ack: the transaction goes
                    # back to waiting-safe and the panes are asked again.
                    self._park_busy(tx, incident, busy, now)
                    return
                for p in busy:
                    self._hold(tx, incident, p["paneId"], "busy", now)
            profile_to = self._profile(tx.agent_key, tx.to_slot_id)
            if tx.to_slot_id != DEFAULT_SLOT_ID:
                if _running_login_terminals(tx.agent_key, tx.to_slot_id):
                    self._fail(tx, incident, "cancelled", "login-pending", now)
                    return
                if not config_dir_switch(tx.agent_key) and await vault_to_thread(
                        login_pending, vault, tx.agent_key, tx.to_slot_id):
                    try:
                        await vault_to_thread(
                            functools.partial(
                                vault.harvest_login_home, tx.agent_key, tx.to_slot_id,
                                **scope_kwargs(vault.harvest_login_home, tx.agent_key, profile_to),
                            )
                        )
                    except Exception as err:  # noqa: BLE001 — credentials untouched
                        self._fail(tx, incident, "failed", "login-harvest-failed", now, str(err))
                        return
            # The live credential must still be the outgoing account's: a
            # sign-in against the live store (a vendor with no login isolation)
            # replaces it, and capturing THAT into the outgoing slot would
            # destroy the outgoing account's only copy.
            moves_credentials = not config_dir_switch(tx.agent_key)
            drift = "none" if not moves_credentials else await vault_to_thread(
                live_drift, vault, tx.agent_key, tx.from_slot_id,
                scope_of(tx.agent_key, self._profile(tx.agent_key, tx.from_slot_id)),
            )
            assumed = False
            if drift == "unverifiable" and tx.assume_live_is_current:
                # The user's word applies to the payload they were shown: the
                # fingerprint from the refusal must still be the live one.
                current_fp = await vault_to_thread(
                    live_fingerprint, vault, tx.agent_key,
                    scope_of(tx.agent_key, self._profile(tx.agent_key, tx.from_slot_id)),
                )
                assumed = bool(current_fp) and current_fp == tx.assumed_fingerprint
            if drift == "drifted" or (drift == "unverifiable" and not assumed):
                # Who is live, for the notice (display identity only, never a
                # secret): the same record the manual route shows.
                try:
                    tx.live_identity = await vault_to_thread(vault.identity, tx.agent_key)
                except Exception:  # noqa: BLE001
                    tx.live_identity = None
                tx.live_fingerprint = await vault_to_thread(
                    live_fingerprint, vault, tx.agent_key,
                    scope_of(tx.agent_key, self._profile(tx.agent_key, tx.from_slot_id)),
                )
                self._fail(tx, incident, "cancelled",
                           "live-drift" if drift == "drifted" else "live-drift-unverified", now)
                return
            login_state = await vault_to_thread(self._login_state, tx.agent_key, tx.to_slot_id)
            if login_state != "ok" and (tx.automatic or login_state == "login-pending"):
                # Automatic never restores an account that cannot authenticate:
                # that signs the user out with nobody at the keyboard.
                self._fail(tx, incident, "cancelled", f"target-{login_state}", now)
                if tx.automatic:
                    self._tell_stopped(incident, now)
                return
            switch_kwargs: dict[str, Any] = {}
            scope = tx.auth_scope.split(":", 1)[1] if ":" in tx.auth_scope else None
            if scope:
                try:
                    if "scope" in inspect.signature(vault.switch).parameters:
                        switch_kwargs["scope"] = scope
                except (TypeError, ValueError):
                    pass
            if tx.bound_to_candidates:
                # The ranking may have changed while we waited (a newer limit
                # message stamped the ledger, a login expired): re-verify the
                # target is still eligible before anything moves.
                try:
                    await self._require_eligible(tx.agent_key, tx.to_slot_id, allow_tried=True,
                                                 auto_run=incident if tx.automatic else None)
                except FailoverRefused as refused_err:
                    if not tx.open:
                        # Cancelled while the ranking was read: that stands.
                        self._settle_stopped(incident, tx.reason or refused_err.code.lower(), now)
                        return
                    self._fail(tx, incident, "cancelled", refused_err.code.lower(), now)
                    if tx.automatic and refused_err.details.get("excluded") == "exhausted":
                        # It ran out while the panes were asked. Once it has
                        # quota again the run may choose it anew.
                        self._idempotency.pop(tx.idempotency_key, None)
                        if incident.early:
                            incident.reason = "target-exhausted"
                        else:
                            incident.state, incident.reason, tx.try_next = "detected", None, True
                    elif tx.automatic:
                        self._tell_stopped(incident, now)
                    return
            # Point of no return: the last await is behind us. Re-verify the
            # transaction is still wanted, then write the durable intent —
            # a swap that cannot be recorded is not attempted.
            refused = self._recheck_locked(tx)
            if refused is not None:
                if tx.open:
                    self._fail(tx, incident, "cancelled", refused, now)
                else:
                    self._settle_stopped(incident, tx.reason or refused, now)
                return
            tx.state = "swapping"
            try:
                self.store.record(tx, now=self._now())
            except Exception as err:  # noqa: BLE001 — nothing moved yet; refuse cleanly
                tx.state = "preparing"
                self._fail(tx, incident, "failed", "audit-write-failed", now, str(err))
                return
            try:
                if moves_credentials:
                    await vault_to_thread(
                        functools.partial(
                            vault.switch, tx.agent_key, tx.from_slot_id, tx.to_slot_id, **switch_kwargs
                        )
                    )
                elif tx.agent_key in ("codex", "kimi"):
                    # codex / kimi outside Navide follow the switch: the real
                    # home's login link now names the incoming account.
                    from . import account_homes, app

                    await vault_to_thread(
                        account_homes.point_real_home, vault, app.cli_profiles_store,
                        tx.agent_key, tx.to_slot_id, tx.from_slot_id,
                    )
            except Exception as err:  # noqa: BLE001 — switch() rolled the live state back
                # The vault refuses a credential store it cannot account for
                # (copilot storeTokenPlaintext) before any write — name that
                # apart from a swap that failed midway. Neither tries this
                # account again; an automatic run tries the next one after the
                # latter (the former is the same for every account).
                reason = "credential-source-unknown" if "storeTokenPlaintext" in str(err) else "swap-failed"
                self._fail(tx, incident, "failed", reason, now, str(err))
                if tx.automatic and reason == "swap-failed":
                    incident.failed.add(tx.to_slot_id)
                    incident.state, incident.reason, tx.try_next = "detected", "swap-failed-next", True
                return
            # Credentials moved: this counts, whatever the bookkeeping below does.
            tx.swapped = True
            self._retire_failed_resumes(tx.agent_key, now, keep=tx)
            if incident.early:
                incident.early = False
                self._note_ran_out(tx.agent_key, tx.from_slot_id, incident.detected_at, incident.resets_at,
                                   incident.window_kind)
            self._gone_to.add((tx.agent_key, tx.to_slot_id))
            tx.committed_at = self._now()
            tx.committed_monotonic = time.monotonic()
            self._last_commit_monotonic[tx.agent_key] = tx.committed_monotonic
            tx.epoch_after = self._bump_epoch(tx.agent_key)
            # Invalidate the usage poller's view while the lock is still held:
            # a read that started under the outgoing account must not be
            # filed as the incoming one's figure in the gap before the
            # announcement below.
            try:
                service.begin_switch_epoch(
                    tx.agent_key, None if tx.to_slot_id == DEFAULT_SLOT_ID else tx.to_slot_id,
                    reading=login_state == "ok",
                )
            except Exception:  # noqa: BLE001
                log.exception("quota_failover: usage epoch bump failed")
            try:
                app.cli_profiles_store.set_default(
                    tx.agent_key, None if tx.to_slot_id == DEFAULT_SLOT_ID else tx.to_slot_id
                )
                if not tx.automatic:
                    self._leave_key(tx.agent_key, tx.committed_at)
                tx.state = "committed"
                tx.hot_switched_panes = self.rebind_hot_panes(tx.agent_key, tx.to_slot_id, tx.auth_scope)
            except Exception as err:  # noqa: BLE001 — live state moved; say so, do not roll back
                tx.state = "partial"
                tx.error = str(err)
                tx.reason = "default-persist-failed"
                self._note_unreconciled(tx)
                try:
                    tx.live_identity = await vault_to_thread(vault.identity, tx.agent_key)
                except Exception:  # noqa: BLE001
                    tx.live_identity = None
            try:
                self.store.record(tx, now=tx.committed_at)
                if self.audit_degraded:
                    self.audit_degraded = None
            except Exception as err:  # noqa: BLE001
                # The intent row stays as "swapping" and keeps counting. What
                # cannot be reconciled stops automatic switching (see
                # begin_switch) rather than being treated as a clean success.
                log.exception("quota_failover: audit write failed for %s", tx.id)
                tx.state = "partial"
                tx.reason = "audit-write-failed"
                tx.error = str(err)
                self.audit_degraded = str(err)
            incident.state = "settling"
            incident.reason = None if tx.state == "committed" else tx.reason
            incident.updated_at = tx.committed_at
            if login_state != "ok":
                tx.reason = f"target-{login_state}"
        finally:
            lock.release()
        await self._after_commit(tx, incident, login_state)

    def _recheck_locked(self, tx: Transaction) -> str | None:
        """Why the swap must not proceed, or None. Run under the switch lock,
        both right after acquiring it and again after the last await before
        the credentials move."""
        if not tx.open and tx.state != "swapping":
            return tx.reason or "cancelled"
        current = self._current_slot(tx.agent_key)
        if current != tx.from_slot_id or self.epoch(tx.agent_key) != tx.epoch_before:
            return "stale-state"
        if tx.automatic:
            if self.policy_mode() != "auto":
                return "policy-changed"
            if self.audit_degraded:
                return "auto_budget_unverifiable"
            if self._budget_retry_after(tx.agent_key, tx.auth_scope) > 0:
                return "auto_budget_exhausted"
        return None

    def _park_busy(self, tx: Transaction, incident: Incident, busy: list[dict[str, Any]], now: float) -> None:
        """Commit found ``busy`` panes working: wait instead of cancelling.

        The panes' acks no longer hold, so they are marked busy and asked
        again (``recommit:<id>``) once the backend no longer sees them
        working; the waiting-safe ceiling (WAIT_SAFE_MAX_S) still applies."""
        for p in busy:
            entry = tx.panes.get(p["paneId"] or p["termId"])
            if entry is not None:
                entry["ack"] = "busy"
                entry["ackReason"] = BUSY_AT_COMMIT
        if tx.state != "waiting-safe" or tx.waiting_since is None:
            tx.state = "waiting-safe"
            tx.waiting_since = tx.waiting_since or now
        # ack() disarmed the ceiling before this commit: arm it again on every
        # park, counted from when the waiting began, so a pane that never
        # reads as free still ends the run at WAIT_SAFE_MAX_S.
        self._arm_timer(tx.id, max(0.0, tx.waiting_since + WAIT_SAFE_MAX_S - now))
        incident.state = "waiting-safe"
        incident.updated_at = now
        self._arm_timer(f"recommit:{tx.id}", BUSY_RECHECK_S)

    async def _recommit(self, tx: Transaction, incident: Incident) -> None:
        """Ask again for the panes the commit found working, once none of
        them is still working; their windows answer as they did to prepare."""
        from .ipc import make_event

        by_owner: dict[Any, list[dict[str, Any]]] = {}
        for key, pane in list(tx.panes.items()):
            if pane.get("ackReason") != BUSY_AT_COMMIT:
                continue
            owner = self._owner_of(pane["termId"])
            term = getattr(getattr(owner, "terminals", None), "get", lambda _t: None)(pane["termId"])
            if owner is None or getattr(owner, "dead", False) or term is None or getattr(term, "closed", False):
                # Closed while it waited: there is nothing left to move, and
                # the commit re-lists the live panes anyway.
                del tx.panes[key]
                continue
            by_owner.setdefault(owner, []).append(pane)
        parked = [p for panes in by_owner.values() for p in panes]
        # Only its window can tell whether a pane is still on the question it was on.
        if any(p["paneId"] and self._pane_busy(p["paneId"], asks=p.get("asks") is True) for p in parked):
            self._arm_timer(f"recommit:{tx.id}", BUSY_RECHECK_S)
            return
        if not parked:
            if all(p["ack"] == "ready" for p in tx.panes.values()):
                self._disarm_timer(tx.id)
                await self._commit(tx, incident)
            await self._broadcast_changed()
            return
        for pane in parked:
            pane["ack"] = None
            pane["ackReason"] = None
        for owner, panes in by_owner.items():
            await owner.send_json(make_event("quota_failover.prepare", {
                "transactionId": tx.id,
                "incidentId": incident.id,
                "agentKey": tx.agent_key,
                "authScope": tx.auth_scope,
                "fromSlotId": tx.from_slot_id,
                "toSlotId": tx.to_slot_id,
                "restartStrategy": tx.restart_strategy,
                "automatic": tx.automatic,
                "deadlineAt": _now_iso((tx.waiting_since or self._now()) + WAIT_SAFE_MAX_S),
                "panes": [
                    {"paneId": p["paneId"], "termId": p["termId"],
                     "agentKey": p["agentKey"], "workspacePath": p["workspacePath"]}
                    for p in panes
                ],
            }))
        await self._broadcast_changed()

    def _settle_stopped(self, incident: Incident, reason: str, now: float) -> None:
        """A transaction closed while its commit was waiting: the incident it
        left in "switching" must not keep saying so."""
        if incident.open and incident.state in ("detected", "waiting-safe", "switching"):
            incident.state = "notify-stopped"
            incident.reason = reason
            incident.updated_at = now

    def _fail(self, tx: Transaction, incident: Incident, state: str, reason: str,
              now: float, error: str | None = None) -> None:
        tx.error = error
        self._close_transaction(tx, state, reason, now)
        incident.state = "notify-stopped"
        incident.reason = reason
        incident.updated_at = now

    async def _after_commit(self, tx: Transaction, incident: Incident, login_state: str) -> None:
        from . import app
        from .ipc import make_event
        from .usage_service import service
        from .ws_handlers import _broadcast_profiles_changed

        try:
            await _broadcast_profiles_changed("set_default", agent_key=tx.agent_key, forced=False,
                                              hot_switched_panes=tx.hot_switched_panes)
        except Exception:  # noqa: BLE001
            log.exception("quota_failover: profiles broadcast failed")
        try:
            # The epoch and the pending mark were set inside the lock; this
            # only publishes them and queues the fresh read.
            await service.announce_switch(
                tx.agent_key, None if tx.to_slot_id == DEFAULT_SLOT_ID else tx.to_slot_id,
                reading=login_state == "ok", mark=False,
            )
        except Exception:  # noqa: BLE001
            log.exception("quota_failover: usage announcement failed")
        await app.broadcast(make_event("quota_failover.commit", self._commit_payload(tx, login_state)))
        self._notify_commit_listeners(tx, login_state)
        self._arm_timer(f"settle:{tx.id}", SETTLE_TIMEOUT_S)
        for older in list(self.transactions.values()):
            # A pane an earlier switch left behind is this switch's now: moved
            # by it, or held by it. One wait per pane, or both would move it.
            for pane_id, pane in list(older.deferred_panes.items()):
                if older is tx or pane.get("follow") or not (pane_id in tx.panes or pane_id in tx.deferred_panes):
                    continue
                if pane_id in tx.deferred_panes:
                    # The account it really runs on, not the one this switch left.
                    tx.deferred_panes[pane_id]["heldFrom"] = pane.get("heldFrom") or older.from_slot_id
                await self._end_deferral(older, self.incidents.get(older.incident_id, incident), pane_id,
                                         "closed", None, self._now())
        for pane_id in tx.deferred_panes:
            self._arm_deferred(tx, pane_id)

    @staticmethod
    def _commit_payload(tx: Transaction, login_state: str) -> dict[str, Any]:
        """The ``quota_failover.commit`` event: the windows restart the listed
        panes onto ``toSlotId``."""
        return {
            "transactionId": tx.id,
            "incidentId": tx.incident_id,
            "agentKey": tx.agent_key,
            "authScope": tx.auth_scope,
            "fromSlotId": tx.from_slot_id,
            "toSlotId": tx.to_slot_id,
            "epoch": tx.epoch_after,
            "switchMode": tx.switch_mode,
            "restartStrategy": tx.restart_strategy,
            "state": tx.state,
            "hotSwitchedPanes": tx.hot_switched_panes,
            "overriddenPanes": list(tx.overridden_panes),
            "needsLogin": login_state != "ok",
            "needsLoginReason": None if login_state == "ok" else login_state,
            "panes": [
                {"paneId": p["paneId"], "termId": p["termId"],
                 "agentKey": p["agentKey"], "workspacePath": p["workspacePath"],
                 **({"fresh": True} if p.get("fresh") else {})}
                for p in tx.panes.values()
            ],
            **({"followsTransactionId": tx.follows} if tx.follows else {}),
        }

    def _notify_commit_listeners(self, tx: Transaction, login_state: str) -> None:
        event = {
            "transactionId": tx.id,
            "agentKey": tx.agent_key,
            "fromSlotId": tx.from_slot_id,
            "toSlotId": tx.to_slot_id,
            "automatic": tx.automatic,
            "state": tx.state,
            "needsLogin": login_state != "ok",
            "paneIds": sorted({str(p.get("paneId") or "") for p in [*tx.panes.values(), *tx.hot_switched_panes]} - {""}),
            "overriddenPaneIds": list(tx.overridden_panes),
        }
        for listener in list(_commit_listeners):
            try:
                asyncio.ensure_future(listener(dict(event))).add_done_callback(_listener_done)
            except Exception:  # noqa: BLE001 — a notice must never reach the switch
                log.exception("quota_failover: a commit listener could not start")

    # ── readiness after a switch ──────────────────────────────────────────

    def readiness_targets(self, transaction_id: str) -> list[str]:
        """The panes a committed switch moved, each by the id it holds now: a
        restarted pane reported its replacement through settle."""
        tx = self.transactions.get(transaction_id)
        if tx is None:
            return []
        ids = [str(p.get("newPaneId") or p.get("paneId") or "") for p in tx.panes.values()]
        ids += [str(p.get("paneId") or "") for p in tx.hot_switched_panes]
        return [i for i in dict.fromkeys(ids) if i]

    async def record_readiness(self, transaction_id: str, rows: list[dict[str, Any]]) -> None:
        """Keep what the readiness check found on the switch's incident."""
        tx = self.transactions.get(transaction_id)
        incident = self.incidents.get(tx.incident_id) if tx is not None else None
        if incident is None:
            return
        now = self._now()
        incident.readiness = [{**r, "checkedAt": _now_iso(now)} for r in rows]
        incident.updated_at = now
        await self._broadcast_changed()

    # ── settling ──────────────────────────────────────────────────────────

    def _restart_context(self, transaction_id: str, pane_id: str) -> tuple[Transaction, dict[str, Any]]:
        tx = self.transactions.get(transaction_id)
        if tx is None:
            raise FailoverRefused("NOT_FOUND", "unknown transaction")
        pane = tx.panes.get(pane_id)
        if (pane is None or tx.switch_mode != "restart" or not tx.swapped or tx.closed_at is not None
                or tx.state not in ("committed", "partial")
                or tx.state == "partial" and tx.reason != "resume-failed"):
            raise FailoverRefused("BAD_RESTART_PROOF", "no committed restart for this pane")
        if tx.epoch_after != self.epoch(tx.agent_key) or self._current_slot(tx.agent_key) != tx.to_slot_id:
            raise FailoverRefused("STALE_EPOCH", "the restart belongs to an earlier account switch")
        return tx, pane

    @staticmethod
    def _restart_provenance_matches(tx: Transaction, pane: dict[str, Any], agent_key: str,
                                    metadata: dict[str, Any]) -> bool:
        return (
            agent_key == pane["agentKey"]
            and metadata.get("workspace_path") == pane["workspacePath"]
            and metadata.get("auth_scope") == tx.auth_scope
            and metadata.get("credential_source") == "vault"
            and metadata.get("launch_profile_id") == tx.to_slot_id
            and metadata.get("credential_epoch") == tx.epoch_after
            and not metadata.get("login_profile_id")
            and QuotaFailoverService._store_matches(agent_key, metadata)
            and metadata.get("credential_store_id") == pane.get("credentialStoreId")
        )

    def validate_restart_spawn(self, transaction_id: str, pane_id: str, *, owner: Any,
                               agent_key: str, metadata: dict[str, Any]) -> None:
        """Validate a renderer's spawn claim while the credential lock is held."""
        tx, pane = self._restart_context(transaction_id, pane_id)
        if not tx.unsettled:
            raise FailoverRefused("BAD_RESTART_PROOF", "the restart has already settled")
        expected_owner = self._owner_of(pane["termId"]) or tx.restart_owners.get(pane_id)
        if owner is not expected_owner or not self._restart_provenance_matches(tx, pane, agent_key, metadata):
            raise FailoverRefused("BAD_RESTART_PROOF", "restart owner or credential provenance differs")
        previous_id = tx.restart_terms.get(pane_id)
        previous_owner = self._owner_of(previous_id) if previous_id else None
        previous = previous_owner.terminals.get(previous_id) if previous_owner is not None else None
        if previous is not None and not getattr(previous, "closed", False):
            raise FailoverRefused("BAD_RESTART_PROOF", "this pane already has a live restart")

    def record_restart_spawn(self, transaction_id: str, pane_id: str, term_id: str) -> None:
        tx = self.transactions[transaction_id]
        tx.restart_terms[pane_id] = term_id
        owner = self._owner_of(term_id)
        term = owner.terminals.get(term_id) if owner is not None else None
        if term is not None:
            tx.panes[pane_id].update(newPaneId=term.pane_id, newTermId=term_id, newSessionId="")
        if tx.state == "partial" and tx.reason == "resume-failed" and tx.panes[pane_id].get("settle") == "failed":
            tx.retry_requested = True

    def hand_on_restart(self, transaction_id: str, pane_id: str, old: Any, new: Any) -> None:
        """The same restart is asked for again on a new connection: what the
        old one was entitled to start, the new one is. Nothing changes when it
        was not the entitled one; validate_restart_spawn judges as ever."""
        tx = self.transactions.get(transaction_id)
        pane = tx.panes.get(pane_id) if tx is not None else None
        if pane is not None and (self._owner_of(pane["termId"]) or tx.restart_owners.get(pane_id)) is old:
            tx.restart_owners[pane_id] = new

    def note_pty_owner(self, term_id: str, owner: Any) -> None:
        """Keep a verified PTY takeover after a reconnect, even if it is then killed."""
        if self._owner_of(term_id) is not owner or owner.terminals.get(term_id) is None:
            return
        for tx in self.transactions.values():
            if not tx.unsettled and not tx.open:
                continue
            for pane_id, pane in tx.panes.items():
                if term_id in (pane["termId"], tx.restart_terms.get(pane_id)):
                    tx.restart_owners[pane_id] = owner

    def _restart_proof(self, tx: Transaction, pane: dict[str, Any], payload: dict[str, Any],
                       owner: Any = None) -> tuple[str, str, str]:
        from . import app

        self._restart_context(tx.id, pane["paneId"])
        term_id = str(payload.get("term_id") or pane.get("newTermId") or "")
        actual_owner = self._owner_of(term_id)
        term = actual_owner.terminals.get(term_id) if actual_owner is not None else None
        if (term is None or getattr(term, "closed", False)
                or owner is not None and owner is not actual_owner
                or tx.committed_monotonic is None
                or not self._restart_provenance_matches(tx, pane, term.agent_key, term.metadata)):
            raise FailoverRefused("BAD_RESTART_PROOF", "PTY owner, start or credential provenance differs")
        if float(getattr(term, "started_monotonic", 0) or 0) <= tx.committed_monotonic:
            # On the account switched to, and only opened before the switch was
            # recorded as made: the one refusal a window may take as a restart elsewhere.
            raise FailoverRefused("BAD_RESTART_PROOF", "PTY owner, start or credential provenance differs",
                                  {"reason": "started-before-commit"})
        new_pane_id = str(term.pane_id)
        if payload.get("new_pane_id") and str(payload["new_pane_id"]) != new_pane_id:
            raise FailoverRefused("BAD_RESTART_PROOF", "new pane does not own the PTY")
        if pane.get("newTermId") and pane["newTermId"] != term_id and pane.get("settle") != "failed":
            raise FailoverRefused("BAD_RESTART_PROOF", "restart PTY changed after settlement")
        claimed_tx = term.metadata.get("quota_transaction_id")
        if claimed_tx:
            if (claimed_tx != tx.id or term.metadata.get("quota_original_pane_id") != pane["paneId"]
                    or tx.restart_terms.get(pane["paneId"]) != term_id):
                raise FailoverRefused("BAD_RESTART_PROOF", "PTY belongs to another restart")
        elif tx.restart_strategy != "resume":
            raise FailoverRefused("BAD_RESTART_PROOF", "new conversation has no validated spawn claim")
        elif actual_owner is not (self._owner_of(pane["termId"]) or tx.restart_owners.get(pane["paneId"])):
            raise FailoverRefused("BAD_RESTART_PROOF", "legacy resume belongs to another owner")
        expected = str(pane.get("sessionId") or "") if tx.restart_strategy == "resume" else ""
        session_id = str(payload.get("session_id") or pane.get("newSessionId") or expected)
        if expected and session_id != expected and not self._went_on(
                pane["workspacePath"], new_pane_id, expected, session_id):
            raise FailoverRefused("BAD_RESTART_PROOF", "resumed session differs from prepare")
        if expected or session_id:
            bound_pane, workspace, _stage = app.attribution.pane_for_session(session_id)
            if bound_pane != new_pane_id or workspace != pane["workspacePath"]:
                raise FailoverRefused("BAD_RESTART_PROOF", "session is not bound to the restarted pane")
        elif tx.restart_strategy == "resume" and not pane.get("fresh"):
            raise FailoverRefused("BAD_RESTART_PROOF", "expected resume session is missing")
        return new_pane_id, term_id, session_id

    @staticmethod
    def _went_on(workspace: str, pane_id: str, prepared: str, reported: str) -> bool:
        """Whether the pane's own record says it was moved from the prepared conversation
        to the reported one as it was restarted (app._follow_only_newer)."""
        from . import app

        project = app.project_store.peek(workspace)
        record = next((p for p in project.panes if p.pane_id == pane_id), None) if project else None
        return record is not None and record.session_id == reported and record.moved_from == prepared

    async def settle(self, payload: dict[str, Any], *, owner: Any = None) -> Transaction:
        """Per-pane restart evidence from the renderer: ``resumed`` (with the
        session id it landed on), ``failed`` (with why), or ``turn-complete``
        (the pane finished a whole turn under the new account — the recovery
        evidence for a vendor with no quota API), or ``held`` (its turn to
        restart came while it had something a restart would lose: nothing was
        closed, and it waits like a pane held at the prepare). A late turn from before the
        commit is not evidence: the activity stamp must be newer than the
        commit."""
        tx = self.transactions.get(str(payload.get("transaction_id") or ""))
        if tx is None:
            raise FailoverRefused("NOT_FOUND", "unknown transaction")
        if not tx.unsettled and tx.state not in ("committed", "partial"):
            raise FailoverRefused("BAD_STATE", f"transaction is {tx.state}")
        incident = self.incidents[tx.incident_id]
        pane_id = str(payload.get("pane_id") or "")
        outcome = str(payload.get("outcome") or "")
        now = self._now()
        pane = tx.panes.get(pane_id)
        if pane is None:
            raise FailoverRefused("BAD_REQUEST", f"pane {pane_id} is not part of this transaction")
        if outcome == "turn-complete":
            if self._turn_completed_after_commit(tx, pane, payload, owner=owner) and incident.open \
                    and incident.state == "settling" and tx.state == "committed" \
                    and self._restarts_settled(tx) and self._run_settled(incident, tx):
                self._close_incident(incident, "ready", "turn-complete", now)
                self._disarm_timer(f"settle:{tx.id}")
            await self._broadcast_changed()
            return tx
        reason = str(payload.get("reason") or "busy")
        if outcome == "held" and (self._may_defer(tx, reason) or tx.follows is not None) and not pane.get("settle"):
            pane["ack"], pane["ackReason"], pane["deferredAt"] = "deferred", reason, now
            tx.deferred_panes[pane_id] = tx.panes.pop(pane_id)
            self._arm_deferred(tx, pane_id)
            if tx.follows is not None:
                tx.closed_at = now
            elif tx.closed_at is None and incident.state == "settling":
                self._arm_timer(f"settle:{tx.id}", SETTLE_TIMEOUT_S)
            log.info("quota_failover: incident %s: pane %s is held at its restart (%s); it stays on %s (transaction %s)",
                     incident.id, pane_id, reason, tx.from_slot_id, tx.id)
            await self._broadcast_changed()
            return tx
        if outcome not in ("resumed", "failed", "new-conversation"):
            raise FailoverRefused("BAD_REQUEST", f"unknown settle outcome: {outcome!r}")
        if outcome == "failed" and reason in ("open-elsewhere", "restarted-elsewhere"):
            # Its CLI has ended and another pane runs the conversation, or the
            # user's own switch restarted it first: there is nothing to bring
            # back, and nothing to stop the run for.
            outcome = "resumed"
        elif outcome in ("resumed", "new-conversation"):
            if outcome != ("resumed" if tx.restart_strategy == "resume" else "new-conversation"):
                raise FailoverRefused("BAD_RESTART_PROOF", "outcome differs from the restart strategy")
            new_pane_id, term_id, session_id = self._restart_proof(tx, pane, payload, owner)
            pane.update(newPaneId=new_pane_id, newTermId=term_id, newSessionId=session_id)
        pane["settle"] = outcome
        pane["settleReason"] = str(payload.get("reason") or "") or None
        if outcome == "failed":
            tx.state = "partial"
            tx.reason = "resume-failed"
            if incident.open and tx.follows is None:
                self._close_incident(incident, "notify-stopped", "resume-failed", now)
            elif tx.follows is not None and not incident.open:
                # A held pane that could not follow: the run's row offers the
                # retry, as for a pane of the switch itself. An open run is left
                # to finish its own restarts.
                incident.state, incident.reason, incident.updated_at = "notify-stopped", "resume-failed", now
            # The automatic recovery stopped; an explicit retry may still
            # restore this pane, and other panes must be able to report back.
            tx.closed_at = None
        elif tx.retry_requested and self._restarts_settled(tx):
            # Only a user-requested replacement of a failed pane reopens
            # recovery. Successful spawn/resume is not yet quota evidence.
            tx.state, tx.reason, tx.retry_requested = "committed", None, False
            tx.proof_after_at, tx.proof_after_monotonic = self._now(), time.monotonic()
            incident.state, incident.reason, incident.closed_at = "settling", None, None
            incident.updated_at = now
            self._arm_timer(f"settle:{tx.id}", SETTLE_TIMEOUT_S)
        elif tx.follows is not None and self._restarts_settled(tx):
            # The held pane is back on its conversation under the pool's
            # account: the follow-up is over (the run's own evidence settled
            # the account itself).
            tx.closed_at = now
        elif tx.closed_at is None and incident.state == "settling":
            # The window restarts its panes one after another, and a closed
            # switch refuses the ones still to come: each that is back gives
            # the rest, and then the evidence, the full wait again.
            self._arm_timer(f"settle:{tx.id}", SETTLE_TIMEOUT_S)
        try:
            self.store.record(tx, now=now)
        except Exception:  # noqa: BLE001
            log.exception("quota_failover: audit write failed for %s", tx.id)
        await self._broadcast_changed()
        return tx

    def _run_settled(self, incident: Incident, tx: Transaction) -> bool:
        """Besides ``tx``'s own restarts: no follow-up of a held pane is still
        restarting, and when ``tx`` is such a follow-up, the switch it follows
        has settled its own. A follow-up cannot close the run under panes still
        coming back, nor the run close under a follow-up's restart; one that
        failed waits for its retry without holding the run. Without held panes
        this is always true."""
        for tid in incident.transaction_ids:
            t = self.transactions.get(tid)
            if t is None or t is tx or not t.swapped or t.closed_at is not None:
                continue
            if t.follows is not None and not all(p.get("settle") for p in t.panes.values()):
                return False
            if tx.follows == t.id and not self._restarts_settled(t):
                return False
        return True

    @staticmethod
    def _restarts_settled(tx: Transaction) -> bool:
        """For a restart transaction, every listed pane has reported a
        successful resume; a quota reading cannot paper over a pane that
        failed to come back or has not reported yet."""
        if tx.switch_mode == "hot":
            return True
        return all(p.get("settle") == "resumed" for p in tx.panes.values())

    def _turn_completed_after_commit(
        self, tx: Transaction, pane: dict[str, Any], payload: dict[str, Any], *, owner: Any = None
    ) -> bool:
        """Is this pane's turn evidence of the *new* account working?

        Restart vendors: the pane must have reported its resume, and the turn
        must come from the PTY started after the commit (its
        ``started_monotonic`` is later than the commit). Hot vendors keep
        their PTY, so the turn's own start — ``turn_started_monotonic`` in
        the backend's activity store, never a renderer-supplied stamp — must
        be later than the commit. In both cases the last recorded activity
        must be a turn_complete newer than the commit whose detail is not
        itself an exhaustion; a turn that began before the swap and finished
        after it is the old account's work."""
        from . import app

        if (tx.committed_monotonic is None or tx.committed_at is None
                or tx.epoch_after != self.epoch(tx.agent_key)
                or self._current_slot(tx.agent_key) != tx.to_slot_id):
            return False
        proof_after = tx.proof_after_monotonic or tx.committed_monotonic
        activity_pane = pane["paneId"]
        if tx.switch_mode == "restart":
            if pane.get("settle") != "resumed":
                return False
            try:
                activity_pane, _term_id, _session_id = self._restart_proof(tx, pane, payload, owner)
            except FailoverRefused:
                return False
        activity = app.pane_activity(activity_pane)
        if (
            activity is None or activity.get("event_type") != "turn_complete"
            or float(activity.get("ts_monotonic") or 0) <= proof_after
        ):
            return False
        detail = str(activity.get("detail") or "")
        if detail and any(p.search(detail) for p in quota_text_patterns(tx.agent_key)):
            # The turn ended because the account ran out — not a working one.
            return False
        if tx.switch_mode == "hot":
            # Backend-owned pairing: the activity store keeps when the turn
            # began (its first agent_active). A turn that began before the swap
            # and ended after it is the old account's work, whatever the
            # renderer says about it.
            started = activity.get("turn_started_monotonic")
            return started is not None and float(started) > proof_after
        if pane.get("settle") != "resumed":
            return False
        new_term_id = str(payload.get("term_id") or pane.get("newTermId") or "")
        owner = self._owner_of(new_term_id) if new_term_id else None
        term = owner.terminals.get(new_term_id) if owner is not None else None
        return (
            term is not None
            and float(getattr(term, "started_monotonic", 0.0) or 0.0) > tx.committed_monotonic
        )

    def observe_usage(self, agent_key: str, slot_id: str, snapshot: dict[str, Any]) -> None:
        """Called by the usage poller for every reading it *kept* (a reading
        whose account switched mid-read is dropped before this). Only a
        reading of the target slot taken after the commit settles an
        incident; a fresh headroom reading of the outgoing slot closes a
        notify-only incident as recovered, and calls off an automatic switch
        still waiting for its panes once the window that ran out is back. A
        failed read is an answer too for a run that asked for it."""
        fetched = _parse_iso(snapshot.get("fetchedAt"))
        for incident in list(self.incidents.values()):
            asked = incident.rereading.get(slot_id) if incident.agent_key == agent_key else None
            if asked is None or (fetched is not None and fetched < asked):
                continue
            del incident.rereading[slot_id]
            # A failed read frees nothing: the others may still answer.
            if not incident.rereading or (
                snapshot.get("status") == "ok" and not self._spent_since(agent_key, slot_id)
                and classify_candidate(snapshot, now=self._now())[0] == "fresh-headroom"
            ):
                asyncio.get_running_loop().create_task(
                    self._reread_done(incident)).add_done_callback(_rearm_done)
        self._start_ranking = None
        if snapshot.get("status") != "ok":
            return
        if fetched is None:
            return
        now = self._now()
        changed = False
        # Only a positive reading counts: every binding window present, finite
        # and below 100 %, stamped fresh. Empty windows, an expired reading
        # still at 100 %, or a missing weekly window prove nothing — the
        # incident stays unverified until the settle timeout says so.
        tier, _headroom, _at = classify_candidate(snapshot, now=now)
        confirmed = tier == "fresh-headroom"
        if confirmed and slot_id == self._current_slot(agent_key):
            self.store.set_key_takeover(agent_key, None, now=now)
            if not self.surely_ran_out(agent_key, slot_id):
                self._drop_takeover_default(agent_key)
        exhausted = snapshot_exhausted(snapshot, now)
        told = self._spent_told.get((agent_key, slot_id))
        if confirmed and told is not None and fetched > told["at"]:
            del self._spent_told[(agent_key, slot_id)]
        for incident in list(self.incidents.values()):
            if not incident.open or incident.agent_key != agent_key:
                continue
            if exhausted and slot_id == incident.outgoing_slot_id:
                incident.early = False  # from here on a run like the one this reading opens
            if incident.state == "settling":
                tx = next(
                    (self.transactions[t] for t in reversed(incident.transaction_ids)
                     if t in self.transactions and self.transactions[t].swapped
                     and self.transactions[t].follows is None),
                    None,
                )
                if tx is None or slot_id != tx.to_slot_id or tx.committed_at is None:
                    continue
                if (fetched <= (tx.proof_after_at or tx.committed_at)
                        or tx.epoch_after != self.epoch(agent_key)
                        or self._current_slot(agent_key) != tx.to_slot_id):
                    continue
                if exhausted:
                    self._close_incident(incident, "notify-stopped", "target-exhausted", now)
                elif (
                    confirmed and tx.state == "committed" and self._restarts_settled(tx)
                    and self._run_settled(incident, tx) and capability(agent_key).get("hasIdentity", True)
                ):
                    # A vendor whose credential names no account cannot prove
                    # the reading is the target's; it stays unconfirmed until
                    # the settle timeout says so.
                    self._close_incident(incident, "ready", "quota-confirmed", now)
                else:
                    continue
                self._disarm_timer(f"settle:{tx.id}")
                changed = True
            elif slot_id == incident.outgoing_slot_id and fetched > incident.detected_at:
                used = _used_by_window(snapshot, now)
                incident.note_usage(used)
                if confirmed and not incident.early and (
                    incident.state in ("detected", "notify-stopped")
                    or self._waiting_automatically(incident) and incident.spent_window_back(used)
                ) and not any(
                    self.transactions[t].swapped for t in incident.transaction_ids
                    if t in self.transactions
                ):
                    self._close_incident(incident, "ready", "outgoing-recovered", now)
                    changed = True
        if confirmed and self._rearm_recovered(agent_key, slot_id, fetched):
            changed = True
        if changed:
            self._schedule_broadcast()
        if exhausted:
            self._open_from_reading(agent_key, slot_id, snapshot, fetched, now)

    def _waiting_automatically(self, incident: Incident) -> bool:
        """Not once the commit has begun ("switching"), nor a switch the user asked for."""
        waiting = [t for i in incident.transaction_ids if (t := self.transactions.get(i)) is not None and t.open]
        return (incident.state == "waiting-safe" and bool(waiting) and all(t.automatic for t in waiting)
                and incident.outgoing_slot_id == self._current_slot(incident.agent_key))

    def _rearm_recovered(self, agent_key: str, slot_id: str, fetched: float) -> bool:
        """``slot_id`` — not the active account — read fresh headroom after a
        run stopped because no account had any (or the one it switched onto
        ran out too): the run takes it up again with that account eligible,
        instead of leaving the panes on a spent account until someone acts.
        Once per account per run; the automatic budget still spaces swaps."""
        if self.policy_mode() != "auto":
            return False
        current = self._current_slot(agent_key)
        if slot_id == current:
            return False
        rearmed = False
        for incident in list(self.incidents.values()):
            if (incident.agent_key == agent_key and fetched > incident.detected_at
                    and self._rearm(incident, slot_id)):
                rearmed = True
        return rearmed

    def _rearm(self, incident: Incident, slot_id: str) -> bool:
        """Take a run that stopped for want of quota up again, ``slot_id``
        eligible once more. Once per account per run."""
        agent_key = incident.agent_key
        if self.policy_mode() != "auto" or slot_id == self._current_slot(agent_key):
            return False
        from . import api_key_accounts

        # Panes left behind when the user made a key active wait on their own account.
        left_behind = agent_key == "claude" and api_key_accounts.is_active_claude_key(self)
        if (not incident.open or not incident.trusted
                or incident.state != "notify-stopped" or incident.reason not in REARM_REASONS
                or (incident.outgoing_slot_id != self._current_slot(agent_key) and not left_behind)
                or incident.epoch != self.epoch(agent_key) or slot_id in incident.rearmed):
            return False
        if any(self.transactions[t].open for t in incident.transaction_ids if t in self.transactions):
            return False
        log.info("quota_failover: incident %s re-armed: %s recovered", incident.id, slot_id)
        incident.rearmed.add(slot_id)
        incident.tried.discard(slot_id)
        incident.auto_allowed = True
        incident.state = "detected"
        incident.reason = None
        incident.updated_at = self._now()
        self._given_up[incident.id] = ""
        try:
            task = asyncio.get_running_loop().create_task(self._retry_automatic(incident))
        except RuntimeError:
            return False
        task.add_done_callback(_rearm_done)
        return True

    async def _spacing_over(self, incident: Incident) -> None:
        """The spacing a run stopped for has passed: it tries again, unless
        the user or another switch has moved the pool meanwhile."""
        if (self.policy_mode() != "auto" or not incident.open or incident.state != "notify-stopped"
                or incident.reason != "auto_budget_exhausted" or incident.epoch != self.epoch(incident.agent_key)):
            return
        incident.auto_allowed, incident.state, incident.reason = True, "detected", None
        incident.updated_at = self._now()
        self._key_stops_here(incident)
        await self._retry_automatic(incident)

    async def _retry_automatic(self, incident: Incident) -> None:
        await self._try_automatic(incident)
        await self._broadcast_changed()

    def _open_from_reading(
        self, agent_key: str, slot_id: str, snapshot: dict[str, Any], fetched: float, now: float,
    ) -> None:
        """The usage poll read the ACTIVE account at 100 %: that is an
        exhaustion signal of its own, not only a pane's sentence. Without it a
        run depends on some pane reporting, and on that report being filed
        under the right account. Bounded three ways: once per exhausted window
        (its kind and reset), never from a reading taken before the account
        last changed (a switch waits for the new account's own reading), and
        never while an incident for the pool is open — unless that one stopped
        before it proposed any switch and names another account, which the
        report supersedes as it does a pane's. The budget still decides whether
        a switch may follow. Under the "notify" policy this only opens the
        incident and announces it: nothing switches until the user confirms
        (only "auto" switches on its own)."""
        from .profiles_store import SUPPORTED_AGENT_KEYS

        if agent_key not in SUPPORTED_AGENT_KEYS or self.policy_mode() == "off":
            return
        if fetched <= self._last_switch_at.get(agent_key, 0.0):
            return
        if slot_id != self._current_slot(agent_key):
            return
        spent = [w for w in _binding_windows(snapshot) if _window_exhausted(w, now)]
        if not spent:
            return
        keys = {(agent_key, slot_id, str(w.get("kind") or ""), str(w.get("resetsAt") or "")) for w in spent}
        if keys <= self._poll_opened:
            return
        auth_scope = auth_scope_for(agent_key, self._profile(agent_key, slot_id))
        prior = self._open_incident_for_scope(agent_key, auth_scope)
        if prior is not None and not self._supersedable(prior, slot_id):
            return
        self._poll_opened |= keys
        window = spent[0]
        payload = {
            "agent_key": agent_key, "pane_id": "", "workspace_path": "",
            "at": _now_iso(fetched), "resets_at": window.get("resetsAt"),
            "window_kind": window.get("kind"), "signal": TRUSTED_SIGNAL,
            # The reading's own reset time, not one parsed from text.
            "reset_precision": "exact",
            "source": "usage-window",
            "idempotency_key": f"poll:{agent_key}:{slot_id}:{window.get('kind')}:{window.get('resetsAt')}",
        }
        try:
            task = asyncio.get_running_loop().create_task(self.report(payload, _slot_id=slot_id))
        except RuntimeError:  # no loop (a synchronous caller): nothing to schedule on
            self._poll_opened -= keys
            return
        task.add_done_callback(_poll_report_done)

    # ── manual route hook ─────────────────────────────────────────────────

    def _leave_key(self, agent_key: str, now: float) -> None:
        """The user switched accounts after a takeover, on whichever screen or
        through an agent. The key it chose for new panes goes too; a key the
        user chose for them stays."""
        from . import app

        if self.store.key_takeover(agent_key) is None:
            return
        self.store.set_key_takeover(agent_key, "", now=now)
        if app.cli_profiles_store.pane_default_is_automatic(agent_key):
            app.cli_profiles_store.set_pane_default(agent_key, None)

    def _drop_takeover_default(self, agent_key: str) -> None:
        """The active account has quota again: new panes start on it, not on
        what a takeover chose for them. Panes already there stay."""
        from . import api_key_accounts, app
        from .ws_handlers import _broadcast_profiles_changed

        dropped = app.cli_profiles_store.drop_automatic_pane_default(agent_key)
        if dropped:
            log.info("quota_failover: %s has quota again: new panes start on it", agent_key)
            # "quota-back" has the windows say that panes are still on the key.
            paid = api_key_accounts.is_api_key(app.cli_profiles_store.get(dropped))
            asyncio.get_running_loop().create_task(_broadcast_profiles_changed(
                "quota-back" if paid else "pane-default")).add_done_callback(_accounts_told_done)

    async def on_manual_switch(self, agent_key: str, to_slot_id: str | None) -> None:
        """``cli_profiles.set_default`` succeeded outside this module: the
        user took over. Pending automatic proposals for the agent are
        withdrawn and the epoch moves, so a stale proposal cannot commit
        later against the account the user chose."""
        now = self._now()
        target = to_slot_id or DEFAULT_SLOT_ID
        self._leave_key(agent_key, now)
        self._bump_epoch(agent_key)
        for tx in list(self.transactions.values()):
            if tx.agent_key == agent_key and tx.open:
                self._withdraw(tx, "manual-switch", now)
        self._retire_failed_resumes(agent_key, now)
        for incident in self.incidents.values():
            if not incident.open or incident.agent_key != agent_key:
                continue
            if incident.outgoing_slot_id != target:
                # The user moved off the exhausted account: nothing is left
                # for the incident to do, and left open it would keep
                # reminding about an account nobody is on (12-12).
                self._close_incident(incident, "notify-stopped", "manual-switch", now)
            elif incident.state in ("waiting-safe", "switching", "detected"):
                incident.state = "notify-stopped"
                incident.reason = "manual-switch"
                incident.updated_at = now
        await self._broadcast_changed()

    def _retire_failed_resumes(self, agent_key: str, now: float, *, keep: Transaction | None = None) -> None:
        """The pool moved again: a switch left open for the retry of a pane it
        could not bring back is over. Its restart belongs to an earlier account
        (``_restart_context`` refuses it), and its panes follow the newer move."""
        for tx in self.transactions.values():
            if (tx is not keep and tx.agent_key == agent_key and tx.state == "partial"
                    and tx.reason == "resume-failed" and tx.closed_at is None and not tx.retry_requested
                    and not getattr(self.incidents.get(tx.incident_id), "open", False)):
                tx.closed_at = now

    # ── stopped incidents: reminder and expiry ─────────────────────────────

    def _spent_only(self, incident: Incident) -> bool:
        """The "notify" policy and nobody has tried a switch: all there is to
        say is that the account ran out."""
        return (incident.open and incident.trusted and not incident.transaction_ids
                and incident.state in ("detected", "notify-stopped") and self.policy_mode() == "notify")

    def _panes_by_account(self, agent_key: str) -> dict[str, list[str]]:
        try:
            from . import app
            from .mcp_server.pane_accounts import pane_rows

            found: dict[str, list[str]] = {}
            for row in pane_rows(app.cli_profiles_store.list(), agent_key):
                found.setdefault(row["profileId"], []).append(row["paneId"])
            return found
        except Exception:  # noqa: BLE001 — a notice must never reach the authority
            log.exception("quota_failover: the panes of an account could not be read")
            return {}

    def _spent_accounts(self, incident: Incident, now: float) -> list[dict[str, Any]]:
        """The accounts a notice about ``incident`` may name, the first told
        first: those told and not back yet, and those read as spent that panes
        run on. ``told`` says which of the two."""
        from .usage_service import service

        agent_key, own = incident.agent_key, incident.outgoing_slot_id
        by_account = self._panes_by_account(agent_key)
        placed = {pane for panes in by_account.values() for pane in panes}
        snapshots = service.account_snapshots.get(agent_key, {})
        told = {slot: entry for (key, slot), entry in self._spent_told.items()
                if key == agent_key and entry["trusted"] and (now < entry["until"] or slot == own)}
        read = {slot for slot in by_account if snapshot_exhausted(snapshots.get(slot), now)}
        found = []
        for slot in sorted(read | set(told), key=lambda s: (told[s]["at"] if s in told else now, s)):
            resets_at = told[slot]["resetsAt"] if slot in told else next(
                (_parse_iso(w.get("resetsAt")) for w in _binding_windows(snapshots[slot])
                 if _window_exhausted(w, now)), None)
            panes = by_account.get(slot, [])
            if slot == own:
                panes = [*panes, *(pane for pane in incident.panes if pane not in placed)]
            found.append({"slotId": slot, "resetsAt": _now_iso(resets_at) if resets_at is not None else None,
                          "paneIds": sorted(panes), "told": slot in told})
        return found

    def _watch_stuck(self) -> None:
        """Arm a reminder for every open incident that has stopped, so one
        that nobody acts on is neither silent nor permanent. Under the
        "notify" policy a spent account is told at once and reminded of on
        the same clock; its incident stays open when the reminders end."""
        for incident in list(self.incidents.values()):
            key = f"stuck:{incident.id}"
            spent = self._spent_only(incident)
            if incident.spent_clock and not spent:
                # It stopped, or switches on its own now: a clock of its own.
                incident.stopped_at = incident.reminded_at = None
                incident.reminders = 0
                incident.spent_clock = False
                self._disarm_timer(key)
            if not incident.open:
                self._given_up.pop(incident.id, None)
            if not incident.open or (incident.state != "notify-stopped" and not spent):
                trying = incident.again and incident.state in ("detected", "waiting-safe")
                if incident.stopped_at is not None and incident.open and not trying:
                    # Back in a live state (a manual switch picked it up).
                    incident.stopped_at = incident.reminded_at = None
                    incident.reminders = 0
                self._disarm_timer(key)
                continue
            tx_id = self._given_up.pop(incident.id, None)
            if not incident.early and (tx_id or (tx_id == "" and incident.reason != "no-candidate")):
                self._tell_given_up(incident, self.transactions.get(tx_id or ""), self._now())
            if incident.stopped_at is None:
                incident.stopped_at = incident.updated_at
                if spent or incident.reason == "chained-exhaustion":
                    self._tell_spent(incident)
            incident.spent_clock = spent
            due = self._stuck_next_due(incident)
            if key not in self._timers and due != math.inf:
                self._arm_timer(key, max(0.0, due - self._now()))

    def _heard(self, incident: Incident, now: float) -> bool:
        """The chats were told that the account of ``incident`` ran out."""
        told = self._spent_told.get((incident.agent_key, incident.outgoing_slot_id))
        return (told is not None and now < told["until"]
                and not (told["named"] and told["epoch"] != self.epoch(incident.agent_key)))

    def _note_told(self, incident: Incident, now: float) -> bool:
        """Note that the account of ``incident`` ran out. True when no incident
        of its own told of this running out."""
        key, epoch = (incident.agent_key, incident.outgoing_slot_id), self.epoch(incident.agent_key)
        told, resets_at = self._spent_told.get(key), incident.resets_at
        news = told is None or now >= told["until"] or told["named"]
        if told is None or not self._heard(incident, now):
            told = self._spent_told[key] = {
                "at": now, "resetsAt": resets_at, "trusted": incident.trusted,
                "until": resets_at if resets_at is not None and resets_at > now else now + SPENT_TOLD_FOR_S,
            }
        told["named"], told["trusted"] = False, told["trusted"] or incident.trusted
        if resets_at is not None and told["resetsAt"] is None:
            told["resetsAt"] = resets_at
        if told.get("epoch") != epoch:
            told.update(epoch=epoch, since=now, remindedAt=None, reminders=0)
        return news

    def _tell_spent(self, incident: Incident) -> None:
        """Say that the account ran out, unless this running out was told under
        an earlier incident. Its reminders go on the clock of the account."""
        now = self._now()
        about = [] if self._heard(incident, now) else [incident.outgoing_slot_id]
        if self._note_told(incident, now):
            incident.stopped_at = now
            self._notify_stuck(incident, incident.reason, now, final=False, about=about)
        if self._spent_only(incident):
            told = self._spent_told[(incident.agent_key, incident.outgoing_slot_id)]
            incident.stopped_at = told["since"]
            incident.reminded_at, incident.reminders = told["remindedAt"], told["reminders"]

    def _tell_given_up(self, incident: Incident, tx: Transaction | None, now: float) -> None:
        """Nothing was switched, and not because the user said so: say it now, not
        at the first reminder, naming who the run waited for in vain. The account
        starts over with it: the next reminder is due as after the first one."""
        if incident.reason in USER_STOP_REASONS or (tx is not None and tx.reason in USER_STOP_REASONS):
            return
        incident.busy_panes = [
            {"paneId": p["paneId"], "workspacePath": str(p.get("workspacePath") or "")}
            for p in tx.panes.values() if p["ack"] == "busy" and p["paneId"]
        ] if tx is not None and tx.reason == "wait-timeout" else []
        incident.stopped_at, incident.spent_clock = now, False
        incident.reminded_at, incident.reminders = now, 0
        self._note_told(incident, now)
        self._spent_told[(incident.agent_key, incident.outgoing_slot_id)].update(
            since=now, remindedAt=now, reminders=0)
        self._notify_stuck(incident, incident.reason, now, final=False, about=[incident.outgoing_slot_id],
                           given_up=True)

    def _reminders_due(self, agent_key: str, now: float) -> dict[str, float]:
        """When each account the user was told of is due for a reminder. Under
        the "notify" policy there are SPENT_REMINDERS_MAX of them; a run that
        stopped is reminded of for as long as it stands still."""
        capped, epoch = self.policy_mode() == "notify", self.epoch(agent_key)
        return {
            slot: told["since"] + STUCK_REMIND_S if told["remindedAt"] is None
            else told["remindedAt"] + STUCK_REMIND_EVERY_S
            for (key, slot), told in self._spent_told.items()
            if key == agent_key and told["epoch"] == epoch and now < told["until"]
            and not (capped and told["reminders"] >= SPENT_REMINDERS_MAX)
        }

    def _stuck_next_due(self, incident: Incident) -> float:
        assert incident.stopped_at is not None
        expires = incident.stuck_expires_at() or incident.stopped_at + STUCK_EXPIRE_S
        if incident.reason in USER_STOP_REASONS:
            return expires
        # Panes on several spent accounts replace the incident again and again:
        # a clock of its own would never come round.
        due = self._reminders_due(incident.agent_key, self._now())
        if incident.spent_clock:
            return min(due.values(), default=math.inf)
        if (incident.agent_key, incident.outgoing_slot_id) not in self._spent_told:
            due[""] = (incident.stopped_at + STUCK_REMIND_S if incident.reminded_at is None
                       else incident.reminded_at + STUCK_REMIND_EVERY_S)
        return min([*due.values(), expires])

    async def _stuck_due(self, incident_id: str, now: float) -> None:
        incident = self.incidents.get(incident_id)
        if (incident is None or not incident.open or incident.stopped_at is None
                or (incident.state != "notify-stopped" and not self._spent_only(incident))):
            return
        expires = incident.stuck_expires_at() or incident.stopped_at + STUCK_EXPIRE_S
        if now >= expires and not incident.spent_clock:
            reason = incident.reason
            self._close_incident(incident, "notify-stopped", "stuck-expired", now)
            if incident.resets_at is None or now < incident.resets_at:
                # With the quota back, the panes carry on by themselves.
                self._notify_stuck(incident, reason, now, final=True)
            if self.policy_mode() == "auto":
                # The fresh run below is told as one.
                self._spent_told.pop((incident.agent_key, incident.outgoing_slot_id), None)
            if incident.outgoing_slot_id == self._current_slot(incident.agent_key):
                # The pool is still on the spent account: let the next usage
                # reading of the same window open a fresh run, instead of
                # waiting for some pane to print its limit again.
                self._poll_opened = {
                    k for k in self._poll_opened
                    if (k[0], k[1]) != (incident.agent_key, incident.outgoing_slot_id)
                }
        elif now >= self._stuck_next_due(incident):
            incident.reminded_at = now
            incident.reminders += 1
            self._note_told(incident, now)
            # One notice for all of them, and one of the few for each.
            due = self._reminders_due(incident.agent_key, now)
            for slot in due:
                told = self._spent_told[(incident.agent_key, slot)]
                told["reminders"] += 1
                told["remindedAt"] = now
            self._notify_stuck(incident, incident.reason, now, final=False, about=list(due))
        await self._broadcast_changed()

    def _tell_stopped(self, incident: Incident, now: float) -> None:
        """An automatic run stopped and nothing follows: said now, not at the
        first reminder, and once: as a switch given up on when one was."""
        if incident.early:
            return  # over, and the account's own reading decides what follows
        tx_id = self._given_up.pop(incident.id, None)
        if tx_id:
            self._tell_given_up(incident, self.transactions.get(tx_id), now)
            return
        incident.stopped_at = now
        self._notify_stuck(incident, incident.reason, now, final=False)

    def _key_held_by(self, incident: Incident) -> tuple[str, list[str]]:
        """The accounts because of which no API key is used, and why: they are
        being signed in to right now, they are signed out, quota reading is
        switched off, or ("") their quota could not be read. Not one that was removed."""
        from . import api_key_accounts, app, usage_service

        agent_key, doc = incident.agent_key, app.cli_profiles_store.list()
        slots = [DEFAULT_SLOT_ID, *(str(p["id"]) for p in doc["profiles"] if p.get("agentKey") == agent_key)]
        signing_in = [s for s in slots if self.signing_in(agent_key, s)]
        if signing_in and api_key_accounts.key_open_to_auto(doc, agent_key):
            return "signing-in", signing_in
        held = [s for s in incident.key_held if s in slots]
        # With reading off nobody can tell whether the built-in account was ever signed in to.
        signed_out = [s for s in held if s in self._signed_out.get(agent_key, ())
                      and (s != DEFAULT_SLOT_ID or usage_service.service.enabled)]
        if signed_out:
            return "signed-out", signed_out
        held = [s for s in held if self._slot_tier(agent_key, s) != "fresh-headroom"]
        return "" if usage_service.service.enabled or not held else "reads-off", held

    def _notify_stuck(self, incident: Incident, reason: str | None, now: float, *, final: bool,
                      pane: dict[str, Any] | None = None, about: list[str] | None = None,
                      given_up: bool = False) -> None:
        """``pane``: a pane the switch left behind on a prompt (12-20
        five-hour stall; design B decided by the CEO (Navide指揮) under the
        user's authority (12-20 12:24)) whose wait
        ran out, told about on its own clock and named, instead of the
        incident's stop. ``about``: the accounts whose chats are to hear it; by
        default the incident's own, when this is new to them. ``given_up``: a
        switch was, just now."""
        if reason in USER_STOP_REASONS or incident.told_left:
            return
        from . import app
        incident.told_left = None if incident.told_left is None else True
        stopped_at = float(pane["deferredAt"]) if pane is not None else incident.stopped_at
        last = self.transactions.get(incident.transaction_ids[-1]) if incident.transaction_ids else None
        all_spent = (pane is None and reason == "no-candidate" and incident.all_spent
                     and (incident.back_at is None or incident.back_at > now))
        held_why, held = self._key_held_by(incident) if pane is None and reason == "no-candidate" and not final \
            else ("", [])
        spent = pane is None and not final and self._spent_only(incident)
        news = pane is not None or final or not self._heard(incident, now)
        if pane is None and not final:
            # So is another cause: what there is to do about it changed.
            told = self._spent_told.get((incident.agent_key, incident.outgoing_slot_id), {})
            cause = (reason, all_spent, held_why, held)
            news = news or told.get("cause", cause) != cause
            self._note_told(incident, now)
            self._spent_told[(incident.agent_key, incident.outgoing_slot_id)]["cause"] = cause
        blocked = pane is None and incident.blocked_pane and reason == f"pane-{incident.blocked_pane['reason']}"
        if about is None:
            about = [incident.outgoing_slot_id] if news or blocked else []
        accounts = self._spent_accounts(incident, now) if pane is None else []
        if about and pane is None and not final and incident.trusted:
            # Named in this one: not told again when their own incident opens.
            for account in accounts:
                if not account["told"]:
                    account["told"] = True
                    about = [*about, account["slotId"]]
                    resets_at = _parse_iso(account["resetsAt"])
                    self._spent_told[(incident.agent_key, account["slotId"])] = {
                        "at": now, "resetsAt": resets_at, "trusted": True, "named": True,
                        "until": resets_at if resets_at is not None else now + SPENT_TOLD_FOR_S,
                        "epoch": self.epoch(incident.agent_key), "since": now, "remindedAt": None, "reminders": 0,
                    }
        event = {
            "incidentId": incident.id,
            "agentKey": incident.agent_key,
            "authScope": incident.auth_scope,
            "outgoingSlotId": incident.outgoing_slot_id,
            "reason": reason,
            # The accounts its sentence names: the one last tried, and the one in use.
            "targetSlotId": last.to_slot_id if last is not None else incident.outgoing_slot_id,
            "currentSlotId": self._current_slot(incident.agent_key),
            "allSpent": all_spent,
            "heldSlotIds": held,
            "heldWhy": held_why,
            "backAt": _now_iso(incident.back_at) if all_spent and incident.back_at is not None else None,
            "stoppedAt": _now_iso(stopped_at) if stopped_at is not None else None,
            "expiresAt": _now_iso(self._deferred_expires(incident, pane) if pane is not None
                                  else incident.stuck_expires_at() or now),
            "stoppedForSec": round(now - (stopped_at or now)),
            "reminders": int(pane.get("reminders") or 0) if pane is not None else incident.reminders,
            "final": final,
            "paneIds": sorted(set(incident.panes) | {pane["paneId"]} if pane is not None
                              else incident.panes or self._panes_by_account(incident.agent_key).get(
                                  incident.outgoing_slot_id, [])),
            # Say only that the account ran out: no switch was tried.
            "spent": spent,
            "about": about,
            "accounts": [{**a, "round": self._round(incident.agent_key, a["slotId"])} for a in accounts],
            # What a chat's notices are counted by, and whether there is an end to them:
            # not while the run goes on by itself, nor for the last word on it.
            "round": self._round(incident.agent_key, incident.outgoing_slot_id),
            "capped": self.policy_mode() == "notify" and not final,
            "at": now,
            "resetsAt": _now_iso(incident.resets_at) if spent and incident.resets_at is not None else None,
            "reportedPaneIds": sorted(incident.panes),
            "firstPaneId": next(iter(incident.panes), None),
            # The last word on a held pane that did not follow: which pane, and
            # how it ended, so the notice can say it in the user's words.
            "heldPane": (
                {"paneId": pane["paneId"], "workspacePath": str(pane.get("workspacePath") or ""),
                 "end": _held_end(reason)}
                if pane is not None and final else None),
            # Who the run waited for in vain.
            "busyPanes": ([dict(p) for p in incident.busy_panes]
                          if pane is None and not final and reason == "wait-timeout" else []),
            "givenUpAt": now if given_up else None,
            # Only while that pane's answer is still why the run stands still.
            "blockedPane": (
                {"paneId": pane["paneId"], "workspacePath": str(pane.get("workspacePath") or ""),
                 "reason": DEFERRED_REASON}
                if pane is not None and reason == f"pane-{DEFERRED_REASON}" else
                dict(incident.blocked_pane) if blocked and incident.blocked_pane else None),
        }
        try:
            from .ipc import make_event

            asyncio.ensure_future(app.broadcast(make_event("quota_failover.stuck", dict(event))))
        except Exception:  # noqa: BLE001 — a notice must never reach the authority
            log.exception("quota_failover: stuck broadcast failed")
        self._tell_chats(incident, event)

    def _round(self, agent_key: str, slot_id: str) -> str:
        """Names one running out of an account; a switch given up on starts another."""
        told = self._spent_told.get((agent_key, slot_id))
        return f"{slot_id}:{told['since']}" if told is not None else ""

    def _tell_chats(self, incident: Incident, event: dict[str, Any]) -> None:
        said = {"incident": incident, "event": event, "epoch": self.epoch(incident.agent_key),
                "policy": self.policy_mode()}
        first = None
        if not event["final"] and event["givenUpAt"] is None:
            # The chats that still have to hear of a switch given up on hear that
            # now, with this in it.
            first = self._still_held(incident.agent_key, event["at"], given_up=True)
        if first is not None:
            first["event"]["force"] = event["joined"] = True
        self._say(*([first] if first is not None else []), said)

    def _say(self, *notices: dict[str, Any]) -> None:
        """One after the other. A listener answers with the seconds until the
        chats it could not tell yet may hear it."""
        async def say(listener: Any) -> None:
            for said in notices:
                try:
                    wait = await listener(dict(said["event"]))
                except Exception:  # noqa: BLE001 — the notice is lost, the run goes on
                    log.exception("quota_failover: a stuck listener failed")
                    continue
                if isinstance(wait, float):
                    self._hold_notice(said, wait)

        for listener in list(_stuck_listeners):
            asyncio.ensure_future(say(listener))

    def _hold_notice(self, said: dict[str, Any], wait: float) -> None:
        incident, event = said["incident"], said["event"]
        held = self._held_notices.setdefault(incident.agent_key, {})
        for slot in event["about"] or [incident.outgoing_slot_id]:
            # A switch given up on is not replaced by "still stopped", only by the last word on it.
            if (event["givenUpAt"] is not None or event["final"]
                    or not (slot in held and held[slot]["event"]["givenUpAt"] is not None)):
                held.pop(slot, None)
                held[slot] = said
        self._held_until[incident.agent_key] = self._now() + wait
        self._arm_timer(f"held:{incident.agent_key}", max(0.0, wait))

    def _still_so(self, said: dict[str, Any], slot_id: str, now: float) -> bool:
        """Whether a notice that waited may still be told."""
        incident, event = said["incident"], said["event"]
        agent_key = incident.agent_key
        if said["epoch"] != self.epoch(agent_key) or said["policy"] != self.policy_mode():
            return False
        if event["final"]:
            return True

        def stands(i: Incident) -> bool:  # and no switch is under way: nobody would have to do anything
            return (i.open and i.agent_key == agent_key and i.reason not in USER_STOP_REASONS
                    and (scope_matches(i.auth_scope, incident.auth_scope)
                         or scope_matches(incident.auth_scope, i.auth_scope))
                    and (i.state == "notify-stopped" or self._spent_only(i)))

        pane_id = (event["blockedPane"] or {}).get("paneId")
        if event["givenUpAt"] is None and any(
                tx.swapped and tx.incident_id == incident.id and pane_id in tx.deferred_panes
                and not tx.deferred_panes[pane_id].get("follow")
                and self._term_open(tx.deferred_panes[pane_id]["termId"])
                for tx in self.transactions.values()):
            return True  # the switch went through without it, and it still waits for its answer
        # Another account that ran out can have replaced the run a switch was given up on in.
        replaced = incident.reason in ("superseded", "chained-exhaustion")
        if event["givenUpAt"] is not None and not replaced:
            return stands(incident)
        return (now < self._spent_told.get((agent_key, slot_id), {}).get("until", 0.0)
                and any(map(stands, self.incidents.values())))

    def _still_held(self, agent_key: str, now: float, *, given_up: bool = False) -> dict[str, Any] | None:
        """One notice of what waited and is still so; it waits no more.
        ``given_up``: only when a switch given up on is in it."""
        waiting = self._held_notices.get(agent_key, {})
        held = {slot: said for slot, said in waiting.items() if self._still_so(said, slot, now)}
        said = next((s for s in held.values() if s["event"]["givenUpAt"] is not None), None)
        if given_up and said is None:
            return None
        self._held_notices.pop(agent_key, None)
        self._disarm_timer(f"held:{agent_key}")
        if not held:
            return None
        said = said or [*held.values()][-1]
        incident, event = said["incident"], said["event"]
        return {**said, "event": {
            **event, "held": True, "force": False, "joined": False, "about": list(held), "at": now,
            "accounts": [{**a, "round": self._round(agent_key, a["slotId"])}
                         for a in self._spent_accounts(incident, now)],
            "stoppedForSec": event["stoppedForSec"] + round(now - event["at"]),
        }}

    def _tell_held(self, agent_key: str, now: float) -> None:
        # Two CLIs can wait for the same chat: a switch given up on goes first.
        first = [key for key, held in self._held_notices.items()
                 if key != agent_key and self._held_until[key] <= now + 1.0
                 and any(said["event"]["givenUpAt"] is not None for said in held.values())]
        notices = [self._still_held(key, now) for key in [*first, agent_key]]
        self._say(*(said for said in notices if said is not None))

    # ── timers ────────────────────────────────────────────────────────────

    async def _again(self, tx: Transaction | None) -> None:
        """An automatic switch nobody answered in time is tried again, unless
        something else was decided about the run meanwhile."""
        incident = self.incidents.get(tx.incident_id) if tx is not None else None
        if (tx is None or incident is None or not incident.open or incident.state != "notify-stopped"
                or incident.reason != "prepare-timeout" or self.policy_mode() != "auto"
                or tx.from_slot_id != self._current_slot(tx.agent_key) or tx.epoch_before != self.epoch(tx.agent_key)):
            return
        log.info("quota_failover: incident %s: nobody answered transaction %s in time; trying again", incident.id, tx.id)
        incident.tried.discard(tx.to_slot_id)
        self._idempotency.pop(tx.idempotency_key, None)
        incident.again, incident.state, incident.reason = True, "detected", None
        incident.updated_at = self._now()
        if incident.agent_key == "claude":
            self._key_stops_here(incident)
        await self._try_automatic(incident)
        await self._broadcast_changed()

    def _arm_timer(self, key: str, delay: float) -> None:
        self._disarm_timer(key)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._timers[key] = loop.call_later(
            delay, lambda: asyncio.ensure_future(self._on_timer(key))
        )

    def _disarm_timer(self, key: str) -> None:
        handle = self._timers.pop(key, None)
        if handle is not None:
            handle.cancel()

    async def _on_timer(self, key: str) -> None:
        self._timers.pop(key, None)
        await self.tick(key)

    def _schedule_broadcast(self) -> None:
        try:
            asyncio.get_running_loop().create_task(self._broadcast_changed())
        except RuntimeError:
            pass

    async def tick(self, key: str) -> None:
        """Deadline handling, also callable directly by tests. ``key`` is a
        transaction id (prepare / waiting-safe deadline), ``settle:<id>``, ``again:<id>``,
        ``deferred:<id>:<pane id>``, ``gap:<incident id>``, ``reread:<incident id>``, ``stuck:<incident id>``,
        ``held:<agent key>``, ``look:<incident id>``, ``reset:<incident id>:<slot id>`` or ``reset-wait:<agent key>``."""
        now = self._now()
        if key.startswith("stuck:"):
            await self._stuck_due(key[len("stuck:"):], now)
            return
        if key.startswith("gap:"):
            incident = self.incidents.get(key[len("gap:"):])
            if incident is not None:
                await self._spacing_over(incident)
            return
        if key.startswith("reread:"):
            incident = self.incidents.get(key[len("reread:"):])
            if incident is not None:
                await self._reread_done(incident)
            return
        if key == "sign-ins":
            return self.settle_sign_ins()
        if key.startswith("look:"):
            incident = self.incidents.get(key[len("look:"):])
            if incident is not None:
                await self._look_due(incident)
            return
        if key.startswith("held:"):
            self._tell_held(key[len("held:"):], now)
            return
        if key.startswith("reset:"):
            incident_id, _, slot_id = key[len("reset:"):].partition(":")
            incident = self.incidents.get(incident_id)
            if incident is not None:
                if self.store.reset_waits().get(incident.agent_key, {}).get("slotId") == slot_id:
                    self.store.set_reset_wait(incident.agent_key, None, now=now)
                self._rearm(incident, slot_id)
            return
        if key.startswith("again:"):
            await self._again(self.transactions.get(key[len("again:"):]))
            return
        if key.startswith("reset-wait:"):
            self._take_reset_wait(key[len("reset-wait:"):])
            return
        if key.startswith("deferred:"):
            tx_id, _, pane_id = key[len("deferred:"):].partition(":")
            await self._deferred_due(tx_id, pane_id, now)
            return
        if key.startswith("recommit:"):
            tx = self.transactions.get(key[len("recommit:"):])
            incident = self.incidents.get(tx.incident_id) if tx is not None else None
            if tx is not None and incident is not None and tx.open and tx.state == "waiting-safe":
                await self._recommit(tx, incident)
            return
        if key.startswith("settle:"):
            tx = self.transactions.get(key[len("settle:"):])
            if tx is None:
                return
            incident = self.incidents.get(tx.incident_id)
            if incident is not None and incident.open and incident.state == "settling":
                self._close_incident(incident, "notify-stopped", "quota-unconfirmed", now)
                await self._take_up_left_behind(incident)
                await self._broadcast_changed()
            return
        tx = self.transactions.get(key)
        if tx is None or not tx.open:
            return
        incident = self.incidents.get(tx.incident_id)
        if tx.state == "preparing" and incident is not None and self._may_defer(tx, "no-answer"):
            # A window that has not answered holds back its own panes only;
            # they follow when it does.
            for pane_id in [k for k, p in tx.panes.items() if p["ack"] is None]:
                self._hold(tx, incident, pane_id, "no-answer", now)
            await self._commit(tx, incident)
            await self._broadcast_changed()
            return
        if tx.state == "preparing":
            reason = "prepare-timeout"
        elif tx.state == "waiting-safe":
            reason = "wait-timeout"
        else:
            return
        self._close_transaction(tx, "cancelled", reason, now)
        if incident is not None and incident.open:
            incident.state = "notify-stopped"
            incident.reason = reason
            incident.updated_at = now
            self._given_up.pop(incident.id, None)
            if incident.stopped_at is None:
                # Nothing was switched: said now, not at the first reminder. Not
                # again for a later try of the same stop; the reminder counts on.
                self._tell_given_up(incident, tx, now)
            if reason == "prepare-timeout" and tx.automatic:
                times = sum(t.reason == reason for t in self.transactions.values() if t.incident_id == incident.id)
                self._arm_timer(f"again:{tx.id}", min(PREPARE_AGAIN_S * 2 ** (times - 1), PREPARE_AGAIN_MAX_S))
        await self._broadcast_changed()
