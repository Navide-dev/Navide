"""Navide's in-process scheduler: wakes a CLI pane with an instruction on time.

The scheduler only decides *when*. What happens at that moment is exactly one
existing path — the one ``cli_send(open_target=True)`` takes: resolve the pane,
open it first if it is a restore placeholder, hand the text to the owning
window and wait a bounded time for that window's delivery verdict. Nothing here
writes to a PTY, so the idle gate, echo verification, typing hold and per-pair
rate limit all apply to a scheduled message just as they do to an agent's.

Every job has an ``owner``. A change made in a Navide window acts as the user,
who may change any job; an agent (an MCP caller) may change only the jobs it
created. A job whose creating pane is gone belongs to nobody an agent can act
as, so only the user can change it — see :func:`may_change`.

A job may also be owned by Navide itself (``{kind: "system"}``): a feature
such as a workspace's self-evolution keeps its clock here. Nobody changes such
a job through this module's public API — not an agent and not the user, whose
window shows it read-only — only the feature that owns it, acting as that same
system owner. A system job is not an agent's: no agent limits, no expiry.

Jobs an agent owns are also limited (the user's own jobs are not): no
interval under the user's agent_min_every_ms setting (one minute by default),
and a finished once job is deleted AGENT_ONCE_KEEP_MS after it ran. Any job's
interval is at most the user's max_every_ms setting (366 days by default, or
none).

A repeating job may carry an end, ``schedule.until_ms`` (saved from an ISO
``until``): once it passes, the job is disabled with the reason "ended" and
kept. Nothing else ends a job by age; a job aimed at a pane that stays gone is
disabled by the target_gone rule instead.

There is no daily total across jobs: one job's trouble must never stop the
others. What guards against a runaway is per job: a job that starts far more
often than its schedule allows within RUNAWAY_WINDOW_MS (an agent calling
run_now on it in a loop, say) is held for RUNAWAY_BACKOFF_MS and its owner pane
is told; every other job keeps running. A per-job ``max_runs_per_day`` is
still honoured when a job or the user's settings name one; none is the default.

A job marked ``policy.heavy`` is deferred, not skipped, while the machine's
memory is critical (resource_monitor): its slot waits with ``deferred_at`` set
and a "deferred_resource" run row, and once the level drops the deferred jobs
run one after another in the order they were deferred. Only scheduled runs
wait; a run the user (or an agent) starts by hand never does, and an unmarked
job keeps running as it always has. ``agentTeam.resources.deferHeavyJobs``
(default on) turns this off.

It runs only while the backend runs. Slots missed while Navide was closed are
caught up at most once per job (``catch_up: "once"``) or dropped (``"skip"``).

A ``once`` job has a single slot. Its first scheduled run — ok, error or
skipped — disables it; the job and its state stay for inspection.

Loop structure follows usage_service: a ``_wake`` event plus
``wait_for(timeout=_next_sleep)``; the sleep is the distance to the nearest due
job, capped at 60s and floored at 2s. The clock and the sleep are injectable
(cli_risk style), so tests drive time instead of waiting for it.

Invariant (OpenClaw #13992 / #16156 / #17852): ``next_run_at`` moves forward
only when its slot actually ran or was judged skipped. Reads and re-saves never
advance an overdue value — otherwise a daily job silently becomes a 48-hour one.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import plugin_host_events, resource_limits, resource_monitor
from .scheduler_store import SchedulerStore

log = logging.getLogger(__name__)

MAX_SLEEP_S = 60.0
MIN_SLEEP_S = 2.0
#: Consecutive-failure backoff ladder; a success resets it. A periodic job is
#: never disabled automatically, however long it keeps failing.
BACKOFF_S = (30, 60, 300, 900, 3600)
#: Catch-up after a restart: this many run right away, the rest are spaced
#: CATCH_UP_SPACING_S apart — all of them strictly one after another.
CATCH_UP_BURST = 5
CATCH_UP_SPACING_S = 5.0
#: A restarted backend comes up before any window does, so catch-up waits for a
#: window (and then briefly for its panes to register) instead of skipping every
#: missed job as "no_window".
CATCH_UP_WINDOW_WAIT_S = 120.0
CATCH_UP_SETTLE_S = 10.0
#: One catch-up run is waited for this long; one still trying to wake its pane
#: then goes on beside the next.
CATCH_UP_WAIT_S = 60.0
#: Why a pane could not be woken when that may pass by itself, and how long
#: after its start a scheduled run tries again.
WAKE_RETRY_CODES = frozenset({"session-mismatch", "window-not-ready", "window-timeout", "ui_action_timeout"})
WAKE_RETRY_AT_S = (60, 180, 300)
#: What an agent hears when it saves a repeating job with no end.
UNTIL_ADVISORY = (
    "this job repeats with no end; if it is meant to last only a while (a watch, "
    "a reminder series), set schedule.until so it stops by itself"
)
#: How long one run waits for the receiving window's delivery verdict — the
#: same wait cli_send's wait_for_delivery_s performs.
DELIVERY_WAIT_S = 30.0
#: How long a pipeline_start job asks whether a window holds its workspace.
PIPELINE_PROBE_S = 3.0

MIN_EVERY_MS = 60_000
#: The widest interval when the user's max_every_ms setting is off: a
#: technical bound only, far past any schedule a person sets.
EVERY_CEILING_MS = 100 * 365 * 24 * 3600 * 1000
#: A once job may be saved up to this far in the past (it then fires right
#: away) and no further ahead than MAX_ONCE_AHEAD_MS.
ONCE_PAST_GRACE_MS = 60_000
MAX_ONCE_AHEAD_MS = 10 * 365 * 24 * 3600 * 1000
#: A job with no max_runs_per_day of its own follows the user's setting
#: (see DEFAULT_SETTINGS), so the default is not written into its policy.
DEFAULT_POLICY: dict[str, Any] = {"catch_up": "once", "timeout_s": 1800}
_MAX_NAME = 200
_MAX_TEXT = 64 * 1024
_AT_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

#: Skip reasons — a skip is an expected state, never an error: it does not
#: count toward consecutive_errors and does not trigger backoff.
SKIP_NO_WINDOW = "no_window"
SKIP_BUSY = "busy"
SKIP_BUDGET = "budget"
SKIP_TARGET_GONE = "target_gone"
SKIP_MISSED = "missed"
SKIP_INTERRUPTED = "interrupted"
#: A job held because it started far more often than its schedule allows.
SKIP_RUNAWAY = "runaway"
#: A repeating job disabled because its schedule.until passed.
SKIP_ENDED = "ended"
#: A commander-targeted job whose commander's body is not in the job's workspace.
SKIP_COMMANDER_WORKSPACE_MISMATCH = "commander_workspace_mismatch"
#: A heavy job's slot held back while memory is critical; it runs once the
#: level drops. Not an error, and unlike the others the slot is not given up.
SKIP_DEFERRED_RESOURCE = "deferred_resource"
#: ui_settings key; default on (missing or anything but false means on).
DEFER_HEAVY_KEY = "agentTeam.resources.deferHeavyJobs"
#: Refusal code for a pane scheduling outside its own workspace (same as the MCP tool's).
CROSS_WORKSPACE = "SCHEDULER_CROSS_WORKSPACE"
#: A pane-id target that is gone (unknown-pane-id, never target-offline) this
#: many runs in a row disables the job and tells its owner — or the user — once.
#: A skip is still not an error; this is the one skip that stops a job.
TARGET_GONE_DISABLE_AFTER = 3

#: There is no cap on how many jobs agents keep enabled, per agent or in all.
#: Creation burst: one agent creating more than AGENT_CREATE_BURST jobs within
#: AGENT_CREATE_BURST_WINDOW_MS is told so, and the Schedule panel shows it for
#: AGENT_BURST_NOTICE_KEEP_MS. Nothing is refused. Twice the old per-agent
#: ceiling of 10 enabled jobs, in ten minutes, is past any setup a person asks
#: for and what a create loop (or a delete-and-recreate loop) looks like.
#: Creations are kept in their own record, so deleting a job does not erase one.
AGENT_CREATE_BURST = 20
AGENT_CREATE_BURST_WINDOW_MS = 10 * 60_000
AGENT_BURST_NOTICE_KEEP_MS = 24 * 3600 * 1000
AGENT_ONCE_KEEP_MS = 30 * 24 * 3600 * 1000

#: Runaway guard: a job that started at least
#: max(RUNAWAY_MIN_RUNS, RUNAWAY_FACTOR x its scheduled slots) times within
#: RUNAWAY_WINDOW_MS is held for RUNAWAY_BACKOFF_MS. Scheduled slots alone never
#: reach it; only extra starts (run_now, a re-armed once job) can.
RUNAWAY_WINDOW_MS = 10 * 60_000
RUNAWAY_MIN_RUNS = 10
RUNAWAY_FACTOR = 3
RUNAWAY_BACKOFF_MS = 30 * 60_000
#: A run that hit one model's spent quota (the CLI's limit message names the
#: model): the run is recorded as an error with this reason and the user is told
#: which model ran out and when it resets.
MODEL_QUOTA = "model_quota"
#: How long after a run was delivered its pane's limit message still counts as
#: that run's.
MODEL_QUOTA_AFTER_RUN_MS = 30 * 60_000

#: What the user sets in Settings → Scheduler. For the run counts None means
#: "no cap", the default: max_runs_per_day is any job's daily runs unless its
#: policy names its own, agent_max_runs_per_day the most one agent job may run
#: (or name) a day. agent_min_every_ms is the shortest interval of an agent's
#: job (never off, never under MIN_EVERY_MS); max_every_ms the longest interval
#: of any job, None for no bound.
DEFAULT_SETTINGS: dict[str, int | None] = {
    "max_runs_per_day": None,
    "agent_max_runs_per_day": None,
    "agent_min_every_ms": MIN_EVERY_MS,
    "max_every_ms": 366 * 24 * 3600 * 1000,
}
#: Per key: (lowest, highest, may be None).
_SETTINGS_BOUNDS: dict[str, tuple[int, int, bool]] = {
    "max_runs_per_day": (1, 1440, True),
    "agent_max_runs_per_day": (1, 1440, True),
    "agent_min_every_ms": (MIN_EVERY_MS, EVERY_CEILING_MS, False),
    "max_every_ms": (MIN_EVERY_MS, EVERY_CEILING_MS, True),
}


#: The actor behind a change made in a Navide window.
USER: dict[str, Any] = {"kind": "user"}
NOT_OWNER = "SCHEDULER_NOT_OWNER"
#: The owner kind of a job Navide itself keeps for one of its features.
SYSTEM = "system"
#: How long a job an agent deleted stays restorable.
TRASH_KEEP_MS = 24 * 60 * 60 * 1000
#: Sent to the main windows for each job that goes to the trash, so they can
#: offer to bring it back: {id, name}.
TRASHED_EVENT = "scheduler.trashed"
#: The refusal code for any change to a system job made through the public API.
SYSTEM_JOB = "SCHEDULER_SYSTEM_JOB"
LIMIT = "SCHEDULER_LIMIT"


class JobInvalid(ValueError):
    """A job definition that cannot be saved; the message is caller-facing.
    ``code`` names the refusal for a caller that branches or translates
    ("" when the message is all there is)."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


# ── schedule arithmetic ─────────────────────────────────────────────────────


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _local_ms(day: date, at: str, tz: ZoneInfo) -> int:
    """Epoch ms of wall-clock ``at`` on ``day`` in ``tz``.

    Built from the calendar date rather than by adding 24h, so a DST switch
    moves the UTC instant and keeps the wall-clock time. A wall time that does
    not exist that day (spring-forward gap) resolves with fold=0, i.e. just
    after the gap; an ambiguous one (fall-back) takes its first occurrence.
    """
    hour, minute = (int(part) for part in at.split(":"))
    when = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
    return int(when.timestamp() * 1000)


def next_run_after(schedule: dict[str, Any], after_ms: int) -> int | None:
    """The first slot strictly later than ``after_ms`` (epoch ms).

    None only for a once job whose moment has passed: it has no next slot.
    """
    kind = schedule.get("kind")
    if kind == "once":
        at = int(schedule["at_ms"])
        return at if at > after_ms else None
    if kind == "every":
        every = int(schedule["every_ms"])
        anchor = int(schedule["anchor_ms"])
        if after_ms < anchor:
            return anchor
        return anchor + ((after_ms - anchor) // every + 1) * every
    tz = _zone(str(schedule.get("tz") or "UTC"))
    at = str(schedule["at"])
    today = datetime.fromtimestamp(after_ms / 1000, tz).date()
    days = set(schedule.get("days") or range(1, 8)) if kind == "weekly" else set(range(1, 8))
    for offset in range(0, 9):
        day = today + timedelta(days=offset)
        if day.isoweekday() not in days:
            continue
        candidate = _local_ms(day, at, tz)
        if candidate > after_ms:
            return candidate
    raise ValueError(f"schedule has no slot: {schedule!r}")


def _day_start_ms(schedule: dict[str, Any], now_ms: int) -> int:
    """Local midnight of ``now_ms`` in the job's zone (system zone for every).

    Built from the calendar date of ``now_ms`` with that day's own UTC offset,
    so a DST switch later in the day does not move the day's start. Without a
    zone the naive local datetime resolves through the system zone rules.
    """
    tz = schedule.get("tz")
    if tz:
        zone = _zone(str(tz))
        day = datetime.fromtimestamp(now_ms / 1000, zone).date()
        return int(datetime(day.year, day.month, day.day, tzinfo=zone).timestamp() * 1000)
    day = datetime.fromtimestamp(now_ms / 1000).date()
    return int(datetime(day.year, day.month, day.day).timestamp() * 1000)


# ── the one validator (WS scheduler.upsert and MCP scheduler_upsert) ────────


def _require_str(obj: dict, key: str, what: str, *, limit: int = 4096) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise JobInvalid(f"{what} is required")
    if len(value) > limit:
        raise JobInvalid(f"{what} is too long")
    return value.strip()


def _int(value: Any, what: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
        raise JobInvalid(f"{what} must be an integer")
    if not low <= int(value) <= high:
        raise JobInvalid(f"{what} must be between {low} and {high}")
    return int(value)


def _valid_tz(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise JobInvalid("schedule.tz is required (an IANA zone such as \"Asia/Taipei\")")
    try:
        ZoneInfo(value.strip())
    except (ZoneInfoNotFoundError, ValueError):
        raise JobInvalid(f'unknown time zone "{value}"') from None
    return value.strip()


def _valid_at(value: Any) -> str:
    if not isinstance(value, str) or not _AT_RE.match(value.strip()):
        raise JobInvalid('schedule.at must be "HH:MM" (24-hour)')
    return value.strip()


def _until_ms(value: Any, tz: str | None) -> int:
    """An ISO ``until`` as epoch ms. A bare date means the end of that day, and
    a time with no offset is read in the schedule's tz (else this machine's)."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise JobInvalid("schedule.until must be an ISO 8601 date or time")
    if isinstance(value, int):
        return _int(value, "schedule.until_ms", 0, 2**53)
    text = value.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            when = datetime.fromisoformat(text) + timedelta(days=1, milliseconds=-1)
        else:
            when = datetime.fromisoformat(text)
    except ValueError:
        raise JobInvalid("schedule.until must be an ISO 8601 date or time") from None
    if when.tzinfo is None:
        when = when.replace(tzinfo=_zone(tz)) if tz else when.astimezone()
    return int(when.timestamp() * 1000)


def _with_until(
    schedule: dict[str, Any], raw: dict[str, Any], now_ms: int, previous: dict | None
) -> dict[str, Any]:
    """Add the optional end to a repeating schedule. Left out, the previous end
    stays (changing the time does not drop it); null clears it."""
    if "until" in raw:
        given = raw["until"]
    elif "until_ms" in raw:
        given = raw["until_ms"]
    else:
        given = (previous or {}).get("until_ms")
        if given is not None:
            schedule["until_ms"] = given
        return schedule
    if given is None:
        return schedule
    until = _until_ms(given, schedule.get("tz"))
    if until <= now_ms and until != (previous or {}).get("until_ms"):
        raise JobInvalid("schedule.until is in the past; pick a future time")
    schedule["until_ms"] = until
    return schedule


def until_iso(until_ms: int) -> str:
    return datetime.fromtimestamp(until_ms / 1000).astimezone().isoformat(timespec="seconds")


def _normalize_schedule(raw: Any, now_ms: int, previous: dict | None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise JobInvalid("schedule must be an object")
    kind = raw.get("kind")
    if kind == "once" and raw.get("until") is not None:
        raise JobInvalid("schedule.until is for repeating jobs; a once job runs a single time")
    if kind in ("every", "daily", "weekly"):
        return _with_until(_schedule_of_kind(raw, kind, now_ms, previous), raw, now_ms, previous)
    return _schedule_of_kind(raw, kind, now_ms, previous)


def _schedule_of_kind(raw: dict[str, Any], kind: Any, now_ms: int, previous: dict | None) -> dict[str, Any]:
    if kind == "every":
        every = _int(raw.get("every_ms"), "schedule.every_ms", MIN_EVERY_MS, EVERY_CEILING_MS)
        anchor = raw.get("anchor_ms")
        if anchor is None:
            # Keep the phase an unchanged interval already had.
            same = previous and previous.get("kind") == "every" and previous.get("every_ms") == every
            anchor = previous["anchor_ms"] if same else now_ms
        anchor = _int(anchor, "schedule.anchor_ms", 0, 2**53)
        return {"kind": "every", "every_ms": every, "anchor_ms": anchor}
    if kind == "daily":
        return {"kind": "daily", "at": _valid_at(raw.get("at")), "tz": _valid_tz(raw.get("tz"))}
    if kind == "weekly":
        days = raw.get("days")
        if not isinstance(days, list) or not days:
            raise JobInvalid("schedule.days must be a non-empty list of 1 (Mon) .. 7 (Sun)")
        clean = sorted({_int(d, "schedule.days[]", 1, 7) for d in days})
        return {
            "kind": "weekly", "days": clean,
            "at": _valid_at(raw.get("at")), "tz": _valid_tz(raw.get("tz")),
        }
    if kind == "once":
        if raw.get("at_ms") is not None:
            at = _int(raw["at_ms"], "schedule.at_ms", 0, 2**53)
        elif raw.get("in_ms") is not None:
            at = now_ms + _int(raw["in_ms"], "schedule.in_ms", 0, MAX_ONCE_AHEAD_MS)
        else:
            raise JobInvalid("schedule.at_ms or schedule.in_ms is required for a once job")
        # An unchanged moment is not re-checked: renaming a job that already
        # ran must not fail because its time is now in the past.
        unchanged = previous is not None and previous.get("kind") == "once" and previous.get("at_ms") == at
        if not unchanged:
            if at < now_ms - ONCE_PAST_GRACE_MS:
                raise JobInvalid("schedule.at_ms is in the past; pick a future time")
            if at > now_ms + MAX_ONCE_AHEAD_MS:
                raise JobInvalid("schedule.at_ms is more than 10 years ahead")
        return {"kind": "once", "at_ms": at}
    raise JobInvalid('schedule.kind must be "every", "daily", "weekly" or "once"')


def _normalize_action(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise JobInvalid("action must be an object")
    if raw.get("kind") == "evolve":
        # A workspace's self-evolution run: no pane, no text — the feature
        # that owns the job decides both when it fires.
        return {"kind": "evolve", "workspace": _require_str(raw, "workspace", "action.workspace")}
    if raw.get("kind") == "ship_digest":
        # A workspace's daily Shipped Log digest, pushed to the bound chats:
        # no pane, no text, like evolve.
        return {"kind": "ship_digest", "workspace": _require_str(raw, "workspace", "action.workspace")}
    if raw.get("kind") == "pipeline_start":
        return _normalize_pipeline_action(raw)
    if raw.get("kind") != "message":
        raise JobInvalid('action.kind must be "message" or "pipeline_start"')
    action: dict[str, Any] = {
        "kind": "message",
        "workspace": _require_str(raw, "workspace", "action.workspace"),
    }
    for key in ("pane_id", "pane_name"):
        value = raw.get(key)
        if value is None or value == "":
            continue
        if not isinstance(value, str) or not value.strip() or "/" in value or len(value) > 256:
            raise JobInvalid(f"action.{key} must be a pane id / name without '/'")
        action[key] = value.strip()
    commander_id = raw.get("commander_id")
    if commander_id is not None and commander_id != "":
        # Sent to the commander's current body at run time (0.2.51).
        if not isinstance(commander_id, str) or not commander_id.strip() or "/" in commander_id \
                or len(commander_id) > 64:
            raise JobInvalid("action.commander_id must be a commander id")
        action["commander_id"] = commander_id.strip()
    if "pane_id" not in action and "pane_name" not in action and "commander_id" not in action:
        raise JobInvalid("action needs pane_id or pane_name")
    action["text"] = _require_str(raw, "text", "action.text", limit=_MAX_TEXT)
    return action


def _normalize_policy(raw: Any, previous: dict[str, Any] | None) -> dict[str, Any]:
    """Validate ``raw`` key by key over ``previous`` (defaults for a new job)."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise JobInvalid("policy must be an object")
    policy = {**DEFAULT_POLICY, **(previous or {})}
    if raw.get("catch_up") is not None:
        if raw["catch_up"] not in ("once", "skip"):
            raise JobInvalid('policy.catch_up must be "once" or "skip"')
        policy["catch_up"] = raw["catch_up"]
    if raw.get("max_runs_per_day") is not None:
        policy["max_runs_per_day"] = _int(raw["max_runs_per_day"], "policy.max_runs_per_day", 1, 1440)
    elif "max_runs_per_day" in raw:
        # null: the job drops its own count and follows the user's setting.
        policy.pop("max_runs_per_day", None)
    if raw.get("timeout_s") is not None:
        policy["timeout_s"] = _int(raw["timeout_s"], "policy.timeout_s", 60, 86400)
    if raw.get("heavy") is not None:
        if not isinstance(raw["heavy"], bool):
            raise JobInvalid("policy.heavy must be true or false")
        if raw["heavy"]:
            policy["heavy"] = True
        else:
            policy.pop("heavy", None)
    return policy


def is_heavy(job: dict[str, Any]) -> bool:
    """Only an explicit ``policy.heavy: true`` makes a job heavy."""
    return (job.get("policy") or {}).get("heavy") is True


def defer_heavy_enabled() -> bool:
    return resource_limits.current().get(DEFER_HEAVY_KEY) is not False


def _initial_state() -> dict[str, Any]:
    return {
        "next_run_at": None,
        "running_at": None,
        "last_run_at": None,
        "last_status": None,
        "last_skip_reason": None,
        "last_error": None,
        # The failed run's reason ("no_window", "pipeline_not_found", ...), so a
        # window can say it in the UI language; last_error keeps the detail.
        "last_error_code": None,
        # The names that go into those words, for a reason that has any.
        "last_error_about": None,
        "last_duration_ms": None,
        "consecutive_errors": 0,
        "backoff_until": None,
        "last_msg_key": None,
        "consecutive_target_gone": 0,
        "disabled_reason": None,
    }


def _clear_target_gone(state: dict[str, Any]) -> None:
    """Forget a gone-target streak: the job was re-enabled or now aims elsewhere."""
    state["consecutive_target_gone"] = 0
    state["disabled_reason"] = None


def _once_rearm(schedule: dict[str, Any], now_ms: int) -> int:
    """The slot a re-enabled once job waits for; refuses one whose time passed."""
    slot = next_run_after(schedule, now_ms)
    if slot is None:
        raise JobInvalid(
            "this once job's time has passed; set a new schedule.at_ms or in_ms to enable it"
        )
    return slot


def normalize_job(raw: Any, existing: dict[str, Any] | None, now_ms: int) -> dict[str, Any]:
    """Validate a job from a client and merge it onto the stored one.

    The single validator shared by the WS handler and the MCP tool. ``state``
    is server-owned: anything the client sends there is ignored. ``next_run_at``
    is recomputed only when the schedule changes or the job is (re-)enabled —
    never merely because the job was saved again (see the module invariant).

    Updating an existing job is partial: a field left out (or null) keeps its
    stored value, and ``policy`` merges key by key. ``action``, when sent, is
    validated whole — never merged — so a target cannot end up half old, half
    new.
    """
    if not isinstance(raw, dict):
        raise JobInvalid("job must be an object")

    def keep(key: str) -> bool:
        return existing is not None and raw.get(key) is None

    name = existing["name"] if keep("name") else _require_str(raw, "name", "name", limit=_MAX_NAME)
    enabled = raw.get("enabled")
    if enabled is None:
        enabled = existing["enabled"] if existing else True
    if not isinstance(enabled, bool):
        raise JobInvalid("enabled must be true or false")
    schedule = (
        dict(existing["schedule"]) if keep("schedule") else _normalize_schedule(
            raw.get("schedule"), now_ms, existing["schedule"] if existing else None
        )
    )
    action = dict(existing["action"]) if keep("action") else _normalize_action(raw.get("action"))
    policy = _normalize_policy(raw.get("policy"), existing["policy"] if existing else None)
    state = dict(existing["state"]) if existing else _initial_state()
    changed = existing is None or schedule != existing["schedule"]
    reenabled = existing is not None and enabled and not existing["enabled"]
    if schedule["kind"] == "once":
        if changed:
            # Its one slot, even if it lies within the grace minute behind now.
            state["next_run_at"] = schedule["at_ms"]
        elif reenabled:
            state["next_run_at"] = _once_rearm(schedule, now_ms)
    elif changed or reenabled or state.get("next_run_at") is None:
        state["next_run_at"] = next_run_after(schedule, now_ms)
    if reenabled or (existing is not None and action != existing["action"]):
        _clear_target_gone(state)
    return {
        "id": existing["id"] if existing else str(uuid.uuid4()),
        "name": name,
        "enabled": enabled,
        "created_at": existing["created_at"] if existing else now_ms,
        "updated_at": now_ms,
        "schedule": schedule,
        "action": action,
        "policy": policy,
        "state": state,
    }


# ── ownership ───────────────────────────────────────────────────────────────


def owner_of(actor: dict[str, Any]) -> dict[str, Any]:
    """The owner record of a job ``actor`` creates."""
    if actor.get("kind") == "pane":
        record = {key: actor.get(key, "") for key in ("kind", "pane_id", "pane_name", "workspace")}
        # An agent changing the user's job on the user's instruction or
        # confirmation (change_gate): still the agent's edit for Guard.
        # "unasked": the user neither agreed to that edit nor told the agent to.
        return {**record, **{key: True for key in ("for_user", "unasked") if actor.get(key) is True}}
    if actor.get("kind") == SYSTEM:
        return {key: actor.get(key, "") for key in ("kind", "feature", "workspace")}
    return {"kind": actor.get("kind") or "external"}


def system_owner(feature: str, workspace: str) -> dict[str, Any]:
    """The owner (and actor) record of a job Navide keeps for ``feature``."""
    return {"kind": SYSTEM, "feature": feature, "workspace": workspace}


def is_system(who: dict[str, Any] | None) -> bool:
    """Whether an owner or actor is Navide itself."""
    return (who or USER).get("kind") == SYSTEM


def is_agent(who: dict[str, Any] | None) -> bool:
    """Whether an owner or actor is an agent (anything but the user or Navide)."""
    return (who or USER).get("kind") not in ("user", SYSTEM)


def user_said(who: dict[str, Any] | None) -> bool:
    """Whether the user did it, or told or let an agent do it: what an agent did
    on its own does not spend on an API key the user has not opened to agents."""
    who = who or USER
    return not is_agent(who) or (who.get("for_user") is True and who.get("unasked") is not True)


def not_started_about(answer: dict[str, Any], pipeline_id: str) -> dict[str, str] | None:
    """The names in the notice of a run not begun for the API key it would use."""
    from . import app

    if answer.get("error_code") != "agents-not-allowed" or not answer.get("account"):
        return None
    names = {p["id"]: p.get("name") for p in app.stages_store.list_pipelines()}
    return {"pipeline": names.get(pipeline_id) or pipeline_id, "account": answer["account"]}


async def tell_not_started(name: str, workspace: str, about: dict[str, str]) -> None:
    """Tell the user, on the desktop, that a run was not begun and why.
    ``name``: the schedule's or the webhook's."""
    from . import app
    from .ipc import make_event

    await app.broadcast(make_event("pipeline.not_started", {"name": name, "workspace": workspace, "about": about}))


def saved_by_agent(job: dict[str, Any]) -> bool:
    """Whether the last to save the job was an agent on its own. The user takes
    it over by saving it, changed or not."""
    return not user_said(job.get("updated_by") or job.get("owner"))


def _edited_by(actor: dict[str, Any], now: int) -> dict[str, Any]:
    """What is kept of an edit: who, and when. One the user had to agree to is
    of when they were asked: what changed while they decided was not on the card."""
    return {**owner_of(actor), "at": int(actor.get("asked_at") or now)}


def saved_at(job: dict[str, Any]) -> int:
    """When (ms) ``updated_by`` saved it. ``updated_at`` also moves when Navide
    pauses the job or puts one back. A save from before this was noted is older
    than any change of a pipeline that is."""
    return int((job.get("updated_by") or {}).get("at") or job["created_at"])


def _owner_pane(owner: dict[str, Any]) -> str | None:
    """The live pane id a pane owner resolves to now, or None once it is gone.

    Resolved through the alias table: reattaching a pane mints a new id, and the
    job still belongs to the pane the old one became.
    """
    from . import agent_messaging

    entry = agent_messaging.current(str(owner.get("pane_id") or ""))
    return entry.pane_id if entry is not None else None


def owner_gone(owner: dict[str, Any]) -> bool:
    return owner.get("kind") == "pane" and _owner_pane(owner) is None


def may_change(actor: dict[str, Any], job: dict[str, Any]) -> bool:
    """The user may change any job; an agent only a job it created itself."""
    owner = job.get("owner") or USER
    if is_system(owner):
        # Checked before the user's blanket right: the user changes a system
        # job through the feature that owns it, never directly.
        return is_system(actor) and owner_of(actor) == owner_of(owner)
    if is_system(actor):
        return False  # a feature acts only on its own job
    if not is_agent(actor) or (actor.get("kind") == "pane" and actor.get("for_user") is True):
        # for_user: an agent the change gate let through on the user's say-so.
        return True
    if owner.get("kind") == "pane":
        return actor.get("kind") == "pane" and _owner_pane(owner) == actor.get("pane_id")
    return owner.get("kind") == "external" and actor.get("kind") == "external"


#: Where the user changes a system job, by the feature that owns it.
_SYSTEM_JOB_HOME = {"evolve": "Self-evolution", "shipped-log": "Shipped Log"}


def _system_job(job: dict[str, Any]) -> dict[str, Any]:
    owner = job.get("owner") or USER
    home = _SYSTEM_JOB_HOME.get(str(owner.get("feature") or ""), "Self-evolution")
    return {
        "ok": False,
        "code": SYSTEM_JOB,
        "error": f'this job belongs to Navide\'s "{owner.get("feature") or "system"}" feature for '
        f'{owner.get("workspace") or "a workspace"}; change it from that workspace '
        f"(sidebar workspace menu → {home}), not from the Schedule panel",
        "owner": dict(owner),
    }


def _not_owner(job: dict[str, Any]) -> dict[str, Any]:
    owner = job.get("owner") or USER
    if is_system(owner):
        return _system_job(job)
    if not is_agent(owner):
        why = "this job was created by the user"
    elif owner_gone(owner):
        why = "the pane that created this job is gone, so only the user can change it now"
    else:
        name = owner.get("pane_name") or owner.get("kind")
        why = f'this job belongs to another agent ("{name}")'
    return {
        "ok": False,
        "code": NOT_OWNER,
        "error": f"{why}; an agent may only change jobs it created — ask the user to change it "
        "in Navide's Schedule panel, or create a job of your own",
        "owner": dict(owner),
    }


def _limit(limit: str, bound: int, used: int, error: str) -> dict[str, Any]:
    """An agent limit refusal. ``max`` is the bound, a minimum for an interval."""
    return {"ok": False, "code": LIMIT, "limit": limit, "max": bound, "used": used, "error": error}


def normalize_settings(raw: Any, previous: dict[str, Any] | None = None) -> dict[str, int | None]:
    """Validate ``raw`` key by key over ``previous`` (defaults when None). A
    key set to None turns that cap off; a key left out keeps its value."""
    if not isinstance(raw, dict):
        raise JobInvalid("settings must be an object")
    settings = {**DEFAULT_SETTINGS, **(previous or {})}
    for key, (low, high, may_be_off) in _SETTINGS_BOUNDS.items():
        if key not in raw:
            continue
        if raw[key] is None and not may_be_off:
            raise JobInvalid(f"{key} cannot be turned off")
        settings[key] = None if raw[key] is None else _int(raw[key], key, low, high)
    return {key: settings[key] for key in DEFAULT_SETTINGS}


def _lowest(*caps: int | None) -> int | None:
    present = [cap for cap in caps if cap is not None]
    return min(present) if present else None


def _every_too_long(job: dict[str, Any], longest: int | None) -> str | None:
    """Why ``job``'s interval is past the user's max_every_ms, or None."""
    schedule = job["schedule"]
    if longest is None or schedule["kind"] != "every" or schedule["every_ms"] <= longest:
        return None
    return (
        f"schedule.every_ms must be at most {longest} "
        "(the longest interval in the user's Settings → Scheduler)"
    )


def _agent_definition_limit(job: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any] | None:
    schedule = job["schedule"]
    shortest = int(settings["agent_min_every_ms"])
    if schedule["kind"] == "every" and schedule["every_ms"] < shortest:
        return _limit(
            "min_every_ms", shortest, schedule["every_ms"],
            f"an agent's job may run at most every {shortest} ms (the user's setting); "
            "to watch a pane, use cli_wait_idle instead",
        )
    cap = settings["agent_max_runs_per_day"]
    runs = job["policy"].get("max_runs_per_day")
    if runs is not None and cap is not None and int(runs) > cap:
        return _limit(
            "max_runs_per_day", cap, int(runs),
            f"an agent's job may run at most {cap} times a day (the user's setting)",
        )
    return None


def _creator_key(owner: dict[str, Any]) -> str:
    """One agent creator: a pane by its id, anything else by its kind."""
    return str(owner.get("pane_id") or owner.get("kind") or "external")


def runaway_bound(schedule: dict[str, Any]) -> int:
    """Starts within RUNAWAY_WINDOW_MS that mark a job as running away."""
    slots = 1
    if schedule.get("kind") == "every":
        slots = -(-RUNAWAY_WINDOW_MS // int(schedule["every_ms"]))
    return max(RUNAWAY_MIN_RUNS, RUNAWAY_FACTOR * slots)


def view(job: dict[str, Any]) -> dict[str, Any]:
    """A job as clients see it: with ``owner_gone`` for a pane owner that is
    gone, and a repeating job's end also as ISO ``schedule.until``."""
    out = {**job, "owner_gone": owner_gone(job.get("owner") or USER)}
    until = (job.get("schedule") or {}).get("until_ms")
    if until is not None:
        out["schedule"] = {**job["schedule"], "until": until_iso(int(until))}
    return out


# ── bridge to the existing delivery path ────────────────────────────────────


def _normalize_pipeline_action(raw: dict[str, Any]) -> dict[str, Any]:
    """Start a pipeline run in a workspace: the pipeline named by id or by
    name (exactly one), resolved each time the job runs, and the run's task."""
    action: dict[str, Any] = {
        "kind": "pipeline_start",
        "workspace": _require_str(raw, "workspace", "action.workspace"),
    }
    given = [key for key in ("pipeline_id", "pipeline_name") if raw.get(key) not in (None, "")]
    if len(given) != 1:
        raise JobInvalid("action needs exactly one of pipeline_id or pipeline_name")
    key = given[0]
    value = raw[key]
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise JobInvalid(f"action.{key} must be a non-empty string of at most 256 characters")
    action[key] = value.strip()
    action["task"] = _require_str(raw, "task", "action.task", limit=_MAX_TEXT)
    return action


def _no_window_detail(workspace: str) -> str:
    return (
        f"no Navide window has {workspace} open; a scheduled pipeline run never "
        "opens one — open the workspace, then run the job again"
    )


def resolve_pipeline(pipelines: list[dict[str, Any]], action: dict[str, Any]) -> tuple[str, str]:
    """(pipeline id, "") for a pipeline_start action, or ("", why not).

    An id must exist; a name must match exactly one pipeline's name exactly."""
    if action.get("pipeline_id"):
        wanted = action["pipeline_id"]
        if any(p.get("id") == wanted for p in pipelines):
            return wanted, ""
        return "", f'no pipeline has id "{wanted}"'
    name = action.get("pipeline_name") or ""
    matches = [p.get("id") for p in pipelines if p.get("name") == name]
    if len(matches) == 1:
        return str(matches[0]), ""
    if not matches:
        return "", f'no pipeline is named "{name}"'
    return "", f'{len(matches)} pipelines are named "{name}"; name it by pipeline_id instead'


class LiveBridge:
    """What the service needs from the rest of the backend, in one seam.

    Tests swap this for a fake; production reaches cli_send's own send path in
    the MCP server module (imported late — it imports this package's app).
    """

    def has_window(self) -> bool:
        from . import app

        return any(not getattr(s, "dead", False) for s in list(app._SESSIONS))

    def pipelines(self) -> list[dict[str, Any]]:
        """The pipelines a pipeline_start job may name, as pipeline_list has them."""
        from . import app

        return app.stages_store.list_pipelines()

    async def window_holds(self, workspace: str) -> bool:
        """True when a window holds ``workspace``: a pipeline run starts nowhere else."""
        from .mcp_server import server as mcp

        return await mcp._probe_window(workspace, PIPELINE_PROBE_S)

    def still_queued(self, msg_key: str | None) -> bool:
        """True while this job's previous message still waits in the target's queue."""
        if not msg_key:
            return False
        from .mcp_server import server as mcp

        entry = mcp._mcp_message_status.get(msg_key)
        return entry is not None and entry.get("status") == "queued"

    def message_outcome(self, msg_key: str | None) -> dict[str, Any] | None:
        """Where a sent message stands, {status, reason}; None once the send is
        no longer tracked (the table keeps about an hour, and a restart clears it)."""
        if not msg_key:
            return None
        from .mcp_server import server as mcp

        entry = mcp._mcp_message_status.get(msg_key)
        return None if entry is None else {"status": entry.get("status"), "reason": entry.get("reason")}

    async def _target_entry(self, action: dict[str, Any]) -> Any:
        """The registered pane a message job's action names now, or None."""
        from . import agent_messaging

        action = await asyncio.to_thread(commander_target, action)
        if action.get(_WORKSPACE_MISMATCH):
            return None
        if action.get("pane_id"):
            return agent_messaging.current(action["pane_id"])
        if action.get("pane_name"):
            return agent_messaging.resolve("", _qualified(action)).pane
        return None

    async def target_pane_id(self, action: dict[str, Any]) -> str:
        """The pane id a message job's action names now, or ""."""
        entry = await self._target_entry(action)
        return str(entry.pane_id) if entry is not None else ""

    async def budget_limited(self, action: dict[str, Any]) -> bool:
        """True when the target pane's CLI is marked out of quota in the usage cache.

        Cache only — never asks a vendor for a fresh reading.
        """
        from .usage_service import service

        entry = await self._target_entry(action)
        if entry is None or not entry.agent_key:
            return False
        try:
            payload = await asyncio.to_thread(service.payload)
        except Exception:  # noqa: BLE001 — no reading is not "limited"
            return False
        snap = (payload.get("providers") or {}).get(entry.agent_key)
        if not isinstance(snap, dict):
            return False
        if snap.get("status") == "rate-limited":
            return True
        for window in snap.get("windows") or []:
            # A "-model" window is one model's quota, not the account's.
            if not isinstance(window, dict) or str(window.get("kind") or "").endswith("-model"):
                continue
            used = window.get("usedPercent")
            if isinstance(used, (int, float)) and used >= 100:
                return True
        return False

    async def deliver(self, action: dict[str, Any]) -> dict[str, Any]:
        """Send through cli_send's path with open_target=True; map its answer."""
        from .mcp_server import server as mcp

        action = await asyncio.to_thread(commander_target, action)
        if action.get(_WORKSPACE_MISMATCH):
            return {"status": "skipped", "reason": SKIP_COMMANDER_WORKSPACE_MISMATCH,
                    "detail": "its commander's pane is not in this job's workspace"}
        if not action.get("pane_id") and not action.get("pane_name"):
            return {"status": "skipped", "reason": SKIP_TARGET_GONE,
                    "detail": "its commander has no pane to send to"}
        if action.get("pane_id"):
            action, refused = await self._wake_unheld(action)
            if refused is not None:
                return refused
        answer = await mcp._send(
            mcp._Caller(kind="host"),
            "" if action.get("pane_id") else _qualified(action),
            action["text"],
            wait_for_delivery_s=DELIVERY_WAIT_S,
            pane_id=action.get("pane_id") or "",
            open_target=True,
            taint_detail=action.get(TAINT_KEY) or "",
            even_if_running=TAINT_KEY not in action,  # the user's own job, not an agent's
        )
        return outcome_of_send(answer)

    async def _wake_unheld(
        self, action: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Wake the target pane when no connected window holds it (the chat's wake).

        After a crash or a reboot the workspace may be open in no window, so the
        id names nothing live although its record still holds the conversation.
        The record found under that exact id gives the session; the wake opens
        the workspace and the pane onto that very session, and a pane it comes
        back as under a new id is the same conversation, so the job follows it
        (``state.rebound_from``). A name is never used. A placeholder whose
        conversation runs in one other pane keeps the job: only this run is sent
        there, and the next one looks again. Returns the action to
        send, and an outcome instead when the pane could not be woken; with no
        record of the id the send path answers as it always has.
        """
        from . import agent_messaging, channels

        pane_id = str(action.get("pane_id") or "")
        workspace = str(action.get("workspace") or "")
        held = agent_messaging.current(pane_id)
        online = held is not None and not getattr(held, "offline", False)
        if not workspace or (online and held.realized):
            return action, None
        session_id = await asyncio.to_thread(_recorded_session, workspace, pane_id)
        if not session_id:
            return action, None
        # A placeholder is opened by the send, unless its conversation runs in another pane: sent there.
        result = {"code": "session-open-elsewhere"} if online else await channels.wake_pane(pane_id, workspace, session_id)
        code = str(result.get("code") or "")
        woken = str(result.get("pane_id") or "") if result.get("ok") else ""
        if not woken and code == "session-open-elsewhere":
            woken = await asyncio.to_thread(_sole_live_pane, workspace, session_id, skip_ended=online)
        if not woken and online:
            return action, None
        if not woken:
            if code == "no-window":
                return action, {"status": "skipped", "reason": SKIP_NO_WINDOW, "wake_code": code,
                                "detail": "no Navide window is open to wake the target pane in"}
            return action, {
                "status": "skipped", "reason": SKIP_TARGET_GONE, "wake_code": code or "?",
                "detail": f'target pane {pane_id} is not open and could not be woken ({code or "?"})',
            }
        if woken != pane_id and result.get("succeeded"):
            # The target was closed and taken over by another pane: the job follows that pane.
            log.info("scheduler: target %s was taken over by %s", pane_id, woken)
            await get_service().rebind_after_rebuild(pane_id, woken, session_id, "", succession=True)
        elif online:
            log.info("scheduler: target %s is closed and its session %s runs in %s: this run goes there", pane_id, session_id, woken)
        elif woken != pane_id:
            log.info("scheduler: target %s woke as %s (session %s)", pane_id, woken, session_id)
            await get_service().rebind_after_rebuild(pane_id, woken, session_id, session_id)
        return {**action, "pane_id": woken}, None

    async def notify_not_sent(self, job: dict[str, Any], outcome: dict[str, Any]) -> None:
        """Tell the user at once that a run of ``job`` did not reach its target.

        Every window gets ``scheduler.job_not_sent`` (its notice offers the job's
        editor to point it at another pane), and the chats the job concerns get
        the same through the channel manager.
        """
        from . import app
        from .channels import get_manager
        from .ipc import make_event

        action = job.get("action") or {}
        notice = {
            "id": job.get("id"), "name": job.get("name") or job.get("id"),
            "reason": outcome.get("reason") or "", "detail": outcome.get("detail") or "",
            "wake_code": outcome.get("wake_code") or "",
            "pane_id": action.get("pane_id") or "", "workspace": action.get("workspace") or "",
        }
        if outcome.get("reason") == MODEL_QUOTA:
            notice.update(model=outcome.get("model") or "", resets_at=outcome.get("resets_at") or "")
        await app.broadcast(make_event("scheduler.job_not_sent", notice))
        manager = get_manager()
        if manager is not None:
            owner = job.get("owner") or USER
            await manager.notify_schedule_not_sent(
                job_id=str(notice["id"] or ""),
                name=str(notice["name"]), target_pane_id=str(notice["pane_id"]),
                workspace=str(notice["workspace"]), wake_code=str(notice["wake_code"]),
                owner_pane_id=str(owner.get("pane_id") or "") if owner.get("kind") == "pane" else "",
                **({"model": str(notice["model"]), "resets_at": str(notice["resets_at"])}
                   if outcome.get("reason") == MODEL_QUOTA else {}),
            )
        if outcome.get("wake_tries"):
            await self._tell_owner_not_woken(job, int(outcome["wake_tries"]))

    async def _tell_owner_not_woken(self, job: dict[str, Any], tries: int) -> None:
        """Tell the pane that made ``job`` its target could not be woken, unless
        that pane is the target itself."""
        from .mcp_server import server as mcp

        owner, action = job.get("owner") or USER, job.get("action") or {}
        pane = _owner_pane(owner) if owner.get("kind") == "pane" else None
        if pane is None or pane == _owner_pane(action):
            return
        # Another agent may have named it last: one line, and marked as its words.
        name = " ".join("".join(c if c.isprintable() else " " for c in str(job.get("name") or "")).split())
        text = (
            f'[Navide scheduler] Your job "{name or job.get("id")}" (id {job.get("id")}) did not '
            f'reach its target pane {action.get("pane_id")}: it could not be woken, tried again {tries} times.'
        )
        answer = await mcp._send(
            mcp._Caller(kind="host"), "", text, pane_id=pane, open_target=False,
            taint_detail=_with_origin(job).get(TAINT_KEY) or "",
        )
        if not answer.get("ok"):
            log.warning("scheduler: could not tell owner pane %s: %s", pane, answer.get("error"))

    async def deliver_evolve(self, action: dict[str, Any], manual: bool) -> dict[str, Any]:
        """Start a workspace's self-evolution run; the evolve service answers
        with a run outcome of the same shape :meth:`deliver` returns."""
        from . import evolve_service

        return await evolve_service.get_service().start_from_scheduler(
            action["workspace"], manual=manual
        )

    async def deliver_ship_digest(self, action: dict[str, Any], manual: bool) -> dict[str, Any]:
        """Push a workspace's Shipped Log digest; the plugin answers with a run
        outcome of the same shape :meth:`deliver` returns."""
        from .shipped_log import digest

        return await digest.run(action["workspace"], manual=manual)

    async def deliver_pipeline(self, action: dict[str, Any]) -> dict[str, Any]:
        """Start a pipeline run through pipeline_start's own path
        (ui.pipeline.start in the window that holds the workspace).

        Never opens a window: with none holding the workspace the run is an
        error that says so."""
        from . import app
        from .mcp_server import server as mcp

        workspace = action["workspace"]
        pipeline_id, problem = resolve_pipeline(app.stages_store.list_pipelines(), action)
        if problem:
            return {"status": "error", "reason": "pipeline_not_found", "detail": problem}
        if not await mcp._probe_window(workspace, PIPELINE_PROBE_S):
            return {"status": "error", "reason": SKIP_NO_WINDOW, "detail": _no_window_detail(workspace)}
        by_agent = action.get(BY_AGENT_KEY) or (action.get(SAVED_AT_KEY) is not None and await asyncio.to_thread(
            app.stages_store.agent_edited_at, pipeline_id) > action[SAVED_AT_KEY])
        answer = await mcp._start_pipeline_run(
            mcp._Caller(kind="host"), workspace, action["task"], pipeline_id,
            taint_detail=action.get(TAINT_KEY) or "", origin="schedule",
            **({"by_agent": True} if by_agent else {}),
        )
        if answer.get("ok"):
            return {"status": "ok", "detail": f'started pipeline "{pipeline_id}"'}
        about = not_started_about(answer, pipeline_id)
        return {
            **({"about": about} if about else {}),
            "status": "error",
            "reason": str(answer.get("error_code") or "start_refused"),
            "detail": str(answer.get("error") or "the window did not start the run"),
        }

    async def notify_not_started(self, job: dict[str, Any], about: dict[str, Any]) -> None:
        await tell_not_started(str(job.get("name") or job.get("id")), str(job["action"].get("workspace") or ""), about)

    async def notify_disabled(self, job: dict[str, Any]) -> None:
        """Tell whoever should know that ``job`` stopped because its target is gone.

        The owner pane hears it as a message, through the same path; when the
        owner is the user, or a pane that is gone too, every window gets a
        ``scheduler.job_disabled`` event to show the user instead.
        """
        from . import app
        from .ipc import make_event
        from .mcp_server import server as mcp

        owner = job.get("owner") or USER
        name = job.get("name") or job.get("id")
        target = (job.get("action") or {}).get("pane_id") or ""
        count = (job.get("state") or {}).get("consecutive_target_gone") or TARGET_GONE_DISABLE_AFTER
        await _chat_notice("notify_schedule_disabled", job, count=int(count))
        pane = _owner_pane(owner) if owner.get("kind") == "pane" else None
        if pane is not None:
            text = (
                f'[Navide scheduler] Your job "{name}" (id {job.get("id")}) was disabled: '
                f"its target pane {target} was gone {count} runs in a row. Point it at a live "
                "pane with scheduler_upsert and enable it again, or remove it."
            )
            answer = await mcp._send(
                mcp._Caller(kind="host"), "", text, pane_id=pane, open_target=False, notice=True,
            )
            if answer.get("ok"):
                return
            log.warning("scheduler: could not tell owner pane %s: %s", pane, answer.get("error"))
        await app.broadcast(make_event("scheduler.job_disabled", {
            "id": job.get("id"), "name": name, "reason": SKIP_TARGET_GONE,
            "pane_id": target, "count": count,
        }))

    async def notify_create_burst(self, owner: dict[str, Any], count: int) -> None:
        """Tell an agent's pane it has created ``count`` jobs in a short time."""
        from .mcp_server import server as mcp

        pane = _owner_pane(owner) if owner.get("kind") == "pane" else None
        if pane is None:
            return
        text = (
            f"[Navide scheduler] You created {count} scheduled jobs in the last "
            f"{AGENT_CREATE_BURST_WINDOW_MS // 60_000} minutes. They were all saved, and the "
            "user can see this in the Schedule panel. If a loop is creating (or deleting and "
            "re-creating) jobs, stop it and reuse one job with scheduler_upsert instead."
        )
        answer = await mcp._send(mcp._Caller(kind="host"), "", text, pane_id=pane, open_target=False, notice=True)
        if not answer.get("ok"):
            log.warning("scheduler: could not tell owner pane %s: %s", pane, answer.get("error"))

    async def notify_runaway(self, job: dict[str, Any], used: int) -> None:
        """Tell ``job``'s owner pane it is held as a runaway. Without a live
        owner pane the job's row in the Schedule panel says it instead."""
        from .mcp_server import server as mcp

        owner = job.get("owner") or USER
        await _chat_notice("notify_schedule_runaway", job, count=used)
        pane = _owner_pane(owner) if owner.get("kind") == "pane" else None
        if pane is None:
            return
        minutes = RUNAWAY_BACKOFF_MS // 60_000
        text = (
            f'[Navide scheduler] Your job "{job.get("name") or job.get("id")}" (id {job.get("id")}) '
            f"started {used} times in {RUNAWAY_WINDOW_MS // 60_000} minutes, far more than its "
            f"schedule, so it is held for {minutes} minutes; your other jobs keep running. "
            "If something keeps calling scheduler_run_now on it, stop that loop."
        )
        answer = await mcp._send(mcp._Caller(kind="host"), "", text, pane_id=pane, open_target=False, notice=True)
        if not answer.get("ok"):
            log.warning("scheduler: could not tell owner pane %s: %s", pane, answer.get("error"))


async def _chat_notice(method: str, job: dict[str, Any], **fields: Any) -> None:
    """The same chats a not-sent notice reaches hear ``job``'s news, with its buttons
    (channels manager ``method``). Never raises: the job is held or disabled either way."""
    from .channels import get_manager

    manager = get_manager()
    if manager is None:
        return
    owner = job.get("owner") or USER
    action = job.get("action") or {}
    try:
        await getattr(manager, method)(
            job_id=str(job.get("id") or ""), name=str(job.get("name") or job.get("id") or ""),
            target_pane_id=str(action.get("pane_id") or ""),
            owner_pane_id=str(owner.get("pane_id") or "") if owner.get("kind") == "pane" else "", **fields,
        )
    except Exception as err:  # noqa: BLE001
        log.warning("scheduler: the chat notice %s failed: %s", method, err)


# ── commanders (0.2.51) ────────────────────────────────────────────────────


async def _commander_scope(
    actor: dict[str, Any], action: dict[str, Any], existing: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """A pane may aim a job only at a commander of its own workspace (the rule
    the MCP tool keeps for pane targets). The user and Navide are not limited;
    an action saved unchanged is not checked again."""
    commander_id = action.get("commander_id")
    if actor.get("kind") != "pane" or not commander_id:
        return None
    if existing is not None and existing.get("action") == action:
        return None
    own = str(actor.get("workspace") or "")
    if await asyncio.to_thread(commander_in_workspace, commander_id, own):
        return None
    return {
        "ok": False, "code": CROSS_WORKSPACE,
        "error": f'a pane may only schedule commanders of its own workspace ("{own}") — '
        "ask the user, or a pane in that workspace, to schedule it",
    }


#: commander_migrations.kind of a job moved onto a commander.
COMMANDER_MIGRATION_KIND = "scheduler_job"
#: state key: disabled because its commander was archived (enabled again on resume).
_COMMANDER_PAUSED = "commander_paused"


def _commander_body(commander_id: str) -> Any:
    """The commander's current body, else its latest one; None when unknown."""
    from . import commander_service

    try:
        service = commander_service.current()
        body = service.body(commander_id)
        if body is None:
            bodies = service.store.bodies(commander_id)
            body = bodies[-1] if bodies else None
        return body
    except Exception as err:  # noqa: BLE001 — the stored pane target still applies
        log.warning("scheduler: commander %s unreadable: %s", commander_id, err)
        return None


#: Set (never stored) on an action whose commander's body is in another workspace.
_WORKSPACE_MISMATCH = "_commander_workspace_mismatch"


def _same_workspace(a: str, b: str) -> bool:
    from . import agent_messaging

    return bool(a) and agent_messaging._normalize_workspace(a) == agent_messaging._normalize_workspace(b)


def commander_target(action: dict[str, Any]) -> dict[str, Any]:
    """The action aimed at its commander's body by pane id; an action without a
    commander, or whose commander has no body, comes back unchanged. A body in
    another workspace than the job's is never sent to: the action comes back
    marked, for the run to be skipped. Blocking."""
    commander_id = action.get("commander_id")
    if not commander_id:
        return action
    body = _commander_body(commander_id)
    if body is None or not body.pane_id:
        return action
    if not _same_workspace(str(body.workspace or ""), str(action.get("workspace") or "")):
        return {**action, _WORKSPACE_MISMATCH: True}
    out = {k: v for k, v in action.items() if k not in ("pane_id", "pane_name")}
    out["pane_id"] = body.pane_id
    return out


def commander_in_workspace(commander_id: str, workspace: str) -> bool:
    """Does the commander list ``workspace`` among its workspaces? Blocking."""
    from . import commander_service

    try:
        commander = commander_service.current().store.get(commander_id)
    except Exception:  # noqa: BLE001 — unknown or unreadable: not provably the caller's
        return False
    return any(_same_workspace(str(w), workspace) for w in commander.workspaces or [])


def _aims_at(action: dict[str, Any], pane: Any) -> bool:
    if action.get("kind") != "message" or action.get("commander_id"):
        return False
    from . import agent_messaging

    if action.get("pane_id"):
        live = agent_messaging.current(action["pane_id"])
        return action["pane_id"] == pane.pane_id or (live is not None and live.pane_id == pane.pane_id)
    return bool(action.get("pane_name")) and action.get("pane_name") == pane.name \
        and str(action.get("workspace") or "").rstrip("/") == str(pane.workspace_path or "").rstrip("/")


class CommanderJobs:
    """The commander_service Migrator for scheduler jobs. Its callbacks run on a
    worker thread and write the store directly; ``changed`` tells the windows."""

    def __init__(self, store: SchedulerStore, changed: Callable[[], None], clock: Callable[[], float]) -> None:
        self.store = store
        self._changed = changed
        self._clock = clock

    @staticmethod
    def _pane(pane_id: str) -> Any:
        from . import agent_messaging

        pane = agent_messaging.current(pane_id)
        if pane is None:
            pane = type("Pane", (), {"pane_id": pane_id, "name": "", "workspace_path": ""})()
        return pane

    def count(self, pane_id: str) -> int:
        """How many jobs ``upgrade`` would move, changing nothing."""
        pane = self._pane(pane_id)
        return sum(1 for job in self.store._list_jobs()
                   if not is_system(job.get("owner")) and _aims_at(job.get("action") or {}, pane))

    def upgrade(self, commander_id: str, pane_id: str) -> list[tuple[str, dict[str, Any]]]:
        """Jobs aimed at ``pane_id`` (by id or by name) now go to the commander."""
        pane = self._pane(pane_id)
        moved: list[tuple[str, dict[str, Any]]] = []
        for job in self.store._list_jobs():
            action = job.get("action") or {}
            if is_system(job.get("owner")) or not _aims_at(action, pane):
                continue
            if self.store._set_action(job["id"], {**action, "commander_id": commander_id}):
                moved.append((job["id"], dict(action)))
        if moved:
            log.info("scheduler: %d job(s) of pane %s now go to commander %s", len(moved), pane_id, commander_id)
            self._changed()
        return moved

    def restore(self, commander_id: str, job_id: str, before: dict[str, Any], pane_id: str) -> None:
        """The job's original action, onto the body's current pane id. A job
        whose target was changed meanwhile is left as it is now."""
        job = self.store._get_job(job_id)
        if job is None or (job.get("action") or {}).get("commander_id") != commander_id:
            return
        action = dict(before)
        if action.get("pane_id") and pane_id:
            action["pane_id"] = pane_id
        self.store._set_action(job_id, action)
        state = dict(job.get("state") or {})
        if state.pop(_COMMANDER_PAUSED, None):
            self._resume(job, state)
        self._changed()

    def set_paused(self, commander_id: str, paused: bool) -> None:
        """Archived: its enabled jobs are disabled, never deleted; resumed: only
        those come back."""
        changed = False
        now_ms = int(self._clock() * 1000)
        for job in self.store._list_jobs():
            if (job.get("action") or {}).get("commander_id") != commander_id:
                continue
            state = dict(job.get("state") or {})
            if paused and job["enabled"]:
                state[_COMMANDER_PAUSED] = True
                changed |= self.store._set_enabled(job["id"], False, state, now_ms, None, None)
            elif not paused and state.pop(_COMMANDER_PAUSED, None):
                self._resume(job, state)
                changed = True
        if changed:
            self._changed()

    def _resume(self, job: dict[str, Any], state: dict[str, Any]) -> None:
        now_ms = int(self._clock() * 1000)
        state["next_run_at"] = next_run_after(job["schedule"], now_ms)
        self.store._set_enabled(job["id"], True, state, now_ms, None, None)

    def summaries(self, commander_id: str) -> list[dict[str, Any]]:
        return [{"kind": COMMANDER_MIGRATION_KIND, "ref_id": job["id"], "label": job["name"],
                 "target": (job.get("action") or {}).get("pane_id") or (job.get("action") or {}).get("pane_name") or "",
                 "paused": bool((job.get("state") or {}).get(_COMMANDER_PAUSED))}
                for job in self.store._list_jobs()
                if (job.get("action") or {}).get("commander_id") == commander_id]


#: Carries "scheduled by <agent>" from a job to LiveBridge.deliver; never stored.
TAINT_KEY = "_guard_taint_detail"
#: Carries "an agent's run" to LiveBridge.deliver_pipeline; never stored.
BY_AGENT_KEY = "_by_agent"
#: When (ms) the user last saved the job a due run is of: an agent's change of
#: the pipeline since then makes the run an agent's.
SAVED_AT_KEY = "_saved_at"


def _with_origin(job: dict[str, Any]) -> dict[str, Any]:
    """The job's action, marked for Navide Guard when an agent wrote it.

    Agent-authored means the owner or the last editor is an agent. A job the
    user adopted is the user's again ("make it mine" is the user vouching for
    it); a job saved before owners were recorded counts as the user's.
    """
    action = job["action"]
    who = next((w for w in (job.get("updated_by"), job.get("owner")) if w and is_agent(w)), None)
    if who is None:
        return action
    name = who.get("pane_name") or who.get("pane_id") or who.get("kind")
    return {**action, TAINT_KEY: f"scheduled by {name}"}


def _qualified(action: dict[str, Any]) -> str:
    """``<workspace path>/<pane name>`` — the qualified form cli_send resolves."""
    return f"{str(action['workspace']).rstrip('/')}/{action['pane_name']}"


def _recorded_session(workspace: str, pane_id: str) -> str:
    """The session the workspace's own record of ``pane_id`` holds, else "".

    Looked up by that exact id only (a closed pane's record counts: closing parks
    a conversation, it does not end it); never by a pane name."""
    from . import app

    project = app.project_store.peek(workspace)
    for record in reversed(project.panes if project else []):
        if record.pane_id == pane_id and record.origin != "pipeline":
            return (record.session_id or "").strip()
    return ""


def _sole_live_pane(workspace: str, session_id: str, *, skip_ended: bool) -> str:
    """The one open pane of ``workspace`` running ``session_id``, else "" (none, or more
    than one: then which of them the job meant is not known). ``skip_ended`` leaves out a
    pane whose CLI ended: only for a target the send can open itself. With no window
    holding the target, leaving it out would read as target_gone and stop the job."""
    from . import agent_messaging, app

    project = app.project_store.peek(workspace)
    live: set[str] = set()
    for record in project.panes if project else []:
        if (record.session_id or "").strip() != session_id or record.spawn_status == "removed":
            continue
        entry = agent_messaging.current(record.pane_id)
        if entry is None or not entry.realized or entry.offline:
            continue
        if not (skip_ended and entry.display_status in ("exited", "error")):
            live.add(entry.pane_id)
    return next(iter(live)) if len(live) == 1 else ""


def _may_run_late(job: dict[str, Any]) -> bool:
    """A once job has no next run to leave a missed one to."""
    return job["schedule"]["kind"] == "once" and job["policy"].get("catch_up") != "skip"


def outcome_of_send(answer: dict[str, Any]) -> dict[str, Any]:
    """Map a cli_send answer to a run outcome {status, reason?, detail?, msg_key?}."""
    if not answer.get("ok"):
        code = str(answer.get("error_code") or "")
        detail = str(answer.get("error") or "send refused")
        if code == "target-offline":
            return {"status": "skipped", "reason": SKIP_NO_WINDOW, "wake_code": "no-window", "detail": detail}
        if code == "unknown-pane-id":
            # Never fall back to another pane of the same name.
            return {"status": "skipped", "reason": SKIP_TARGET_GONE, "detail": detail}
        return {"status": "error", "reason": code or None, "detail": detail}
    msg_key = answer.get("msg_key")
    status = answer.get("status")
    if status in ("failed", "rejected"):
        return {
            "status": "error", "reason": status,
            "detail": str(answer.get("reason") or status), "msg_key": msg_key,
        }
    if status == "queued":
        hold = (answer.get("hold") or {}).get("key") or "pending"
        return {"status": "ok", "detail": f"queued ({hold})", "msg_key": msg_key}
    if status == "unconfirmed":
        # The text and its Enter went out, but nothing confirmed the CLI took
        # it. Not a run that happened: an error the owner sees, and a warning.
        log.warning("scheduler: delivery %s unconfirmed — the target may not have taken it", msg_key)
        return {
            "status": "error", "reason": "unconfirmed", "msg_key": msg_key,
            "detail": "delivery unconfirmed: sent, but the target was not seen taking it — "
            "check the pane before resending",
        }
    return {"status": "ok", "detail": str(status or "sent"), "msg_key": msg_key}


# ── the service ─────────────────────────────────────────────────────────────


Notify = Callable[[list[dict[str, Any]]], Awaitable[None]]


async def _broadcast_jobs(jobs: list[dict[str, Any]], exclude: Any = None) -> None:
    from . import app
    from .ipc import make_event

    await app.broadcast(make_event("scheduler.changed", {"jobs": jobs}), exclude=exclude)


async def _broadcast_trashed(job: dict[str, Any]) -> None:
    from . import app
    from .ipc import make_event

    await app.broadcast_main_windows(make_event(TRASHED_EVENT, {"id": job["id"], "name": job.get("name") or ""}))


class SchedulerService:
    def __init__(
        self,
        store: SchedulerStore,
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        bridge: Any = None,
        notify: Notify | None = None,
    ) -> None:
        self.store = store
        self.clock = clock
        self._sleep = sleep
        self.bridge = bridge or LiveBridge()
        self._notify = notify or _broadcast_jobs
        self._wake = asyncio.Event()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._catch_up_task: asyncio.Task | None = None
        self._catch_up_pending: set[str] = set()
        self._runs: dict[str, tuple[asyncio.Task, bool]] = {}
        self._ticking = False
        self._settings: dict[str, int | None] | None = None
        self._drain_task: asyncio.Task | None = None
        self._level_unsubscribe: Callable[[], None] | None = None

    def now_ms(self) -> int:
        return int(self.clock() * 1000)

    def wake(self) -> None:
        self._wake.set()

    # ── lifecycle ────────────────────────────────────────────────────────

    async def start(self) -> None:
        """Clear leftovers of the previous run, plan catch-up, start the loop."""
        now = self.now_ms()
        overdue: list[dict[str, Any]] = []
        async with self._lock:
            for job in await self.store.list_jobs():
                state = job["state"]
                if state.get("running_at") is not None:
                    # Interrupted by the restart: cleared, and not caught up
                    # this round.
                    state["running_at"] = None
                    await self._record_skip(job, now, SKIP_INTERRUPTED, "backend restarted mid-run")
                    continue
                if state.get("next_run_at") is None:
                    state["next_run_at"] = next_run_after(job["schedule"], now)
                    await self.store.set_state(job["id"], state)
                    continue
                if job["enabled"] and state["next_run_at"] <= now:
                    if job["policy"].get("catch_up") == "skip":
                        await self._record_skip(job, now, SKIP_MISSED, "missed while Navide was closed")
                    else:
                        overdue.append(job)
        overdue.sort(key=lambda j: j["state"]["next_run_at"])
        if overdue:
            self._catch_up_pending = {job["id"] for job in overdue}
            self._catch_up_task = asyncio.create_task(self._catch_up([j["id"] for j in overdue]))
        self._task = asyncio.create_task(self._run())
        self._register_commander_hooks()
        # A level change only wakes the loop; tick starts the replay.
        self._level_unsubscribe = resource_monitor.add_listener(lambda *_args: self.wake())

    def _register_commander_hooks(self) -> None:
        from . import commander_service

        loop = asyncio.get_running_loop()

        def changed() -> None:
            if not loop.is_closed():
                loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._changed()))

        self._commander_jobs = CommanderJobs(self.store, changed, self.clock)
        commander_service.register_migrator(commander_service.Migrator(
            kind=COMMANDER_MIGRATION_KIND, upgrade=self._commander_jobs.upgrade,
            restore=self._commander_jobs.restore, set_paused=self._commander_jobs.set_paused,
            count=self._commander_jobs.count))
        commander_service.register_binding_summary(self._commander_jobs.summaries)

    def _unregister_commander_hooks(self) -> None:
        from . import commander_service

        jobs = getattr(self, "_commander_jobs", None)
        if jobs is not None:
            commander_service.unregister_migrator(COMMANDER_MIGRATION_KIND)
            commander_service.unregister_binding_summary(jobs.summaries)
            self._commander_jobs = None

    async def close(self) -> None:
        self._unregister_commander_hooks()
        if self._level_unsubscribe is not None:
            self._level_unsubscribe()
            self._level_unsubscribe = None
        tasks = [t for t in (self._task, self._catch_up_task, self._drain_task) if t is not None]
        tasks += [task for task, _manual in self._runs.values()]
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._task = self._catch_up_task = self._drain_task = None
        self._runs.clear()

    async def _run(self) -> None:
        while True:
            self._wake.clear()
            try:
                delay = await self.tick()
            except Exception as err:  # noqa: BLE001 — the loop must survive anything
                log.warning("scheduler tick failed: %s", err)
                delay = MAX_SLEEP_S
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass

    async def _catch_up(self, job_ids: list[str]) -> None:
        """Run missed jobs once each, strictly in sequence, burst then spaced."""
        waited = 0.0
        while not self.bridge.has_window() and waited < CATCH_UP_WINDOW_WAIT_S:
            await self._sleep(MIN_SLEEP_S)
            waited += MIN_SLEEP_S
        if waited:
            await self._sleep(CATCH_UP_SETTLE_S)
        try:
            for index, job_id in enumerate(job_ids):
                if index >= CATCH_UP_BURST:
                    await self._sleep(CATCH_UP_SPACING_S)
                self._catch_up_pending.discard(job_id)
                job = await self.store.get_job(job_id)
                if job is None or not job["enabled"] or job["state"].get("running_at") is not None:
                    continue
                task = await self._fire(job, self.now_ms())
                if task is not None:
                    await asyncio.wait({task}, timeout=CATCH_UP_WAIT_S)
        finally:
            self._catch_up_pending.clear()
            self.wake()

    # ── engine ───────────────────────────────────────────────────────────

    async def tick(self) -> float:
        """Fire every due job; return how long to sleep before the next tick."""
        if self._ticking:
            return MAX_SLEEP_S
        self._ticking = True
        try:
            now = self.now_ms()
            nearest: int | None = None
            deferred = False

            def consider(at: int) -> None:
                nonlocal nearest
                nearest = at if nearest is None else min(nearest, at)

            for job in await self.store.list_jobs():
                if await self._sweep_job(job, now):
                    continue
                state = job["state"]
                running_at = state.get("running_at")
                if running_at is not None:
                    deadline = running_at + int(job["policy"].get("timeout_s", 1800)) * 1000
                    if now >= deadline:
                        await self._fail_stuck(job["id"], now)
                    else:
                        consider(deadline)
                    continue
                if not job["enabled"] or job["id"] in self._catch_up_pending:
                    continue
                if state.get("deferred_at") is not None:
                    # Held for the replay, which runs these in deferral order.
                    deferred = True
                    continue
                backoff = state.get("backoff_until")
                if backoff is not None and now < backoff:
                    consider(backoff)
                    continue
                due = state.get("next_run_at")
                if due is None:
                    continue
                if now < due:
                    consider(due)
                    continue
                await self._fire(job, now)
            if deferred and not self._deferring() and (self._drain_task is None or self._drain_task.done()):
                self._drain_task = asyncio.create_task(self._drain_deferred())
            if nearest is None:
                return MAX_SLEEP_S
            return max(MIN_SLEEP_S, min(MAX_SLEEP_S, (nearest - now) / 1000))
        finally:
            self._ticking = False

    async def _sweep_job(self, job: dict[str, Any], now: int) -> bool:
        """End a job whose schedule.until passed, or delete an agent's finished
        once job; True if either happened."""
        if job["state"].get("running_at") is not None:
            return False
        until = job["schedule"].get("until_ms")
        if job["enabled"] and until is not None and now >= int(until):
            async with self._lock:
                fresh = await self.store.get_job(job["id"])
                if fresh is None or not fresh["enabled"] or fresh["state"].get("running_at"):
                    return True
                state = fresh["state"]
                state["last_status"] = "skipped"
                state["last_skip_reason"] = SKIP_ENDED
                state["disabled_reason"] = SKIP_ENDED
                await self.store.set_enabled(job["id"], False, state, now)
                await self.store.append_run(job["id"], {
                    "started_at": now, "ended_at": now, "status": "skipped",
                    "reason": SKIP_ENDED, "detail": f"its end, {until_iso(int(until))}, has passed",
                })
            await self._changed()
            return True
        if not is_agent(job.get("owner")):
            return False
        if (
            not job["enabled"] and job["schedule"]["kind"] == "once"
            and now - int(job["updated_at"]) >= AGENT_ONCE_KEEP_MS
        ):
            async with self._lock:
                await self.store.delete_job(job["id"])
            await self._changed()
            return True
        return False

    async def _resolve_queued(self, job: dict[str, Any]) -> None:
        """A run whose message was handed over but still waiting is recorded "ok"
        with detail "queued (...)". Once that message settles, the same run says
        how it ended, and one that then failed or was rejected becomes an error."""
        key = job["state"].get("last_msg_key")
        outcome_of = getattr(self.bridge, "message_outcome", None)
        if not key or outcome_of is None or self.bridge.still_queued(key):
            return
        outcome = outcome_of(key)
        status = (outcome or {}).get("status")
        if status in ("failed", "rejected"):
            await self.store.resolve_queued_run(
                job["id"], "error", status, f"then {status}: {(outcome or {}).get('reason') or status}"
            )
        elif status == "unconfirmed":
            log.warning("scheduler: queued delivery %s ended unconfirmed", key)
            await self.store.resolve_queued_run(
                job["id"], "error", status, "then unconfirmed: the target was not seen taking it"
            )
        elif outcome is None:
            await self.store.resolve_queued_run(job["id"], "ok", None, "outcome no longer tracked")
        elif status != "queued":
            await self.store.resolve_queued_run(job["id"], "ok", None, f"then {status}")

    async def _gate(self, job: dict[str, Any], now: int) -> str | None:
        # A pipeline start with no window is a failed run that says so
        # (deliver_pipeline), not a skipped slot.
        if job["action"].get("kind") != "pipeline_start" and not self.bridge.has_window():
            return SKIP_NO_WINDOW
        await self._resolve_queued(job)
        if self.bridge.still_queued(job["state"].get("last_msg_key")):
            return SKIP_BUSY
        settings = await self.settings()
        cap = job["policy"].get("max_runs_per_day", settings["max_runs_per_day"])
        if is_agent(job.get("owner")):
            cap = _lowest(cap, settings["agent_max_runs_per_day"])
        if cap is not None:
            used = await self.store.count_dispatched_since(job["id"], _day_start_ms(job["schedule"], now))
            if used >= int(cap):
                return SKIP_BUDGET
        if await self.bridge.budget_limited(job["action"]):
            return SKIP_BUDGET
        return None

    async def _runaway_starts(self, job: dict[str, Any], now: int) -> int | None:
        """The job's starts in the window when they make it a runaway, else None.
        Starts before the user lifted a hold (release_hold) no longer count."""
        since = max(now - RUNAWAY_WINDOW_MS, int(job["state"].get("runaway_released_at") or -1) + 1)
        used = await self.store.count_dispatched_since(job["id"], since)
        return used if used >= runaway_bound(job["schedule"]) else None

    async def _hold_runaway(self, job_id: str, now: int, used: int) -> None:
        """Hold one runaway job and tell its owner; no other job is touched."""
        async with self._lock:
            job = await self.store.get_job(job_id)
            if job is None or job["state"].get("running_at") is not None:
                return
            state = job["state"]
            state["backoff_until"] = now + RUNAWAY_BACKOFF_MS
            state["last_status"] = "skipped"
            state["last_skip_reason"] = SKIP_RUNAWAY
            await self.store.set_state(job_id, state)
            await self.store.append_run(job_id, {
                "started_at": now, "ended_at": now, "status": "skipped", "reason": SKIP_RUNAWAY,
                "detail": f"started {used} times in {RUNAWAY_WINDOW_MS // 60_000} minutes",
            })
        await self._changed()
        notify = getattr(self.bridge, "notify_runaway", None)
        if notify is not None:
            try:
                await notify(job, used)
            except Exception as err:  # noqa: BLE001 — the job is held either way
                log.warning("scheduler: runaway notice failed: %s", err)

    async def settings(self) -> dict[str, int | None]:
        """The user's run caps (Settings → Scheduler), read once and cached."""
        if self._settings is None:
            self._settings = normalize_settings(await self.store.get_settings())
        return dict(self._settings)

    async def set_settings(self, raw: Any) -> dict[str, Any]:
        """Change the user's run caps. Raises :class:`JobInvalid` for a bad value."""
        settings = normalize_settings(raw, await self.settings())
        await self.store.set_settings(settings, self.now_ms())
        self._settings = settings
        self.wake()
        await self._changed()
        return {"ok": True, "settings": dict(settings)}

    async def _note_creation(self, actor: dict[str, Any], now: int) -> int | None:
        """Record that ``actor`` created a job. Returns its creations in the
        window when this one makes a burst nobody was told of yet, else None."""
        record = await self.store.get_creations()
        key = _creator_key(owner_of(actor))
        since = now - AGENT_CREATE_BURST_WINDOW_MS
        times = {
            who: [at for at in stamps if at > since]
            for who, stamps in (record.get("creations") or {}).items()
        }
        times[key] = [*times.get(key, []), now]
        notices = [
            n for n in record.get("notices") or [] if n.get("at", 0) > now - AGENT_BURST_NOTICE_KEEP_MS
        ]
        count = len(times[key])
        told = any(n.get("key") == key and n.get("at", 0) > since for n in notices)
        burst = count > AGENT_CREATE_BURST and not told
        if burst:
            notices.append({"key": key, "owner": owner_of(actor), "count": count, "at": now})
        await self.store.set_creations(
            {"creations": {who: stamps for who, stamps in times.items() if stamps}, "notices": notices}, now
        )
        return count if burst else None

    def _deferring(self) -> bool:
        return defer_heavy_enabled() and resource_monitor.current_level() == resource_monitor.CRITICAL

    async def _defer(self, job: dict[str, Any], now: int) -> None:
        """Hold a heavy job's slot: next_run_at stays, deferred_at marks it for
        the replay. A slot already deferred keeps its place and its one row."""
        async with self._lock:
            fresh = await self.store.get_job(job["id"])
            if fresh is None or fresh["state"].get("running_at") is not None:
                return
            state = fresh["state"]
            if state.get("deferred_at") is not None:
                return
            state["deferred_at"] = now
            state["last_status"] = "skipped"
            state["last_skip_reason"] = SKIP_DEFERRED_RESOURCE
            await self.store.set_state(job["id"], state)
            await self.store.append_run(job["id"], {
                "started_at": now, "ended_at": now, "status": "skipped",
                "reason": SKIP_DEFERRED_RESOURCE,
                "detail": "memory is critical; runs once it recovers",
            })
        await self._changed()

    async def _drain_deferred(self) -> None:
        """Run the deferred jobs one at a time, oldest deferral first. A level
        that turns critical again stops the replay; the rest keep their place."""
        try:
            jobs = [j for j in await self.store.list_jobs() if j["state"].get("deferred_at") is not None]
            jobs.sort(key=lambda j: j["state"]["deferred_at"])
            for job in jobs:
                if self._deferring():
                    return
                fresh = await self.store.get_job(job["id"])
                if fresh is None or fresh["state"].get("deferred_at") is None:
                    continue
                held = fresh["state"]["deferred_at"]
                if fresh["enabled"] and fresh["state"].get("running_at") is None:
                    # Starting or skipping the slot clears deferred_at itself.
                    task = await self._fire(fresh, self.now_ms())
                    if task is not None:
                        await asyncio.shield(task)
                async with self._lock:
                    # Disabled, removed from the slot by an edit, or never started.
                    left = await self.store.get_job(job["id"])
                    if left is not None and left["state"].get("deferred_at") == held:
                        left["state"]["deferred_at"] = None
                        await self.store.set_state(job["id"], left["state"])
        finally:
            self.wake()

    async def _fire(self, job: dict[str, Any], now: int) -> asyncio.Task | None:
        if is_heavy(job) and self._deferring():
            await self._defer(job, now)
            return None
        reason = await self._gate(job, now)
        # Still due: every tick asks again until a window is back or the CLI has quota.
        if _may_run_late(job) and (reason == SKIP_NO_WINDOW or (
                reason == SKIP_BUDGET and await self.bridge.budget_limited(job["action"]))):
            return None
        if reason is not None:
            async with self._lock:
                fresh = await self.store.get_job(job["id"])
                if fresh is not None and fresh["state"].get("running_at") is None:
                    await self._record_skip(fresh, now, reason, None)
            await self._changed()
            return None
        used = await self._runaway_starts(job, now)
        if used is not None:
            await self._hold_runaway(job["id"], now, used)
            return None
        return await self._start(job["id"], manual=False, by_agent=saved_by_agent(job))

    async def _start(self, job_id: str, *, manual: bool, by_agent: bool, asked_at: int = 0) -> asyncio.Task | None:
        """Start a run. ``asked_at``: when (ms) the user was asked for one an agent wanted now."""
        async with self._lock:
            job = await self.store.get_job(job_id)
            if job is None or job["state"].get("running_at") is not None:
                return None
            started = self.now_ms()
            # A scheduled start comes from a listing read before this lock; a
            # run that finished meanwhile moved next_run_at past now, or, for a
            # once job, disabled it and cleared next_run_at.
            due = job["state"].get("next_run_at")
            if not manual and (not job["enabled"] or due is None or due > started):
                return None
            job["state"]["running_at"] = started
            if not manual:
                job["state"]["deferred_at"] = None
            # Written before anything is dispatched: this is the reentry lock.
            await self.store.set_state(job_id, job["state"])
            task = asyncio.create_task(self._execute(job, started, manual, by_agent, asked_at))
            self._runs[job_id] = (task, manual)
            plugin_host_events.on_schedule_fired(job, manual)
        await self._changed()
        return task

    async def _execute(self, job: dict[str, Any], started: int, manual: bool, by_agent: bool, asked_at: int = 0) -> None:
        try:
            if job["action"].get("kind") == "evolve":
                outcome = await self.bridge.deliver_evolve(job["action"], manual)
            elif job["action"].get("kind") == "ship_digest":
                outcome = await self.bridge.deliver_ship_digest(job["action"], manual)
            elif job["action"].get("kind") == "pipeline_start":
                agreed = asked_at if manual else saved_at(job)
                whose = {BY_AGENT_KEY: True} if by_agent else {SAVED_AT_KEY: agreed} if agreed else {}
                outcome = await self.bridge.deliver_pipeline({**_with_origin(job), **whose})
            else:
                action, due = _with_origin(job), int(job["state"].get("next_run_at") or started)
                held = not manual and _may_run_late(job) and started - due > MAX_SLEEP_S * 1000
                outcome = await self.bridge.deliver(self._late(action, due) if held else action)
                if not manual:
                    outcome = await self._retry_wake(job, started, outcome)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 — a failed run is an error row
            outcome = {"status": "error", "detail": str(err) or type(err).__name__}
        await self._finish(job["id"], started, outcome, manual)

    async def _retry_wake(self, job: dict[str, Any], started: int, outcome: dict[str, Any]) -> dict[str, Any]:
        """Try again, within the same run, a pane that could not be woken for a
        reason that may pass. Only then: nothing was sent to it yet, so the
        message never goes out twice."""
        due = int(job["state"].get("next_run_at") or started)
        codes = WAKE_RETRY_CODES | {"no-window"} if _may_run_late(job) else WAKE_RETRY_CODES
        tries = 0
        for after in WAKE_RETRY_AT_S:
            if outcome.get("wake_code") not in codes or after >= job["policy"].get("timeout_s", 1800):
                break
            await self._sleep(max(0.0, after - (self.now_ms() - started) / 1000))
            fresh = await self.store.get_job(job["id"])
            if (fresh is None or not fresh["enabled"] or fresh["schedule"] != job["schedule"]
                    or fresh["action"].get("kind") != job["action"].get("kind")):
                return outcome  # removed, stopped or changed into another run meanwhile
            outcome = await self.bridge.deliver(self._late(_with_origin(fresh), due))
            tries += 1
        return {**outcome, "wake_tries": tries} if outcome.get("wake_code") and tries else outcome

    def _late(self, action: dict[str, Any], due: int) -> dict[str, Any]:
        """The message of a run sent after its time, saying so."""
        if action["text"].lstrip().startswith(("/", "!")):  # a command takes no more text
            return action
        late = max(1, round((self.now_ms() - due) / 60_000))
        return {**action, "text": f"{action['text']}\n\n[Navide scheduler] This run was due at "
                f"{until_iso(due)} and is {late} min late. Check whether it was already done first."}

    async def _finish(
        self, job_id: str, started: int, outcome: dict[str, Any], manual: bool
    ) -> None:
        disabled = None
        known = ((await self.store.get_job(job_id) or {}).get("state") or {}).get("last_error_about")
        try:
            disabled = await self._settle(job_id, started, outcome, manual)
        finally:
            entry = self._runs.get(job_id)
            if entry is not None and entry[0] is asyncio.current_task():
                self._runs.pop(job_id, None)
        await self._changed()
        if disabled is not None:
            try:
                await self.bridge.notify_disabled(disabled)
            except Exception as err:  # noqa: BLE001 — the job is disabled either way
                log.warning("scheduler: disabled-job notice failed: %s", err)
        elif outcome.get("about") and outcome["about"] != known:  # not again at every run
            job = await self.store.get_job(job_id)
            notify = getattr(self.bridge, "notify_not_started", None)
            if job is not None and notify is not None:
                try:
                    await notify(job, outcome["about"])
                except Exception as err:  # noqa: BLE001 — the run is recorded either way
                    log.warning("scheduler: not-started notice failed: %s", err)
        elif outcome.get("status") == "skipped" and (outcome.get("reason") == SKIP_TARGET_GONE or outcome.get("wake_tries")):
            # Not silently: the run that missed its target is told at once, not
            # only once the job stops after TARGET_GONE_DISABLE_AFTER of them.
            job = await self.store.get_job(job_id)
            notify = getattr(self.bridge, "notify_not_sent", None)
            if job is not None and notify is not None:
                try:
                    await notify(job, outcome)
                except Exception as err:  # noqa: BLE001 — the run is recorded either way
                    log.warning("scheduler: not-sent notice failed: %s", err)

    async def _settle(
        self, job_id: str, started: int, outcome: dict[str, Any], manual: bool
    ) -> dict[str, Any] | None:
        """Record a finished run. Returns the job when this run disabled it
        because its target stayed gone — the caller notifies, outside the lock."""
        async with self._lock:
            job = await self.store.get_job(job_id)
            if job is None or job["state"].get("running_at") != started:
                return None  # removed, or already settled by the stuck sweep
            now = self.now_ms()
            state = job["state"]
            status = outcome["status"]
            state["running_at"] = None
            state["last_run_at"] = started
            state["last_duration_ms"] = max(0, now - started)
            state["last_status"] = status
            state["last_skip_reason"] = outcome.get("reason") if status == "skipped" else None
            if outcome.get("msg_key"):
                state["last_msg_key"] = outcome["msg_key"]
            if status == "ok":
                state["consecutive_errors"] = 0
                state["backoff_until"] = None
                state["last_error"] = None
                state["last_error_code"] = None
                state["last_error_about"] = None
            elif status == "error":
                errors = int(state.get("consecutive_errors") or 0) + 1
                state["consecutive_errors"] = errors
                state["backoff_until"] = now + BACKOFF_S[min(errors, len(BACKOFF_S)) - 1] * 1000
                state["last_error"] = outcome.get("detail") or outcome.get("reason") or "error"
                state["last_error_code"] = outcome.get("reason") or None
                state["last_error_about"] = outcome.get("about")
            if status == "skipped" and outcome.get("reason") == SKIP_TARGET_GONE:
                state["consecutive_target_gone"] = int(state.get("consecutive_target_gone") or 0) + 1
            elif status != "skipped":
                state["consecutive_target_gone"] = 0
            # Only an enabled job can be stopped by this run, so a manual run of
            # one already stopped never notifies a second time.
            gone_out = (
                job["enabled"]
                and state["consecutive_target_gone"] >= TARGET_GONE_DISABLE_AFTER
            )
            if gone_out:
                state["disabled_reason"] = SKIP_TARGET_GONE
            # Sent by hand while it waited past its time: that was the run it waited for.
            manual = manual and not (status == "ok" and _may_run_late(job) and (state.get("next_run_at") or now + 1) <= started)
            if not manual:
                state["next_run_at"] = next_run_after(job["schedule"], now)
            # A once job whose time has passed has no next run; one moved to a later time does.
            if gone_out or (not manual and state["next_run_at"] is None):
                await self.store.set_enabled(job_id, False, state, now)
            else:
                await self.store.set_state(job_id, state)
            await self.store.append_run(job_id, {
                "started_at": started, "ended_at": now, "status": status,
                "reason": outcome.get("reason"), "detail": outcome.get("detail"),
            })
            return {**job, "enabled": False, "state": state} if gone_out else None

    async def _fail_stuck(self, job_id: str, now: int) -> None:
        entry = self._runs.pop(job_id, None)
        manual = entry[1] if entry else False
        if entry is not None:
            entry[0].cancel()
        job = await self.store.get_job(job_id)
        if job is None or job["state"].get("running_at") is None:
            return
        await self._finish(
            job_id, job["state"]["running_at"],
            {"status": "error", "reason": "timeout", "detail": "run exceeded policy.timeout_s"},
            manual,
        )

    async def _record_skip(
        self, job: dict[str, Any], now: int, reason: str, detail: str | None
    ) -> None:
        """Skipped slot: advance next_run_at, leave the error count alone."""
        state = job["state"]
        state["last_status"] = "skipped"
        state["last_skip_reason"] = reason
        state["deferred_at"] = None
        state["next_run_at"] = next_run_after(job["schedule"], now)
        if job["schedule"]["kind"] == "once":
            await self.store.set_enabled(job["id"], False, state, now)
        else:
            await self.store.set_state(job["id"], state)
        await self.store.append_run(job["id"], {
            "started_at": now, "ended_at": now, "status": "skipped",
            "reason": reason, "detail": detail,
        })

    async def _target_pane(self, action: dict[str, Any]) -> str:
        resolve = getattr(self.bridge, "target_pane_id", None)
        if resolve is None:
            return str(action.get("pane_id") or "")
        try:
            return await resolve(action)
        except Exception:  # noqa: BLE001 — an unresolvable target is not this pane
            return ""

    async def note_model_quota(self, pane_id: str, model: str, resets_at: str, at_ms: int) -> list[str]:
        """``pane_id`` stopped at ``model``'s spent quota at ``at_ms``. A scheduled
        run delivered to it within MODEL_QUOTA_AFTER_RUN_MS before is recorded as
        an error for that reason, and its owner and chats are told which model ran
        out and when it resets. Each run is told once. Returns the jobs told."""
        if not pane_id or not model:
            return []
        detail = f"the {model} quota is used up" + (f"; it resets at {resets_at}" if resets_at else "")
        told: list[dict[str, Any]] = []
        async with self._lock:
            for job in await self.store.list_jobs():
                state = job["state"]
                started = state.get("last_run_at")
                if (state.get("last_status") != "ok"
                        or not isinstance(started, int) or not started <= at_ms <= started + MODEL_QUOTA_AFTER_RUN_MS
                        or state.get("model_quota_run") == started):
                    continue
                action = job.get("action") or {}
                if action.get("kind") != "message" or await self._target_pane(action) != pane_id:
                    continue
                # Recorded and told, but the schedule keeps its pace: no error
                # count, no backoff — by the next slot the model may have reset,
                # or the pane may run another one.
                state["last_status"] = "error"
                state["last_error"] = detail
                state["last_error_code"] = MODEL_QUOTA
                state["last_error_about"] = None
                state["model_quota_run"] = started
                await self.store.set_state(job["id"], state)
                await self.store.fail_run(job["id"], started, MODEL_QUOTA, detail)
                told.append(job)
        if not told:
            return []
        await self._changed()
        notify = getattr(self.bridge, "notify_not_sent", None)
        for job in told:
            if notify is None:
                break
            try:
                await notify(job, {"status": "error", "reason": MODEL_QUOTA, "detail": detail,
                                   "model": model, "resets_at": resets_at})
            except Exception as err:  # noqa: BLE001 — the run is recorded either way
                log.warning("scheduler: model quota notice failed: %s", err)
        return [job["id"] for job in told]

    async def _changed(self) -> None:
        try:
            await self._notify([view(job) for job in await self.store.list_jobs()])
        except Exception as err:  # noqa: BLE001 — a notify failure must not stop a run
            log.warning("scheduler.changed broadcast failed: %s", err)

    # ── API shared by the WS handlers and the MCP tools ──────────────────

    async def list(self) -> dict[str, Any]:
        jobs = [view(job) for job in await self.store.list_jobs()]
        now = self.now_ms()
        settings = await self.settings()
        limits = {
            "max_runs_per_day": settings["max_runs_per_day"],
            "agent_enabled": sum(1 for j in jobs if j["enabled"] and is_agent(j["owner"])),
            "agent_min_every_ms": settings["agent_min_every_ms"],
            "max_every_ms": settings["max_every_ms"],
            "agent_max_runs_per_day": settings["agent_max_runs_per_day"],
            "agent_once_keep_ms": AGENT_ONCE_KEEP_MS,
            "agent_create_burst": AGENT_CREATE_BURST,
            "agent_create_burst_window_ms": AGENT_CREATE_BURST_WINDOW_MS,
            # Agents that created jobs in a burst lately: {owner, count, at}.
            "agent_create_bursts": [
                {"owner": n["owner"], "count": n["count"], "at": n["at"]}
                for n in (await self.store.get_creations()).get("notices") or []
                if n.get("at", 0) > now - AGENT_BURST_NOTICE_KEEP_MS
            ],
        }
        return {"ok": True, "jobs": jobs, "now": now, "limits": limits}

    async def upsert(self, raw: Any, actor: dict[str, Any] = USER, *,
                     author: dict[str, Any] | None = None) -> dict[str, Any]:
        """Create or update a job on behalf of ``actor``. ``author``: whose the
        definition is when it is put back as it was, not the actor's.

        Raises :class:`JobInvalid` for a bad definition; a job ``actor`` may not
        change answers ``{ok: false, code: SCHEDULER_NOT_OWNER}``.
        """
        job_id = raw.get("id") if isinstance(raw, dict) else None
        async with self._lock:
            existing = None
            if job_id:
                if not isinstance(job_id, str):
                    raise JobInvalid("id must be a string")
                existing = await self.store.get_job(job_id)
                if existing is None:
                    raise JobInvalid(f'unknown job id "{job_id}"')
                if not may_change(actor, existing):
                    return _not_owner(existing)
            now = self.now_ms()
            job = normalize_job(raw, existing, now)
            refusal = await _commander_scope(actor, job["action"], existing)
            if refusal is not None:
                return refusal
            # Checked when saved, so a misspelt pipeline is refused now rather
            # than failing at its first run; an action saved unchanged is not
            # checked again (the pipeline may have been deleted since).
            if job["action"].get("kind") == "pipeline_start" and (
                existing is None or job["action"] != existing["action"]
            ):
                _, problem = resolve_pipeline(self.bridge.pipelines(), job["action"])
                if problem:
                    raise JobInvalid(problem, code="pipeline_not_found")
            if job["action"].get("kind") == "evolve" and not is_system(actor):
                raise JobInvalid(
                    'action.kind "evolve" is kept by Navide; turn self-evolution on '
                    "from the workspace instead"
                )
            if job["action"].get("kind") == "ship_digest" and not is_system(actor):
                raise JobInvalid(
                    'action.kind "ship_digest" is kept by Navide; turn the daily digest on '
                    "from the workspace's Shipped Log instead"
                )
            job["owner"] = existing["owner"] if existing else owner_of(actor)
            # "instructed": the user told the agent to; for_user in what is kept.
            job["updated_by"] = author or _edited_by({**actor, "for_user": True} if actor.get("instructed") else actor, now)
            settings = await self.settings()
            # An unchanged schedule is not re-checked: lowering the setting
            # must not stop a rename of a job saved under the old one.
            if existing is None or job["schedule"] != existing["schedule"]:
                too_long = _every_too_long(job, settings["max_every_ms"])
                if too_long is not None:
                    raise JobInvalid(too_long)
            if is_agent(actor):
                refusal = _agent_definition_limit(job, settings)
                if refusal is not None:
                    return refusal
            await self.store.put_job(job)
            burst = await self._note_creation(actor, now) if existing is None and is_agent(actor) else None
        self.wake()
        if burst is not None:
            await self._changed()
            notify = getattr(self.bridge, "notify_create_burst", None)
            if notify is not None:
                try:
                    await notify(owner_of(actor), burst)
                except Exception as err:  # noqa: BLE001 — the jobs are saved either way
                    log.warning("scheduler: creation-burst notice failed: %s", err)
        answer: dict[str, Any] = {"ok": True, "job": view(job)}
        if is_agent(actor) and job["schedule"]["kind"] != "once" and job["schedule"].get("until_ms") is None:
            answer["advisory"] = UNTIL_ADVISORY
        return answer

    async def remove(self, job_id: str, actor: dict[str, Any] = USER, *, trash: bool = False) -> dict[str, Any]:
        """Delete a job. ``trash`` keeps it (with its runs) for TRASH_KEEP_MS,
        where :meth:`restore` can bring it back."""
        async with self._lock:
            job = await self.store.get_job(job_id)
            if job is None:
                return {"ok": False, "error": f'unknown job id "{job_id}"'}
            if not may_change(actor, job):
                return _not_owner(job)
            if trash:
                await self.store.trash_job(job_id, self.now_ms(), owner_of(actor))
            else:
                await self.store.delete_job(job_id)
            entry = self._runs.pop(job_id, None)
        if entry is not None:
            entry[0].cancel()
        self.wake()
        if trash:
            try:
                await _broadcast_trashed(job)
            except Exception as err:  # noqa: BLE001 — the job is in the trash either way
                log.warning("scheduler: trashed notice failed: %s", err)
        return {"ok": True}

    async def trashed(self) -> list[dict[str, Any]]:
        """Jobs deleted into the trash in the last TRASH_KEEP_MS, newest first;
        older ones are purged on the way."""
        rows = await self.store.list_trash(self.now_ms() - TRASH_KEEP_MS)
        return [{**row, "job": view(row["job"]), "restore_until": row["deleted_at"] + TRASH_KEEP_MS}
                for row in rows]

    async def restore(self, job_id: str) -> dict[str, Any]:
        """Bring a trashed job back as it was, its run history included. A
        restored job does not fire for slots that passed while it was deleted:
        its next run is recomputed, and a once job whose moment passed comes
        back disabled."""
        if not isinstance(job_id, str) or not job_id.strip():
            return {"ok": False, "error": "restore needs a job id"}
        async with self._lock:
            # Checked before anything leaves the trash: a refused restore keeps it there.
            if await self.store.get_job(job_id) is not None:
                return {"ok": False, "error": "a job with that id exists again"}
            taken = await self.store.untrash(job_id, self.now_ms() - TRASH_KEEP_MS)
            if taken is None:
                return {"ok": False, "error": "that job is not in the trash (kept for 24 hours)"}
            job, runs = taken
            now = self.now_ms()
            state = job.setdefault("state", {})
            state["running_at"] = None
            if job.get("enabled"):
                if job["schedule"].get("kind") == "once":
                    try:
                        state["next_run_at"] = _once_rearm(job["schedule"], now)
                    except JobInvalid:
                        job["enabled"] = False
                else:
                    state["next_run_at"] = next_run_after(job["schedule"], now)
            job["updated_at"] = now
            await self.store.put_job(job)
            await self.store.restore_runs(job_id, runs)
        self.wake()
        return {"ok": True, "job": view(job)}

    async def adopt(self, job_id: str) -> dict[str, Any]:
        """Make a job the user's ("make it mine"); only a window calls this."""
        async with self._lock:
            job = await self.store.get_job(job_id)
            if job is None:
                return {"ok": False, "error": f'unknown job id "{job_id}"'}
            if is_system(job.get("owner")):
                return _system_job(job)
            job["owner"] = dict(USER)
            job["updated_at"] = self.now_ms()
            job["updated_by"] = {**USER, "at": job["updated_at"]}
            await self.store.put_job(job)
        return {"ok": True, "job": view(job)}

    async def set_enabled(
        self, job_id: str, enabled: bool, actor: dict[str, Any] = USER, *, keep_author: bool = False
    ) -> dict[str, Any]:
        async with self._lock:
            job = await self.store.get_job(job_id)
            if job is None:
                return {"ok": False, "error": f'unknown job id "{job_id}"'}
            if not may_change(actor, job):
                return _not_owner(job)
            if enabled and not job["enabled"]:
                until = job["schedule"].get("until_ms")
                if until is not None and int(until) <= self.now_ms():
                    return {
                        "ok": False,
                        "error": "this job's end (schedule.until) has passed; change or clear it first",
                    }
            state = job["state"]
            if enabled and not job["enabled"]:
                # Re-enabling never fires a slot that passed while disabled.
                if job["schedule"]["kind"] == "once":
                    try:
                        state["next_run_at"] = _once_rearm(job["schedule"], self.now_ms())
                    except JobInvalid as err:
                        return {"ok": False, "error": str(err)}
                else:
                    state["next_run_at"] = next_run_after(job["schedule"], self.now_ms())
                _clear_target_gone(state)
                state["rebound_needs_enable"] = False
            await self.store.set_enabled(
                job_id, enabled, state, self.now_ms(),
                updated_by=None if keep_author else _edited_by(actor, self.now_ms()),
            )
        self.wake()
        return {"ok": True}

    async def release_hold(self, job_id: str, actor: dict[str, Any] = USER) -> dict[str, Any]:
        """Let a job held as a runaway run on its schedule again now, instead of after
        RUNAWAY_BACKOFF_MS (the chat notice's Re-enable). Nothing is started here."""
        async with self._lock:
            job = await self.store.get_job(job_id)
            if job is None:
                return {"ok": False, "error": f'unknown job id "{job_id}"'}
            if not may_change(actor, job):
                return _not_owner(job)
            state = job["state"]
            if state.get("last_skip_reason") != SKIP_RUNAWAY or state.get("backoff_until") is None:
                return {"ok": True, "released": False}
            state["backoff_until"] = None
            state["runaway_released_at"] = self.now_ms()
            await self.store.set_state(job_id, state)
        self.wake()
        await self._changed()
        return {"ok": True, "released": True}

    async def run_now(self, job_id: str, actor: dict[str, Any] = USER) -> dict[str, Any]:
        """Start one run immediately, outside the schedule; answers before it ends.

        Bypasses the skip gates (the user asked for it) but not the reentry
        lock. Clears any backoff window, which is what "repair" needs; the
        error count resets only if this run succeeds.

        A pipeline_start job whose workspace no window holds is refused
        (error_code "no_window") before anything runs: the run could only fail
        the same way again, adding an error and a backoff to the one it repairs.
        """
        pending = await self.store.get_job(job_id)
        action = (pending or {}).get("action") or {}
        if action.get("kind") == "pipeline_start" and not await self.bridge.window_holds(action["workspace"]):
            return {"ok": False, "error": _no_window_detail(action["workspace"]), "error_code": SKIP_NO_WINDOW}
        runaway: tuple[str, int, int] | None = None
        async with self._lock:
            job = await self.store.get_job(job_id)
            if job is None:
                return {"ok": False, "error": f'unknown job id "{job_id}"'}
            if not may_change(actor, job):
                return _not_owner(job)
            if job["state"].get("running_at") is not None:
                return {"ok": False, "error": "that job is already running"}
            if is_agent(actor):
                now = self.now_ms()
                bound = runaway_bound(job["schedule"])
                held = job["state"].get("backoff_until")
                if job["state"].get("last_skip_reason") == SKIP_RUNAWAY and held is not None and now < held:
                    return _limit(
                        "runaway", bound, bound,
                        "this job is held for starting far more often than its schedule; "
                        "it resumes by itself, or the user may run it",
                    )
                used = await self.store.count_dispatched_since(job_id, now - RUNAWAY_WINDOW_MS)
                if used >= bound:
                    runaway = (job_id, now, used)
            if runaway is None and job["state"].get("backoff_until") is not None:
                job["state"]["backoff_until"] = None
                await self.store.set_state(job_id, job["state"])
        if runaway is not None:
            await self._hold_runaway(*runaway)
            return _limit(
                "runaway", runaway_bound(job["schedule"]), runaway[2],
                "this job started far more often than its schedule, so it is held for "
                f"{RUNAWAY_BACKOFF_MS // 60_000} minutes; the user's and other jobs keep running",
            )
        # Whoever runs it now, not whoever saved it.
        task = await self._start(job_id, manual=True, by_agent=not user_said(actor),
                                 asked_at=int(actor.get("asked_at") or 0))
        if task is None:
            return {"ok": False, "error": "that job is already running"}
        return {"ok": True, "enqueued": True}

    async def system_put(
        self, job_id: str, raw: dict[str, Any], owner: dict[str, Any]
    ) -> dict[str, Any]:
        """Create or update the system job ``job_id`` for the feature ``owner`` names.

        The one way a system job is written: the id is the feature's own (so a
        workspace has exactly one), and the owner never changes. Raises
        :class:`JobInvalid` for a bad definition, like :meth:`upsert`.
        """
        if not is_system(owner):
            raise JobInvalid("system_put needs a system owner")
        async with self._lock:
            existing = await self.store.get_job(job_id)
            if existing is not None and not may_change(owner, existing):
                return _not_owner(existing)
            now = self.now_ms()
            job = normalize_job(raw, existing, now)
            job["id"] = job_id
            job["owner"] = owner_of(owner)
            job["updated_by"] = owner_of(owner)
            await self.store.put_job(job)
        self.wake()
        await self._changed()
        return {"ok": True, "job": view(job)}

    async def rebind_after_rebuild(
        self, previous_pane_id: str, pane_id: str, previous_session_id: str, session_id: str,
        *, succession: bool = False,
    ) -> list[str]:
        """Move jobs aimed at a rebuilt pane's old id onto its new id.

        Only along the session lineage: the rebuild must have resumed exactly
        the session the old pane held. A different or unknown session is a
        different conversation, and a pane name is never evidence at all — the
        same rule outcome_of_send keeps for a gone id. ``updated_by`` stays as
        it was (this is not an edit by anyone, and must not mark a user's job
        as agent-written); ``state.rebound_from`` records the hop. A job the
        old pane owned is re-owned by the new one along the same lineage (see
        :meth:`_move_owners`). Returns the ids of the jobs whose target moved.

        ``succession`` drops the lineage rule: the new pane was put in place of
        the old one on purpose (cli_open_agent resuming a conversation onto the
        pane that held it, or a pane named as another's successor), so it takes
        the old pane's jobs whatever session either held.
        """
        if not (previous_pane_id and pane_id) or previous_pane_id == pane_id:
            return []
        if succession:
            session_id = session_id or previous_session_id or "succession"
        elif not session_id or previous_session_id != session_id:
            return []
        moved: list[str] = []
        async with self._lock:
            for job in await self.store.list_jobs():
                if job["action"].get("pane_id") != previous_pane_id:
                    continue
                job["action"] = {**job["action"], "pane_id": pane_id}
                job["state"]["rebound_from"] = previous_pane_id
                # The target is back, so a stopped job no longer reads as
                # aimed at nothing; it still waits for someone to switch it on.
                _clear_target_gone(job["state"])
                if job["state"].get("last_skip_reason") == SKIP_TARGET_GONE:
                    job["state"]["last_skip_reason"] = None
                if not job["enabled"]:
                    job["state"]["rebound_needs_enable"] = True
                await self.store.put_job(job)
                moved.append(job["id"])
        if moved:
            log.info("scheduler: rebound %s from pane %s to %s", moved, previous_pane_id, pane_id)
        inherited = await self._move_owners({previous_pane_id}, pane_id, session_id, live_ok=True)
        if moved or inherited:
            await self._changed()
            self.wake()
        return moved

    async def inherit_owner(
        self, lineage: set[str], pane_id: str, session_id: str
    ) -> list[str]:
        """Hand jobs owned by a closed pane to the pane resuming its session.

        ``lineage`` holds the ids of closed panes whose record held exactly
        ``session_id``; the caller derives it from the project store, never
        from a pane name. A job whose owner is still live keeps its owner: an
        owner the registry does not know yet (a backend restart) was never
        closed, so it is not in ``lineage`` either. Returns the ids moved.
        """
        moved = await self._move_owners(lineage, pane_id, session_id, live_ok=False)
        if moved:
            await self._changed()
        return moved

    async def _move_owners(
        self, lineage: set[str], pane_id: str, session_id: str, *, live_ok: bool
    ) -> list[str]:
        """Re-own pane-owned jobs from a pane in ``lineage`` onto ``pane_id``.

        ``state.owner_inherited`` and the log record each hop. ``updated_by``
        stays as it was: nobody edited the job. ``live_ok`` is for a rebuild,
        whose old id was just retired by the same session it resumed.
        """
        if not (lineage and pane_id and session_id) or pane_id in lineage:
            return []
        moved: list[str] = []
        async with self._lock:
            for job in await self.store.list_jobs():
                owner = job.get("owner") or USER
                if owner.get("kind") != "pane" or owner.get("pane_id") not in lineage:
                    continue
                if not live_ok and _owner_pane(owner) is not None:
                    continue
                job["owner"] = {**owner, "pane_id": pane_id}
                job["state"]["owner_inherited"] = {
                    "from": owner.get("pane_id"), "to": pane_id,
                    "session_id": session_id, "at": self.now_ms(),
                }
                await self.store.put_job(job)
                moved.append(job["id"])
                log.info("scheduler: job %s owner %s inherited by pane %s (session %s)",
                         job["id"], owner.get("pane_id"), pane_id, session_id)
        return moved

    async def runs(self, job_id: str, limit: int = 20) -> dict[str, Any]:
        job = await self.store.get_job(job_id)
        if job is None:
            return {"ok": False, "error": f'unknown job id "{job_id}"'}
        await self._resolve_queued(job)
        return {"ok": True, "runs": await self.store.list_runs(job_id, max(1, min(int(limit), 200)))}


_service: SchedulerService | None = None


def get_service() -> SchedulerService:
    """The process-wide scheduler, built on the global database on first use."""
    global _service
    if _service is None:
        from . import app

        _service = SchedulerService(SchedulerStore(app.database))
    return _service


async def broadcast_changed(exclude: Any = None) -> None:
    """Push the whole job list to every window (optionally minus the requester)."""
    jobs = await get_service().store.list_jobs()
    await _broadcast_jobs([view(job) for job in jobs], exclude=exclude)


async def shutdown() -> None:
    """Stop the loop and any in-flight run (app shutdown).

    The instance is dropped too: its asyncio primitives belong to this loop.
    """
    global _service
    if _service is not None:
        service, _service = _service, None
        await service.close()
