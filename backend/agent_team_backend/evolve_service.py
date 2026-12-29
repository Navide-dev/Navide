"""A workspace's self-evolution: settings, runs, and the pane each run uses.

Everything is per workspace. Settings live in that workspace's own database
(``<workspace>/.agent-team/navide.db``, kv key ``evolve_settings``) and so do
its runs (table ``evolve_runs``, component ``evolve``). The only global piece
is the clock: one system-owned scheduler job per workspace
(``evolve:<project id>``), which nobody but this module changes — the Schedule
panel shows it read-only.

A run, when the clock fires or the user asks for one:

1. checks the workspace still exists, that no run of it is still going, and
   that today's run count is under the user's limit;
2. looks at the repository the workspace is in (root, main branch) — a folder
   that is not a git repository only ever gets proposals;
3. renders the built-in rules (:mod:`evolve_rules`) with the settings;
4. opens a new CLI pane for it (mode "auto"), or sends it to the pane the user
   picked (mode "pane"; a pane that is gone falls back to "auto", disclosed);
5. waits for the agent to call the ``evolve_report`` MCP tool, then reclaims
   the pane it opened (the pane stays as a click-to-resume card; only the last
   few such cards per workspace are kept).

Nothing here stops an agent from doing what the rules forbid — the rules are
disclosed, not enforced. A run past its time limit is reported as timed out,
never killed. One far past its token budget (context re-read from cache left
out) is interrupted once and ended as "over_budget"; an auto-opened pane is
then reclaimed. Reported commits that the repository does not have are named
in the run's detail.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import sqlite3
import time
import uuid
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import evolve_rules

log = logging.getLogger(__name__)

FEATURE = "evolve"
_KV_KEY = "evolve_settings"
_COMPONENT = "evolve"
#: Runs kept per workspace; older rows are deleted when a new one is added.
RUNS_KEPT = 30
#: Reclaimed auto-run panes kept as resumable cards per workspace (D2).
CARDS_KEPT = 3
#: A run is interrupted once when it passes this multiple of its budget (D6).
OVER_BUDGET_FACTOR = 1.5
WATCH_INTERVAL_S = 30.0
#: Reclaim waits for the pane to be idle this long, then retries a refusal.
RECLAIM_IDLE_WAIT_S = 600.0
RECLAIM_RETRY_S = 60.0
RECLAIM_TRIES = 10
#: An unreported run whose pane has sat idle this long gets a nudge to finish.
IDLE_NUDGE_AFTER_S = 600
#: At most this many nudges per run.
IDLE_NUDGE_MAX = 2
IDLE_NUDGE_TEXT = (
    "[Navide self-evolution run {run_id}] This run is unattended: nobody will answer a "
    "question. Finish now and call evolve_report (status=\"error\" if needed), listing "
    "the work done and any branches or worktrees left behind."
)
#: How long the scheduler may spend handing a run over (opening a pane).
SCHEDULER_TIMEOUT_S = 600
PANE_PREFIX = "evolve-"
TAINT = "scheduled by Navide self-evolution"

#: The pane-owned evolve-scout jobs this feature replaces (D7). Matched by the
#: start of their text; the reminders by naming the main job's id.
LEGACY_TEXT_PREFIX = "【evolve-scout 每日偵察任務】"
LEGACY_REMINDER_MARK = "evolve-scout"

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "at": "09:00",
    "tz": "",
    "catch_up": "once",
    "mode": "auto",
    "pane_id": "",
    "pane_name": "",
    "agent": "claude",
    "model": "",
    "effort": "",
    "token_budget": 200_000,
    "max_runs_per_day": 2,
    "max_fixes": 2,
    "max_minutes": 90,
    "scope": "fix",
    "extra": "",
    "ledger_plan": "",
    "retro_tools": True,
    "retro_corrections": False,
    #: How often each proposal source runs (S4): "daily", or "weekly" once
    #: Navide lowered it (only the user raises it again).
    "retro_freq": {"failures": "daily", "tools": "daily", "corrections": "daily"},
    #: S5a: start a run early when one signature of this workspace's error
    #: ledger appears burst_count times within burst_minutes (off by default).
    "trigger_burst": False,
    "burst_minutes": 30,
    "burst_count": 10,
    "burst_max_per_day": 1,
    #: S5b: a long-running dispatched pane writes three lines before it is
    #: reclaimed (off by default), at most this many a day.
    "reclaim_retro": False,
    "reclaim_retro_max_per_day": 3,
}
_INT_BOUNDS = {
    "token_budget": (1_000, 10_000_000),
    "max_runs_per_day": (1, 10),
    "max_fixes": (0, 10),
    "max_minutes": (10, 600),
    "burst_minutes": (5, 1440),
    "burst_count": (3, 1000),
    "burst_max_per_day": (1, 10),
    "reclaim_retro_max_per_day": (1, 10),
}
_AT_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_PANE_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,128}$")
_LEDGER_RE = re.compile(r"^\.agent-team/plans/[A-Za-z0-9._\-]+\.(?:html|plan\.md)$")
_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{4,64}$")
#: Commit-shaped words in a plan's notes; commit_exists decides which are real.
_NOTE_COMMIT_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
_NOTE_PR_RE = re.compile(r"(?i)(?:\bPR\s*#?|/pull/)(\d{1,7})\b")
#: Commit candidates checked per plan, so a note full of hex stays cheap.
_MAX_COMMIT_CANDIDATES = 10
#: How far back the next run's task looks in the proposal ledger.
LEDGER_DAYS = 30
#: Ledger statuses the next run's task carries.
_LEDGER_IN_TASK = ("rejected", "in-progress", "approved")
#: Ledger statuses a sync no longer changes.
_LEDGER_FINAL = ("landed", "abandoned")
#: The retro passes (S2) read this many days back.
RETRO_DAYS = 7
RETRO_MAX_GROUPS = 20
#: Same kind of message or job run this many times: a repeated manual chore.
RETRO_TOOLS_MIN = 3
#: Same correction in this many plans: a rule, not a remark.
RETRO_CORRECTIONS_MIN = 2
_RETRO_KEY_CHARS = 40
_TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?Z?)?|\b\d{1,2}:\d{2}(?::\d{2})?\b")
_HASH_RE = re.compile(r"\b(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{7,}\b")
#: Proposal sources: the part of a proposal's kind before ":" (S2 labels).
SOURCES = ("failures", "tools", "corrections")
_FREQS = ("daily", "weekly")
_ADOPTED = ("approved", "in-progress", "landed")
_NOT_ADOPTED = ("rejected", "abandoned")
#: This many resolved proposals of one source in a row, none adopted, lower it to weekly.
LOWER_AFTER = 10
WEEK_MS = 7 * 86_400_000
#: A landed proposal is judged on this window before and after it landed.
EFFECT_DAYS = 7
#: Fewer occurrences than this, before and after together, are not judged.
EFFECT_MIN = 3
_CADENCE_KEY = "evolve_cadence"
_BURST_KEY = "evolve_burst"
_RETRO_ASKS_KEY = "evolve_retro_asks"
#: A signature that started an early run does not start another for this long.
BURST_QUIET_MS = 24 * 3_600_000
#: The error ledger is read for bursts at most this often per workspace.
BURST_CHECK_MS = 120_000
#: S5b: how long a reclaim waits for a pane's retrospective and its turn end.
RETRO_WAIT_S = 90.0
RETRO_POLL_S = 0.5
#: A pane counts as long-running once it has existed this long.
RETRO_MIN_AGE_MS = 30 * 60_000
RETRO_LINES = 3
RETRO_LINE_CHARS = 200
#: Retrospectives the next repeated-work records carry.
RETRO_IN_TASK = 10
RETRO_PROMPT = (
    "[Navide] This pane is about to be reclaimed (its conversation is kept). Before it is, call the "
    "Navide MCP tool evolve_retro once, with token=\"{token}\" and lines=[three short lines]: what you "
    "did, where you got stuck, and which step you repeated by hand. Write only those three lines, "
    "mask anything secret, and then stop: do nothing else this turn."
)
_PATH_RE = re.compile(r"(?:[A-Za-z]:)?(?:[\\/][^\s\\/'\"()]+)+[\\/]?")
_STAGE_STATUS = {
    "draft": "proposed", "in-review": "proposed", "approved": "approved",
    "in-progress": "in-progress",
}
_MAX_EXTRA = 4000

#: Same families the rules ask the agent to mask; applied again on the way in.
_SECRET_RES = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{8,}"),
    re.compile(r"xox[a-z]-[A-Za-z0-9\-]{8,}"),
    re.compile(r"AKIA[0-9A-Z]{12,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}(?:\.[A-Za-z0-9_\-]+)?"),
    re.compile(r"(?i)((?:password|token|secret)=)\S+"),
    re.compile(r"\b[0-9a-fA-F]{32,}\b"),
    re.compile(r"\b[A-Za-z0-9+/]{40,}={0,2}"),
]


class SettingsInvalid(ValueError):
    """A settings change that cannot be saved; the message is caller-facing."""


def mask(text: str) -> str:
    out = text
    for pattern in _SECRET_RES:
        if pattern.groups:
            out = pattern.sub(lambda m: m.group(1) + "[REDACTED]", out)
        else:
            out = pattern.sub("[REDACTED]", out)
    return out


def _canonical(workspace: str) -> str:
    return os.path.realpath(os.path.abspath(workspace)) if workspace else ""


def job_id_for(workspace: str) -> str:
    from .projects import _project_id_for

    return f"evolve:{_project_id_for(_canonical(workspace))}"


def _local_tz() -> str:
    try:
        key = getattr(datetime.now().astimezone().tzinfo, "key", None)
        if key:
            return str(key)
    except Exception:  # noqa: BLE001
        pass
    tz = os.environ.get("TZ") or ""
    try:
        ZoneInfo(tz)
        return tz
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"


def _field(key: str, value: Any) -> Any:
    """One settings field, validated; raises :class:`SettingsInvalid`."""
    if key in ("enabled", "retro_tools", "retro_corrections", "trigger_burst", "reclaim_retro"):
        if not isinstance(value, bool):
            raise SettingsInvalid(f"{key} must be true or false")
    elif key == "at":
        if not isinstance(value, str) or not _AT_RE.match(value):
            raise SettingsInvalid('at must be "HH:MM"')
    elif key == "tz":
        if not isinstance(value, str):
            raise SettingsInvalid("tz must be a time zone name")
        if value:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError) as err:
                raise SettingsInvalid(f"unknown time zone {value!r}") from err
    elif key == "catch_up":
        if value not in ("once", "skip"):
            raise SettingsInvalid('catch_up must be "once" or "skip"')
    elif key == "mode":
        if value not in ("auto", "pane"):
            raise SettingsInvalid('mode must be "auto" or "pane"')
    elif key == "scope":
        if value not in ("fix", "propose"):
            raise SettingsInvalid('scope must be "fix" or "propose"')
    elif key == "retro_freq":
        if not isinstance(value, dict) or any(k not in SOURCES or v not in _FREQS for k, v in value.items()):
            raise SettingsInvalid('retro_freq must map failures / tools / corrections to "daily" or "weekly"')
        value = {**DEFAULTS["retro_freq"], **value}
    elif key in _INT_BOUNDS:
        low, high = _INT_BOUNDS[key]
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise SettingsInvalid(f"{key} must be an integer from {low} to {high}")
    elif key == "extra":
        if not isinstance(value, str) or len(value) > _MAX_EXTRA:
            raise SettingsInvalid(f"extra must be text of at most {_MAX_EXTRA} characters")
    else:  # pane_id, pane_name, agent, model, effort, ledger_plan
        if not isinstance(value, str) or len(value) > 512:
            raise SettingsInvalid(f"{key} must be a short string")
        value = value.strip()
        _check_word(key, value)
    return value


def normalize_settings(raw: Any, current: dict[str, Any]) -> dict[str, Any]:
    """Validate a partial settings change over ``current``."""
    if not isinstance(raw, dict):
        raise SettingsInvalid("settings must be an object")
    out = dict(current)
    for key, value in raw.items():
        if key not in DEFAULTS or value is None:
            continue
        if key == "retro_freq" and isinstance(value, dict):
            # A partial change: the sources it does not name keep their value.
            value = {**(current.get(key) or {}), **value}
        out[key] = _field(key, value)
    if out["mode"] == "pane" and not out["pane_id"]:
        raise SettingsInvalid('mode "pane" needs a pane_id')
    if not out["agent"]:
        raise SettingsInvalid("agent is required")
    return out


def sanitize_stored(stored: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Settings read back from the database, held to the same rules as a save.

    The row may have been written by another build or edited by hand, so it is
    never trusted: each field that fails validation falls back to its default
    and is named in the second value, for the caller to disclose.
    """
    out = dict(DEFAULTS)
    invalid: list[str] = []
    for key in DEFAULTS:
        if key not in stored:
            continue
        try:
            out[key] = _field(key, stored[key])
        except SettingsInvalid:
            invalid.append(key)
    out["tz"] = out["tz"] or _local_tz()
    if out["mode"] == "pane" and not out["pane_id"]:
        out["mode"] = DEFAULTS["mode"]
        if "mode" not in invalid:
            invalid.append("mode")
    pending = stored.get("pending_catch_up", False)
    out["pending_catch_up"] = pending if isinstance(pending, bool) else False
    if not isinstance(pending, bool):
        invalid.append("pending_catch_up")
    return out, invalid


def _check_word(key: str, value: str) -> None:
    """The fields that reach a command line or the rules text, held to the
    shapes Navide itself uses for them."""
    if key == "agent":
        from .cli_vendors import registry

        if value not in registry.VENDORS:
            raise SettingsInvalid(f"unknown CLI {value!r}")
    elif key in ("model", "effort"):
        from .model_args import refuse_unsafe_shape

        why = refuse_unsafe_shape(value if key == "model" else "", value if key == "effort" else "")
        if why:
            raise SettingsInvalid(why)
    elif key == "pane_id":
        if value and not _PANE_ID_RE.match(value):
            raise SettingsInvalid("pane_id is not a pane id")
    elif key == "ledger_plan":
        if value and not _LEDGER_RE.match(value):
            raise SettingsInvalid("ledger_plan must be a plan file under .agent-team/plans/")
    elif key == "pane_name":
        if re.search(r"[\x00-\x1f\x7f]", value):
            raise SettingsInvalid("pane_name contains a control character")


# ── persistence ─────────────────────────────────────────────────────────────


def _create_schema(cur: sqlite3.Cursor) -> None:
    cur.execute(
        "CREATE TABLE evolve_runs ("
        " id TEXT PRIMARY KEY,"
        " trigger TEXT NOT NULL,"
        " status TEXT NOT NULL,"
        " reason TEXT,"
        " started_at INTEGER NOT NULL,"
        " ended_at INTEGER,"
        " mode TEXT,"
        " pane_id TEXT,"
        " pane_name TEXT,"
        " agent TEXT,"
        " model TEXT,"
        " scope TEXT,"
        " template_version INTEGER,"
        " tokens INTEGER,"
        " summary TEXT,"
        " commits TEXT,"
        " proposals TEXT,"
        " panes TEXT,"
        " reclaimed INTEGER,"
        " interrupted INTEGER NOT NULL DEFAULT 0,"
        " detail TEXT)"
    )
    cur.execute("CREATE INDEX evolve_runs_started ON evolve_runs (started_at)")


def _add_token_hash(cur: sqlite3.Cursor) -> None:
    # The run token's hash: evolve_report must present the token that only the
    # run's task text carried. A downgraded build ignores the extra column.
    cur.execute("ALTER TABLE evolve_runs ADD COLUMN token_hash TEXT")


def _add_effect(cur: sqlite3.Cursor) -> None:
    # S4: a landed proposal's effect check, written once, 7 days after it landed.
    for column in ("effect TEXT", "effect_before INTEGER", "effect_after INTEGER", "effect_checked_at INTEGER"):
        cur.execute(f"ALTER TABLE evolve_proposals ADD COLUMN {column}")


def _create_proposals(cur: sqlite3.Cursor) -> None:
    # The proposal ledger (S1): one row per proposal a run reported. Its status
    # is derived from the plan's stage, never set by hand.
    cur.execute(
        "CREATE TABLE evolve_proposals ("
        " id TEXT PRIMARY KEY,"
        " run_id TEXT NOT NULL,"
        " rel_path TEXT NOT NULL,"
        " name TEXT,"
        " kind TEXT,"
        " signature TEXT,"
        " status TEXT NOT NULL,"
        " reason TEXT,"
        " pr TEXT,"
        " commits TEXT,"
        " created_at INTEGER NOT NULL,"
        " updated_at INTEGER NOT NULL)"
    )
    cur.execute("CREATE INDEX evolve_proposals_created ON evolve_proposals (created_at)")


def _create_retros(cur: sqlite3.Cursor) -> None:
    # S5b: the three lines a dispatched pane wrote before it was reclaimed.
    cur.execute(
        "CREATE TABLE evolve_retros ("
        " id TEXT PRIMARY KEY,"
        " pane_id TEXT NOT NULL,"
        " pane_name TEXT,"
        " lines TEXT NOT NULL,"
        " created_at INTEGER NOT NULL)"
    )
    cur.execute("CREATE INDEX evolve_retros_created ON evolve_retros (created_at)")


def _proposal_row(row: sqlite3.Row) -> dict[str, Any]:
    proposal = dict(row)
    try:
        proposal["commits"] = json.loads(proposal["commits"]) if proposal["commits"] else []
    except json.JSONDecodeError:
        proposal["commits"] = []
    for key in ("name", "kind", "signature", "reason", "pr"):
        proposal[key] = proposal[key] or ""
    proposal["effect"] = proposal.get("effect") or ""
    return proposal


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_JSON_COLUMNS = ("commits", "proposals", "panes")


def _row(row: sqlite3.Row) -> dict[str, Any]:
    run = dict(row)
    run.pop("token_hash", None)  # never handed back out
    for key in _JSON_COLUMNS:
        try:
            run[key] = json.loads(run[key]) if run[key] else []
        except json.JSONDecodeError:
            run[key] = []
    if run.get("reclaimed") is not None:
        run["reclaimed"] = bool(run["reclaimed"])
    run["interrupted"] = bool(run.get("interrupted"))
    return run


class _Store:
    """One workspace's settings and runs, in that workspace's database."""

    def __init__(self, databases: Any) -> None:
        self._databases = databases
        self._ready: set[str] = set()

    def db(self, workspace: str, *, create: bool) -> Any | None:
        db = self._databases.get(workspace) if create else self._databases.peek(workspace)
        if db is None:
            return None
        key = str(db.path)
        if key not in self._ready:
            db.migrate(_COMPONENT, 1, _create_schema)
            db.migrate(_COMPONENT, 2, _add_token_hash)
            db.migrate(_COMPONENT, 3, _create_proposals)
            db.migrate(_COMPONENT, 4, _add_effect)
            db.migrate(_COMPONENT, 5, _create_retros)
            self._ready.add(key)
        return db

    def settings(self, workspace: str) -> dict[str, Any] | None:
        checked = self.settings_checked(workspace)
        return None if checked is None else checked[0]

    def settings_checked(self, workspace: str) -> tuple[dict[str, Any], list[str]] | None:
        """Stored settings, re-validated, with the names of fields reset."""
        db = self.db(workspace, create=False)
        stored = db.kv_get(_KV_KEY) if db is not None else None
        if stored is None:
            return None
        if not isinstance(stored, dict):
            return dict(DEFAULTS, pending_catch_up=False), ["*"]
        return sanitize_stored(stored)

    def save_settings(self, workspace: str, settings: dict[str, Any]) -> None:
        db = self.db(workspace, create=True)
        if db is None:
            raise SettingsInvalid("the workspace folder does not exist")
        db.kv_set(_KV_KEY, settings, now=int(time.time()))

    def runs(self, workspace: str, limit: int = RUNS_KEPT) -> list[dict[str, Any]]:
        db = self.db(workspace, create=False)
        if db is None:
            return []
        with db.transaction() as cur:
            rows = cur.execute(
                "SELECT * FROM evolve_runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_row(r) for r in rows]

    def token_matches(self, workspace: str, run_id: str, token: str) -> bool:
        db = self.db(workspace, create=False)
        if db is None or not token:
            return False
        with db.transaction() as cur:
            row = cur.execute("SELECT token_hash FROM evolve_runs WHERE id = ?", (run_id,)).fetchone()
        stored = row["token_hash"] if row is not None else None
        return bool(stored) and secrets.compare_digest(stored, _token_hash(token))

    def run(self, workspace: str, run_id: str) -> dict[str, Any] | None:
        db = self.db(workspace, create=False)
        if db is None:
            return None
        with db.transaction() as cur:
            row = cur.execute("SELECT * FROM evolve_runs WHERE id = ?", (run_id,)).fetchone()
        return _row(row) if row is not None else None

    def running(self, workspace: str) -> list[dict[str, Any]]:
        db = self.db(workspace, create=False)
        if db is None:
            return []
        with db.transaction() as cur:
            rows = cur.execute(
                "SELECT * FROM evolve_runs WHERE status = 'running' ORDER BY started_at"
            ).fetchall()
        return [_row(r) for r in rows]

    def timed_out_unreclaimed(self, workspace: str) -> list[dict[str, Any]]:
        """Timed-out runs that still hold a pane nobody tried to reclaim."""
        db = self.db(workspace, create=False)
        if db is None:
            return []
        with db.transaction() as cur:
            rows = cur.execute(
                "SELECT * FROM evolve_runs WHERE status = 'timeout' AND reclaimed IS NULL"
                " AND pane_id != '' ORDER BY started_at"
            ).fetchall()
        return [_row(r) for r in rows]

    def count_since(self, workspace: str, since_ms: int) -> int:
        db = self.db(workspace, create=False)
        if db is None:
            return 0
        with db.transaction() as cur:
            row = cur.execute(
                "SELECT COUNT(*) AS n FROM evolve_runs WHERE started_at >= ? AND status != 'skipped'",
                (since_ms,),
            ).fetchone()
        return int(row["n"])

    def insert(self, workspace: str, run: dict[str, Any]) -> None:
        db = self.db(workspace, create=True)
        if db is None:
            return
        values = {**run}
        for key in _JSON_COLUMNS:
            values[key] = json.dumps(values.get(key) or [], ensure_ascii=False)
        columns = list(values)
        with db.transaction() as cur:
            cur.execute(
                f"INSERT INTO evolve_runs ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                [values[c] for c in columns],
            )
            cur.execute(
                "DELETE FROM evolve_runs WHERE id NOT IN"
                " (SELECT id FROM evolve_runs ORDER BY started_at DESC LIMIT ?)",
                (RUNS_KEPT,),
            )

    def add_proposals(self, workspace: str, run_id: str, items: list[dict[str, str]], now: int) -> None:
        db = self.db(workspace, create=False)
        if db is None or not items:
            return
        with db.transaction() as cur:
            for item in items:
                cur.execute(
                    "INSERT INTO evolve_proposals (id, run_id, rel_path, name, kind, signature, status,"
                    " reason, pr, commits, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, 'proposed', '', '', '[]', ?, ?)",
                    (uuid.uuid4().hex[:12], run_id, item["rel_path"], item["name"], item["kind"],
                     item["signature"], now, now),
                )

    def cadence(self, workspace: str) -> dict[str, Any]:
        """When each weekly section last went into a task, and why a source was lowered."""
        db = self.db(workspace, create=False)
        stored = db.kv_get(_CADENCE_KEY) if db is not None else None
        stored = stored if isinstance(stored, dict) else {}
        return {key: stored.get(key) if isinstance(stored.get(key), dict) else {}
                for key in ("included_at", "lowered", "raised_at")} | {
                    "summary_at": stored.get("summary_at") if isinstance(stored.get("summary_at"), int) else 0}

    def save_cadence(self, workspace: str, cadence: dict[str, Any]) -> None:
        db = self.db(workspace, create=True)
        if db is not None:
            db.kv_set(_CADENCE_KEY, cadence, now=int(time.time()))

    def bursts(self, workspace: str) -> dict[str, int]:
        """Signature → when it last started an early run (ms)."""
        db = self.db(workspace, create=False)
        stored = db.kv_get(_BURST_KEY) if db is not None else None
        fired = stored.get("fired") if isinstance(stored, dict) else None
        return {k: v for k, v in fired.items() if isinstance(v, int)} if isinstance(fired, dict) else {}

    def save_bursts(self, workspace: str, fired: dict[str, int]) -> None:
        db = self.db(workspace, create=True)
        if db is not None:
            db.kv_set(_BURST_KEY, {"fired": fired}, now=int(time.time()))

    def add_retro(self, workspace: str, pane_id: str, pane_name: str, lines: list[str], now: int) -> None:
        db = self.db(workspace, create=True)
        if db is None:
            return
        with db.transaction() as cur:
            cur.execute(
                "INSERT INTO evolve_retros (id, pane_id, pane_name, lines, created_at) VALUES (?, ?, ?, ?, ?)",
                (uuid.uuid4().hex[:12], pane_id, pane_name, json.dumps(lines, ensure_ascii=False), now),
            )

    def retro_asks(self, workspace: str) -> list[dict[str, Any]]:
        """Each retrospective Navide asked for (pane id, when): the daily limit
        counts asks, since every ask costs the pane a turn, answered or not."""
        db = self.db(workspace, create=False)
        stored = db.kv_get(_RETRO_ASKS_KEY) if db is not None else None
        asks = stored.get("asks") if isinstance(stored, dict) else None
        return [a for a in asks if isinstance(a, dict) and isinstance(a.get("at"), int)] if isinstance(asks, list) else []

    def save_retro_asks(self, workspace: str, asks: list[dict[str, Any]]) -> None:
        db = self.db(workspace, create=True)
        if db is not None:
            db.kv_set(_RETRO_ASKS_KEY, {"asks": asks}, now=int(time.time()))

    def retros(self, workspace: str, since_ms: int) -> list[dict[str, Any]]:
        db = self.db(workspace, create=False)
        if db is None:
            return []
        with db.transaction() as cur:
            rows = cur.execute(
                "SELECT * FROM evolve_retros WHERE created_at >= ? ORDER BY created_at DESC", (since_ms,)
            ).fetchall()
        out = []
        for row in rows:
            entry = dict(row)
            try:
                entry["lines"] = [str(x) for x in json.loads(entry["lines"])]
            except (json.JSONDecodeError, TypeError):
                entry["lines"] = []
            out.append(entry)
        return out

    def proposals(self, workspace: str, since_ms: int = 0) -> list[dict[str, Any]]:
        db = self.db(workspace, create=False)
        if db is None:
            return []
        with db.transaction() as cur:
            rows = cur.execute(
                "SELECT * FROM evolve_proposals WHERE created_at >= ? ORDER BY created_at DESC, rowid",
                (since_ms,),
            ).fetchall()
        return [_proposal_row(r) for r in rows]

    def update_proposal(self, workspace: str, proposal_id: str, fields: dict[str, Any]) -> None:
        db = self.db(workspace, create=False)
        if db is None or not fields:
            return
        values = dict(fields)
        if "commits" in values:
            values["commits"] = json.dumps(values["commits"] or [], ensure_ascii=False)
        assignments = ", ".join(f"{key} = ?" for key in values)
        with db.transaction() as cur:
            cur.execute(
                f"UPDATE evolve_proposals SET {assignments} WHERE id = ?",
                [*values.values(), proposal_id],
            )

    def update(self, workspace: str, run_id: str, fields: dict[str, Any]) -> None:
        db = self.db(workspace, create=False)
        if db is None or not fields:
            return
        values = dict(fields)
        for key in _JSON_COLUMNS:
            if key in values:
                values[key] = json.dumps(values[key] or [], ensure_ascii=False)
        if "reclaimed" in values and values["reclaimed"] is not None:
            values["reclaimed"] = 1 if values["reclaimed"] else 0
        if "interrupted" in values:
            values["interrupted"] = 1 if values["interrupted"] else 0
        assignments = ", ".join(f"{key} = ?" for key in values)
        with db.transaction() as cur:
            cur.execute(
                f"UPDATE evolve_runs SET {assignments} WHERE id = ?",
                [*values.values(), run_id],
            )


# ── what the service needs from the rest of the backend ─────────────────────


class LiveHost:
    """The seam to panes, windows and the scheduler; tests swap it for a fake."""

    def _host_ctx(self) -> Any:
        from .mcp_server import auth

        params = {"client": "host", "t": auth.internal_token()}
        return SimpleNamespace(
            request_context=SimpleNamespace(request=SimpleNamespace(query_params=params))
        )

    async def git_info(self, workspace: str) -> dict[str, Any]:
        from .git_service import _run_offline as _run

        info = {"is_repo": False, "root": "", "branch": "", "subdir": ""}
        try:
            rc, out, _ = await _run(["git", "rev-parse", "--show-toplevel"], workspace)
        except Exception:  # noqa: BLE001 — no git at all reads as "not a repository"
            return info
        if rc != 0 or not out.strip():
            return info
        root = os.path.realpath(out.strip())
        info["is_repo"] = True
        info["root"] = root
        rel = os.path.relpath(_canonical(workspace), root)
        info["subdir"] = "" if rel == "." else rel
        branch = ""
        rc, out, _ = await _run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], root)
        if rc == 0 and out.strip().startswith("origin/"):
            branch = out.strip()[len("origin/"):]
        if not branch:
            for candidate in ("main", "master"):
                rc, _, _ = await _run(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{candidate}"], root)
                if rc == 0:
                    branch = candidate
                    break
        if not branch:
            rc, out, _ = await _run(["git", "branch", "--show-current"], root)
            branch = out.strip() if rc == 0 else ""
        info["branch"] = branch or "main"
        return info

    def pane(self, pane_id: str) -> Any | None:
        from . import agent_messaging

        return agent_messaging.current(pane_id) if pane_id else None

    def workspace_has_panes(self, workspace: str) -> bool:
        from . import agent_messaging

        target = _canonical(workspace)
        return any(_canonical(ws) == target for ws in agent_messaging.workspaces())

    async def open_pane(self, workspace: str, settings: dict[str, Any], name: str, task: str) -> dict[str, Any]:
        from .mcp_server import server as mcp

        return await mcp.cli_open_agent(
            settings["agent"], name, task, self._host_ctx(),
            workspace_path=workspace, model=settings["model"], effort=settings["effort"],
        )

    async def send(self, pane_id: str, task: str) -> dict[str, Any]:
        from .mcp_server import server as mcp

        return await mcp._send(
            mcp._Caller(kind="host"), "", task, wait_for_delivery_s=30.0,
            pane_id=pane_id, open_target=True, taint_detail=TAINT,
        )

    async def pane_action(self, workspace: str, action: str, pane_id: str) -> dict[str, Any]:
        """ui.pane.reclaim / ui.pane.interrupt / ui.pane.close on one pane."""
        from .mcp_server import server as mcp

        reply = await mcp._ui_request(
            workspace, "invoke", caller=mcp._Caller(kind="host"), route_pane_id=pane_id,
            action=action, args={"paneId": pane_id},
        )
        if action == "ui.pane.reclaim" and reply.get("ok"):
            result = reply.get("result") or {}
            if isinstance(result, dict) and pane_id not in (result.get("reclaimed") or []):
                refused = result.get("refused") or []
                return {"ok": False, "error": str(refused[0].get("reason") if refused else "refused")}
        return reply

    def pane_tokens(self, pane_id: str) -> int | None:
        """Tokens the pane spent against the budget: input and output, less
        the context re-read from cache on every call (76–96% of "input" in the
        runs that were interrupted within minutes of starting)."""
        from . import app

        total = app.pane_token_total(pane_id)
        if total is None:
            return None
        return int(total.get("input", 0)) - int(total.get("cache_read", 0)) + int(total.get("output", 0))

    async def commit_exists(self, root: str, commit: str) -> bool:
        from .git_service import _run_offline as _run

        if not _COMMIT_RE.match(commit):
            return False
        try:
            rc, _, _ = await _run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], root)
        except Exception:  # noqa: BLE001 — no git reads as "not found"
            return False
        return rc == 0

    async def broadcast(self, event: str, payload: dict[str, Any]) -> None:
        from . import app
        from .ipc import make_event

        await app.broadcast(make_event(event, payload))

    def scheduler(self) -> Any:
        from . import scheduler

        return scheduler.get_service()

    def error_rows(self, workspace: str) -> tuple[list[dict[str, Any]], int | None]:
        """This workspace's error-ledger rows (matched on the workspace the row
        was recorded for; rows with none are left out), and the oldest row's
        time across the whole ledger, which tells how far back it still reaches."""
        from . import error_ledger

        rows = error_ledger.get().read(limit=1_000_000)
        oldest = next((t for t in (_ts_ms(r.get("ts")) for r in rows) if t is not None), None)
        want = error_ledger._canonical(workspace)
        return [r for r in rows if r.get("workspace") and error_ledger._canonical(str(r["workspace"])) == want], oldest

    def flaky_tests(self, root: str) -> list[dict[str, Any]]:
        """The tests recorded in the repository's docs/testing/flaky.json."""
        try:
            with open(os.path.join(root, "docs", "testing", "flaky.json"), encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return []
        tests = data.get("tests") if isinstance(data, dict) else None
        return [t for t in tests if isinstance(t, dict)] if isinstance(tests, list) else []

    def pane_record(self, workspace: str, pane_id: str) -> dict[str, Any] | None:
        """The pane's restore record: how it was opened and when it first spawned."""
        from . import app

        project = app.project_store.peek(workspace)
        for pane in (project.panes if project is not None else []):
            if pane.pane_id == pane_id:
                return {"origin": pane.origin, "spawned_at": pane.spawned_at}
        return None

    def message_rows(self) -> list[dict[str, Any]]:
        """The persisted message log (every workspace); the retro pass scopes it."""
        from . import app

        return app.agent_message_log.tail()

    async def schedule_records(self) -> list[dict[str, Any]]:
        """Every scheduled job with its kept runs; the retro pass scopes them."""
        store = self.scheduler().store
        return [{**job, "runs": await store.list_runs(job["id"], 200)} for job in await store.list_jobs()]


# ── the service ─────────────────────────────────────────────────────────────


def _now_ms() -> int:
    return int(time.time() * 1000)


class EvolveService:
    def __init__(self, databases: Any, *, host: Any = None, clock: Any = None, limits: Any = None) -> None:
        self.store = _Store(databases)
        self.host = host or LiveHost()
        self._clock = clock or _now_ms
        #: Settings → Resource limits reader (the shared UI settings snapshot).
        self._limits = limits or dict
        #: Run ids whose timeout reclaim has been started by this process.
        self._timeout_reclaims: set[str] = set()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._side: set[asyncio.Task] = set()
        #: Workspaces this process has touched; the watchdog looks at these
        #: and at every workspace that has a system evolve job.
        self._known: set[str] = set()
        #: run id → (ms the run's pane was first seen idle, nudges sent). In
        #: memory only: a restart at worst grants a run another round of nudges.
        self._idle: dict[str, tuple[int | None, int]] = {}
        #: retro token → (workspace, pane id, set once the pane wrote its lines) (S5b).
        self._retro_tokens: dict[str, tuple[str, str, asyncio.Event]] = {}
        #: workspace → when its error ledger was last read for a burst (S5a).
        self._burst_checked: dict[str, int] = {}
        #: run id → its task, for a run whose kickoff could not be confirmed and
        #: whose pane has shown no activity yet. In memory only, like _idle.
        self._unconfirmed: dict[str, str] = {}

    def now_ms(self) -> int:
        return int(self._clock())

    # ── lifecycle ────────────────────────────────────────────────────────

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._watch_loop())

    async def close(self) -> None:
        tasks = [t for t in (self._task, *self._side) if t is not None]
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._task = None
        self._side.clear()

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._side.add(task)
        task.add_done_callback(self._side.discard)

    # ── reads ────────────────────────────────────────────────────────────

    async def _workspaces(self) -> set[str]:
        found = set(self._known)
        try:
            for job in await self.host.scheduler().store.list_jobs():
                owner = job.get("owner") or {}
                if owner.get("kind") == "system" and owner.get("feature") == FEATURE:
                    found.add(_canonical(str(owner.get("workspace") or "")))
        except Exception as err:  # noqa: BLE001
            log.warning("evolve: listing workspaces failed: %s", err)
        return {ws for ws in found if ws}

    async def _job(self, workspace: str) -> dict[str, Any] | None:
        return await self.host.scheduler().store.get_job(job_id_for(workspace))

    async def legacy_jobs(self, workspace: str) -> list[dict[str, Any]]:
        """Old pane-owned evolve-scout jobs aimed at ``workspace`` (D7)."""
        target = _canonical(workspace)
        jobs = await self.host.scheduler().store.list_jobs()
        main_ids = {
            job["id"] for job in jobs
            if job["action"].get("kind") == "message"
            and str(job["action"].get("text") or "").startswith(LEGACY_TEXT_PREFIX)
            and _canonical(str(job["action"].get("workspace") or "")) == target
        }
        out = []
        for job in jobs:
            if (job.get("owner") or {}).get("kind") == "system":
                continue
            text = str(job["action"].get("text") or "")
            reminder = LEGACY_REMINDER_MARK in text and any(i in text for i in main_ids)
            if job["id"] in main_ids or (
                reminder and _canonical(str(job["action"].get("workspace") or "")) == target
            ):
                out.append(job)
        return out

    def _defaults_for(self, workspace: str, legacy: list[dict[str, Any]]) -> dict[str, Any]:
        settings = {**DEFAULTS, "tz": _local_tz()}
        if (ledger := self._default_ledger(workspace)):
            settings["ledger_plan"] = ledger
        for job in legacy:
            schedule = job.get("schedule") or {}
            if str(job["action"].get("text") or "").startswith(LEGACY_TEXT_PREFIX) and schedule.get("kind") == "daily":
                settings["at"] = schedule.get("at") or settings["at"]
                settings["tz"] = schedule.get("tz") or settings["tz"]
        return settings

    @staticmethod
    def _default_ledger(workspace: str) -> str:
        plans = os.path.join(workspace, ".agent-team", "plans")
        try:
            names = sorted(n for n in os.listdir(plans) if n.startswith("navide-self-evolution-loop_") and n.endswith(".html"))
        except OSError:
            return ""
        return f".agent-team/plans/{names[0]}" if names else ""

    async def _settings(self, workspace: str) -> dict[str, Any]:
        stored = await asyncio.to_thread(self.store.settings, workspace)
        if stored is not None:
            return stored
        return self._defaults_for(workspace, await self.legacy_jobs(workspace))

    async def get(self, workspace: str) -> dict[str, Any]:
        workspace = _canonical(workspace)
        if not os.path.isdir(workspace):
            return {"ok": False, "error": "the workspace folder does not exist", "reason": "workspace_gone"}
        git = await self.host.git_info(workspace)
        await self._sync_proposals(workspace, git)
        await self._review(workspace, git)
        settings = await self._settings(workspace)
        checked = await asyncio.to_thread(self.store.settings_checked, workspace)
        job = await self._job(workspace)
        runs = await asyncio.to_thread(self.store.runs, workspace)
        run_ids = {r["id"] for r in runs}
        proposals = [p for p in await asyncio.to_thread(self.store.proposals, workspace)
                     if p["run_id"] in run_ids]
        legacy = await self.legacy_jobs(workspace)
        return {
            "ok": True,
            "workspace": workspace,
            "settings": settings,
            "git": git,
            "job": None if job is None else {
                "id": job["id"], "enabled": job["enabled"],
                "next_run_at": job["state"].get("next_run_at"),
            },
            "running": next((r for r in runs if r["status"] == "running"), None),
            "runs": runs,
            # The proposal ledger rows of the runs above, each with its status.
            "proposals": proposals,
            # Landed proposals with their effect check (S4), newest first.
            "landed": [p for p in await asyncio.to_thread(self.store.proposals, workspace)
                       if p["status"] == "landed"][:30],
            # Adoption per proposal source, and why a source was lowered to weekly.
            "adoption": _adoption(await asyncio.to_thread(self.store.proposals, workspace)),
            "cadence": {"lowered": (await asyncio.to_thread(self.store.cadence, workspace))["lowered"]},
            "legacy": [{"id": j["id"], "name": j["name"], "enabled": j["enabled"]} for j in legacy],
            "template": {"version": evolve_rules.VERSION, "text": evolve_rules.preview()},
            # Stored fields that failed validation and were reset to defaults.
            "invalid_settings": checked[1] if checked else [],
        }

    async def badge(self, workspace: str) -> dict[str, Any]:
        workspace = _canonical(workspace)
        stored = await asyncio.to_thread(self.store.settings, workspace)
        runs = await asyncio.to_thread(self.store.runs, workspace) if stored is not None else []
        running = [r for r in runs if r["status"] == "running"]
        job = await self._job(workspace)
        last = runs[0] if runs else None
        return {
            "enabled": bool(stored and stored.get("enabled")),
            "running": bool(running),
            "running_since": running[0]["started_at"] if running else None,
            "next_run_at": job["state"].get("next_run_at") if job and job["enabled"] else None,
            "last_status": last["status"] if last else None,
            # Panes Navide opened or used for this workspace's runs, so the
            # sidebar can mark them without opening the panel first.
            "pane_ids": list(dict.fromkeys(r["pane_id"] for r in runs if r["pane_id"])),
            # S5b: the renderer asks for a retrospective before a reclaim only
            # when this is true, and sends nothing at all otherwise.
            "reclaim_retro": bool(stored and stored.get("enabled") and stored.get("reclaim_retro")),
        }

    async def badges(self, workspaces: list[str]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for ws in workspaces:
            if isinstance(ws, str) and ws:
                out[ws] = await self.badge(ws)
        return {"ok": True, "badges": out}

    # ── writes ───────────────────────────────────────────────────────────

    async def _sync_job(self, workspace: str, settings: dict[str, Any]) -> None:
        from .scheduler import system_owner

        name = f"Self-evolution · {os.path.basename(workspace) or workspace}"
        raw = {
            "name": name,
            "enabled": bool(settings["enabled"]),
            "schedule": {"kind": "daily", "at": settings["at"], "tz": settings["tz"] or _local_tz()},
            "action": {"kind": "evolve", "workspace": workspace},
            "policy": {
                "catch_up": settings["catch_up"],
                "max_runs_per_day": settings["max_runs_per_day"],
                "timeout_s": SCHEDULER_TIMEOUT_S,
            },
        }
        answer = await self.host.scheduler().system_put(
            job_id_for(workspace), raw, system_owner(FEATURE, workspace)
        )
        if not answer.get("ok"):
            raise SettingsInvalid(str(answer.get("error") or "could not save the schedule"))

    async def set(self, workspace: str, updates: Any) -> dict[str, Any]:
        workspace = _canonical(workspace)
        if not os.path.isdir(workspace):
            return {"ok": False, "error": "the workspace folder does not exist", "reason": "workspace_gone"}
        disabled_legacy: list[str] = []
        async with self._lock:
            current = await self._settings(workspace)
            try:
                settings = normalize_settings(updates, current)
            except SettingsInvalid as err:
                return {"ok": False, "error": str(err)}
            if not settings["tz"]:
                settings["tz"] = _local_tz()
            turning_on = settings["enabled"] and not current.get("enabled")
            raised = [src for src in SOURCES if (current.get("retro_freq") or {}).get(src) == "weekly"
                      and settings["retro_freq"][src] == "daily"]
            try:
                await asyncio.to_thread(self.store.save_settings, workspace, settings)
                await self._sync_job(workspace, settings)
            except SettingsInvalid as err:
                return {"ok": False, "error": str(err)}
            self._known.add(workspace)
            if raised:
                # The user raised a source: its lowering is over, and only
                # proposals from now on count towards lowering it again.
                cadence = await asyncio.to_thread(self.store.cadence, workspace)
                for src in raised:
                    cadence["lowered"].pop(src, None)
                    cadence["raised_at"][src] = self.now_ms()
                await asyncio.to_thread(self.store.save_cadence, workspace, cadence)
            if turning_on:
                # The user turned this on: the jobs it replaces stop (never
                # deleted), as the user — they are the only one who may.
                for job in await self.legacy_jobs(workspace):
                    if job["enabled"]:
                        answer = await self.host.scheduler().set_enabled(job["id"], False)
                        if answer.get("ok"):
                            disabled_legacy.append(job["id"])
        await self._changed(workspace)
        answer = await self.get(workspace)
        if answer.get("ok"):
            answer["disabled_legacy"] = disabled_legacy
        return answer

    async def run_now(self, workspace: str) -> dict[str, Any]:
        """Start a run now, through the scheduler so it lands in its history."""
        from .scheduler import system_owner

        workspace = _canonical(workspace)
        if not os.path.isdir(workspace):
            return {"ok": False, "error": "the workspace folder does not exist", "reason": "workspace_gone"}
        async with self._lock:
            settings = await self._settings(workspace)
            if await self._job(workspace) is None:
                await asyncio.to_thread(self.store.save_settings, workspace, settings)
                await self._sync_job(workspace, settings)
            self._known.add(workspace)
        refusal = await self._gate(workspace, settings)
        if refusal is not None:
            return {"ok": False, "reason": refusal["reason"], "error": refusal["detail"]}
        answer = await self.host.scheduler().run_now(
            job_id_for(workspace), system_owner(FEATURE, workspace)
        )
        if not answer.get("ok"):
            return {"ok": False, "reason": "busy", "error": str(answer.get("error") or "")}
        return {"ok": True}

    # ── runs ─────────────────────────────────────────────────────────────

    def _day_start_ms(self, settings: dict[str, Any]) -> int:
        try:
            tz = ZoneInfo(settings.get("tz") or _local_tz())
        except (ZoneInfoNotFoundError, ValueError):
            tz = ZoneInfo("UTC")
        now = datetime.fromtimestamp(self.now_ms() / 1000, tz)
        return int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)

    async def _gate(self, workspace: str, settings: dict[str, Any]) -> dict[str, Any] | None:
        if await asyncio.to_thread(self.store.running, workspace):
            return {"reason": "busy", "detail": "a run of this workspace is still going"}
        used = await asyncio.to_thread(self.store.count_since, workspace, self._day_start_ms(settings))
        if used >= settings["max_runs_per_day"]:
            return {
                "reason": "budget",
                "detail": f"today's {settings['max_runs_per_day']} runs are used up",
            }
        return None

    async def start_from_scheduler(self, workspace: str, *, manual: bool) -> dict[str, Any]:
        """The scheduler fired (or the user asked): start a run; answer a run outcome."""
        return await self.start_run(workspace, "manual" if manual else "schedule")

    async def start_run(self, workspace: str, trigger: str, burst: list[str] | None = None) -> dict[str, Any]:
        workspace = _canonical(workspace)
        if not os.path.isdir(workspace):
            await self._notice(workspace, "failed", {"status": "skipped", "reason": "workspace_gone"})
            return {"status": "skipped", "reason": "workspace_gone", "detail": "the workspace folder does not exist"}
        settings = await self._settings(workspace)
        self._known.add(workspace)
        now = self.now_ms()
        run: dict[str, Any] = {
            "id": uuid.uuid4().hex[:12], "trigger": trigger, "status": "running", "reason": None,
            "started_at": now, "ended_at": None, "mode": settings["mode"], "pane_id": "",
            "pane_name": "", "agent": settings["agent"], "model": settings["model"],
            "scope": settings["scope"], "template_version": evolve_rules.VERSION,
            "tokens": None, "summary": "", "commits": [], "proposals": [], "panes": [],
            "reclaimed": None, "interrupted": 0, "detail": "",
        }
        token = secrets.token_hex(16)
        async with self._lock:
            refusal = await self._gate(workspace, settings)
            if refusal is not None:
                skipped = {**run, "status": "skipped", "reason": refusal["reason"],
                           "ended_at": now, "detail": refusal["detail"]}
                await asyncio.to_thread(self.store.insert, workspace, skipped)
                await self._notice(workspace, "skipped", skipped)
                await self._changed(workspace)
                return {"status": "skipped", "reason": refusal["reason"], "detail": refusal["detail"]}
            # Claimed before anything is opened: this row is the reentry lock.
            await asyncio.to_thread(self.store.insert, workspace, {**run, "token_hash": _token_hash(token)})
        return await self._launch(workspace, settings, run, token, burst)

    async def _launch(
        self, workspace: str, settings: dict[str, Any], run: dict[str, Any], token: str,
        burst: list[str] | None = None,
    ) -> dict[str, Any]:
        git = await self.host.git_info(workspace)
        await self._sync_proposals(workspace, git)
        await self._review(workspace, git)
        settings = {**settings, "retro_freq": (await self._settings(workspace))["retro_freq"]}
        ledger = [p for p in await asyncio.to_thread(
            self.store.proposals, workspace, self.now_ms() - LEDGER_DAYS * 86_400_000
        ) if p["status"] in _LEDGER_IN_TASK]
        scope = settings["scope"] if git["is_repo"] else "propose"
        if not git["is_repo"] and settings["scope"] == "fix":
            await self._notice(workspace, "not_git", run)
        render = {
            "run_id": run["id"], "run_token": token, "workspace": workspace, "repo_root": git["root"],
            "branch": git["branch"], "is_repo": git["is_repo"], "scope": scope,
            "token_budget": settings["token_budget"], "max_minutes": settings["max_minutes"],
            "max_fixes": settings["max_fixes"], "ledger_plan": settings["ledger_plan"],
            "extra": settings["extra"],
            "retro_tools": settings["retro_tools"], "retro_corrections": settings["retro_corrections"],
        }
        await self._cadence_into(workspace, settings, render)
        if burst:
            render["burst_data"] = burst
        since = self.now_ms() - RETRO_DAYS * 86_400_000
        try:
            if render["retro_tools"]:
                render["retro_tools_data"] = _tools_records(
                    workspace, await asyncio.to_thread(self.host.message_rows),
                    await self.host.schedule_records(), since) + [
                    f'retro from pane "{_label(r["pane_name"], 40)}" at reclaim: ' + " | ".join(r["lines"])
                    for r in (await asyncio.to_thread(self.store.retros, workspace, since))[:RETRO_IN_TASK]]
            if render["retro_corrections"]:
                render["retro_corrections_data"] = await asyncio.to_thread(
                    _corrections_records, workspace, self.store.proposals(workspace, since), since)
        except Exception as err:  # noqa: BLE001 — a record that cannot be read leaves the pass empty
            log.warning("evolve: gathering retro records failed: %s", err)
        fields: dict[str, Any] = {"scope": scope}
        checked = await asyncio.to_thread(self.store.settings_checked, workspace)
        if checked and checked[1]:
            fields["detail"] = "stored settings reset to defaults: " + ", ".join(checked[1])
        try:
            task = evolve_rules.render(render, ledger)
        except evolve_rules.UnsafeValue as err:
            return await self._fail(workspace, run, fields, "error", "unsafe_value", str(err))
        mode = settings["mode"]
        if mode == "pane":
            entry = self.host.pane(settings["pane_id"])
            if entry is None:
                mode = "auto"
                fields["detail"] = (str(fields.get("detail") or "") + " the chosen pane is gone; "
                                    "opened a new pane instead").strip()
                await self._notice(workspace, "fallback_auto", {**run, **fields})
            else:
                answer = await self.host.send(entry.pane_id, task)
                ok = bool(answer.get("ok")) and answer.get("status") not in ("failed", "rejected")
                fields.update(mode="pane", pane_id=entry.pane_id, pane_name=entry.name)
                if not ok:
                    return await self._fail(workspace, run, fields, "error", "send_failed",
                                            str(answer.get("error") or answer.get("reason") or "send failed"))
        if mode == "auto":
            name = f"{PANE_PREFIX}{datetime.fromtimestamp(run['started_at'] / 1000).strftime('%m%d-%H%M')}"
            answer = await self.host.open_pane(workspace, settings, name, task)
            if not answer.get("ok"):
                error = str(answer.get("error") or "could not open a pane")
                if "no answer" in error or not self.host.workspace_has_panes(workspace):
                    # Nobody has this workspace open: run it when someone does (D4).
                    await self._mark_catch_up(workspace)
                    return await self._fail(workspace, run, fields, "skipped", "workspace_not_open", error)
                return await self._fail(workspace, run, fields, "error", "open_failed", error)
            fields.update(mode="auto", pane_id=str(answer.get("pane_id") or ""),
                          pane_name=str(answer.get("name") or name))
            if answer.get("kickoff") in ("failed", "unverified"):
                fields["detail"] = (fields.get("detail", "") + " kickoff unverified: "
                                    + str(answer.get("hint") or "")).strip()
                self._unconfirmed[run["id"]] = task
        await asyncio.to_thread(self.store.update, workspace, run["id"], fields)
        started = {**run, **fields}
        await self._notice(workspace, "started", started)
        await self._changed(workspace)
        return {"status": "ok", "detail": f"run {run['id']} started in {fields.get('pane_name') or 'a pane'}"}

    async def _fail(self, workspace: str, run: dict[str, Any], fields: dict[str, Any],
                    status: str, reason: str, detail: str) -> dict[str, Any]:
        fields = {**fields, "status": status, "reason": reason, "detail": detail, "ended_at": self.now_ms()}
        await asyncio.to_thread(self.store.update, workspace, run["id"], fields)
        await self._notice(workspace, "skipped" if status == "skipped" else "failed", {**run, **fields})
        await self._changed(workspace)
        return {"status": status, "reason": reason, "detail": detail}

    async def _mark_catch_up(self, workspace: str) -> None:
        settings = await asyncio.to_thread(self.store.settings, workspace)
        if settings is not None and settings.get("catch_up") == "once":
            await asyncio.to_thread(self.store.save_settings, workspace, {**settings, "pending_catch_up": True})

    # ── a retrospective before a reclaim (S5b) ───────────────────────────

    async def retro_request(self, workspace: str, pane_id: str) -> dict[str, Any]:
        """Ask a long-running dispatched pane for three lines before it is
        reclaimed, then wait for them and its turn end, at most RETRO_WAIT_S.
        Answers whether it asked; never raises, so a reclaim always goes on."""
        try:
            workspace = _canonical(workspace)
            why = await self._retro_refusal(workspace, pane_id)
            if why is not None:
                return {"ok": True, "asked": False, "reason": why}
            asks = [a for a in await asyncio.to_thread(self.store.retro_asks, workspace)
                    if a["at"] >= self.now_ms() - 2 * 86_400_000]
            await asyncio.to_thread(self.store.save_retro_asks, workspace,
                                    asks + [{"pane_id": pane_id, "at": self.now_ms()}])
            token = secrets.token_hex(16)
            written = asyncio.Event()
            self._retro_tokens[token] = (workspace, pane_id, written)
            try:
                await self.host.send(pane_id, RETRO_PROMPT.format(token=token))
                loop = asyncio.get_running_loop()
                deadline = loop.time() + RETRO_WAIT_S
                idle = False
                while loop.time() < deadline:
                    entry = self.host.pane(pane_id)
                    idle = entry is None or not getattr(entry, "busy", False)
                    if written.is_set() and idle:
                        break
                    await asyncio.sleep(RETRO_POLL_S)
                return {"ok": True, "asked": True, "collected": written.is_set(), "idle": idle}
            finally:
                self._retro_tokens.pop(token, None)
        except Exception as err:  # noqa: BLE001 — the reclaim goes on whatever happened here
            log.warning("evolve: reclaim retrospective failed: %s", err)
            return {"ok": False, "asked": False, "reason": "error"}

    async def _retro_refusal(self, workspace: str, pane_id: str) -> str | None:
        settings = await asyncio.to_thread(self.store.settings, workspace)
        if not settings or not settings.get("enabled") or not settings.get("reclaim_retro"):
            return "off"
        entry = self.host.pane(pane_id)
        if entry is None or _canonical(getattr(entry, "workspace_path", "")) != workspace:
            return "not_this_workspace"
        record = await asyncio.to_thread(self.host.pane_record, workspace, pane_id) or {}
        spawned = _ts_ms(record.get("spawned_at"))
        if record.get("origin") != "mcp" or spawned is None or self.now_ms() - spawned < RETRO_MIN_AGE_MS:
            return "not_long_running"
        runs = await asyncio.to_thread(self.store.runs, workspace)
        if any(r["pane_id"] == pane_id for r in runs):
            return "evolve_pane"  # a run's own pane reports through evolve_report
        start = self._day_start_ms(settings)
        today = [a for a in await asyncio.to_thread(self.store.retro_asks, workspace) if a["at"] >= start]
        if any(a.get("pane_id") == pane_id for a in today):
            return "already_today"
        if len(today) >= int(settings["reclaim_retro_max_per_day"]):
            return "daily_limit"
        if any(p == pane_id for _ws, p, _e in self._retro_tokens.values()):
            return "already_asked"
        return None

    async def retro_submit(self, caller_pane_id: str, token: str, lines: Any) -> dict[str, Any]:
        """evolve_retro: the asked pane's three lines, masked, into the ledger."""
        held = self._retro_tokens.get(str(token or ""))
        if held is None or held[1] != caller_pane_id or held[2].is_set():
            return {"ok": False, "error": "no retrospective was asked of this pane with that token"}
        workspace, pane_id, written = held
        clean = [mask(re.sub(r"\s+", " ", str(x))).strip()[:RETRO_LINE_CHARS]
                 for x in (lines if isinstance(lines, list) else [])]
        clean = [x for x in clean if x][:RETRO_LINES]
        if not clean:
            return {"ok": False, "error": "lines must hold up to three short lines of text"}
        entry = self.host.pane(pane_id)
        await asyncio.to_thread(self.store.add_retro, workspace, pane_id,
                                mask(str(getattr(entry, "name", "") or ""))[:80], clean, self.now_ms())
        written.set()
        return {"ok": True, "lines": len(clean)}

    async def report(self, caller_pane_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """The agent's evolve_report: record the outcome, then reclaim its pane."""
        run_id = str(payload.get("run_id") or "").strip()
        caller = self.host.pane(caller_pane_id)
        if not run_id or caller is None:
            return {"ok": False, "error": "evolve_report needs a run_id and must come from a Navide pane"}
        workspace = _canonical(caller.workspace_path)
        run = await asyncio.to_thread(self.store.run, workspace, run_id)
        if run is None:
            return {"ok": False, "error": f'no self-evolution run "{run_id}" in this workspace'}
        allowed = {run["pane_id"]}
        parent = getattr(caller, "spawned_by", "")
        if caller.pane_id not in allowed and parent not in allowed:
            return {"ok": False, "error": "only the run's own pane (or a pane it opened) may report it"}
        late = run["status"] == "timeout" or (run["status"] == "error" and run.get("reason") == "over_budget")
        if run["status"] != "running" and not late:
            return {"ok": False, "error": f"run {run_id} is already {run['status']}"}
        # The pane id alone proves little: an MCP caller names its own pane id.
        # The token was only ever written into this run's task.
        if not await asyncio.to_thread(
            self.store.token_matches, workspace, run_id, str(payload.get("run_token") or "")
        ):
            return {"ok": False, "error": "run_token does not match this run; copy it from your task"}
        status = "ok" if payload.get("status") != "error" else "error"
        reported = payload.get("tokens")
        measured = self.host.pane_tokens(run["pane_id"]) if run["pane_id"] else None
        tokens = max([t for t in (reported, measured, run.get("tokens")) if isinstance(t, int) and not isinstance(t, bool)] or [0]) or None
        fields = {
            "status": status, "ended_at": self.now_ms(), "tokens": tokens,
            "summary": mask(str(payload.get("summary") or ""))[:8000],
            "commits": _clean_list(payload.get("commits"), ("hash", "title")),
            "proposals": _clean_list(payload.get("proposals"), ("rel_path", "name")),
            "panes": [mask(str(p))[:200] for p in (payload.get("panes") or []) if isinstance(p, str)][:10],
        }
        if fields["commits"]:
            root = (await self.host.git_info(workspace)).get("root") or workspace
            missing = [c["hash"] for c in fields["commits"]
                       if not await self.host.commit_exists(root, c["hash"])]
            if missing:
                fields["detail"] = (str(run.get("detail") or "") + " reported commits not found: "
                                    + ", ".join(m or "(no hash)" for m in missing)).strip()
        await asyncio.to_thread(self.store.update, workspace, run_id, fields)
        await asyncio.to_thread(
            self.store.add_proposals, workspace, run_id, _ledger_items(payload.get("proposals")), self.now_ms()
        )
        finished = {**run, **fields}
        await self._notice(workspace, "finished", finished)
        await self._changed(workspace)
        # A timed-out run whose pane the timeout reclaim already took (or is
        # taking) is not reclaimed twice: the second attempt would find a
        # placeholder, be refused every time, and record reclaimed=False.
        already = run.get("reclaimed") is not None or run_id in self._timeout_reclaims
        if run["mode"] == "auto" and run["pane_id"] and not already:
            self._spawn(self._reclaim(workspace, run_id, run["pane_id"]))
        return {"ok": True, "run_id": run_id, "status": status}

    async def _reclaim(self, workspace: str, run_id: str, pane_id: str) -> None:
        waited = 0.0
        while waited < RECLAIM_IDLE_WAIT_S:
            entry = self.host.pane(pane_id)
            if entry is None or not getattr(entry, "busy", False):
                break
            await asyncio.sleep(10.0)
            waited += 10.0
        reclaimed = False
        for attempt in range(RECLAIM_TRIES):
            answer = await self.host.pane_action(workspace, "ui.pane.reclaim", pane_id)
            if answer.get("ok"):
                reclaimed = True
                break
            if attempt + 1 < RECLAIM_TRIES:
                await asyncio.sleep(RECLAIM_RETRY_S)
        await asyncio.to_thread(self.store.update, workspace, run_id, {"reclaimed": reclaimed})
        await self._changed(workspace)
        if reclaimed:
            await self._prune_cards(workspace)

    async def _prune_cards(self, workspace: str) -> None:
        """Keep only the newest CARDS_KEPT reclaimed auto-run panes (D2)."""
        runs = await asyncio.to_thread(self.store.runs, workspace)
        cards = [r for r in runs if r["mode"] == "auto" and r["pane_id"] and r.get("reclaimed")]
        for old in cards[CARDS_KEPT:]:
            answer = await self.host.pane_action(workspace, "ui.pane.close", old["pane_id"])
            # A window with no pane under that id (unknown-pane-id) means it is
            # already closed: let go of it, or every prune would ask again.
            if answer.get("ok") or answer.get("error_code") == "unknown-pane-id":
                await asyncio.to_thread(self.store.update, workspace, old["id"], {"pane_id": ""})

    # ── the watchdog ─────────────────────────────────────────────────────

    async def _watch_loop(self) -> None:
        while True:
            try:
                await self.watch_once()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 — the loop must survive anything
                log.warning("evolve watchdog failed: %s", err)
            await asyncio.sleep(WATCH_INTERVAL_S)

    async def watch_once(self) -> None:
        now = self.now_ms()
        for workspace in await self._workspaces():
            settings = await asyncio.to_thread(self.store.settings, workspace)
            if settings is None:
                continue
            running = await asyncio.to_thread(self.store.running, workspace)
            for run in running:
                await self._watch_run(workspace, settings, run, now)
            await self._reclaim_timed_out(workspace, now)
            live = {workspace + "\0" + r["id"] for r in running}
            for key in [k for k in self._idle if k not in live and k.startswith(workspace + "\0")]:
                del self._idle[key]
            if settings.get("pending_catch_up") and self.host.workspace_has_panes(workspace):
                await asyncio.to_thread(
                    self.store.save_settings, workspace, {**settings, "pending_catch_up": False}
                )
                if settings.get("enabled"):
                    self._spawn(self.start_run(workspace, "catch_up"))
            if settings.get("enabled") and settings.get("trigger_burst"):
                try:
                    await self._check_burst(workspace, settings, now)
                except Exception as err:  # noqa: BLE001 — a burst check must never stop the watchdog
                    log.warning("evolve: burst check failed: %s", err)

    async def _check_burst(self, workspace: str, settings: dict[str, Any], now: int) -> None:
        """Start an early run when one signature of this workspace's error
        ledger bursts (S5a), within the usual gate and a daily limit of its own."""
        if now - self._burst_checked.get(workspace, 0) < BURST_CHECK_MS:
            return
        self._burst_checked[workspace] = now
        window = int(settings["burst_minutes"]) * 60_000
        rows, _oldest = await asyncio.to_thread(self.host.error_rows, workspace)
        counts: dict[str, int] = {}
        for row in rows:
            at = _ts_ms(row.get("ts"))
            if at is not None and now - window <= at <= now and (sig := error_signature(row)):
                counts[sig] = counts.get(sig, 0) + 1
        fired = await asyncio.to_thread(self.store.bursts, workspace)
        today = sum(1 for at in fired.values() if at >= self._day_start_ms(settings))
        if today >= int(settings["burst_max_per_day"]):
            return
        hot = sorted(((n, sig) for sig, n in counts.items() if n >= int(settings["burst_count"])
                      and now - fired.get(sig, 0) >= BURST_QUIET_MS), reverse=True)
        if not hot:
            return
        # Refused here rather than by start_run: a busy or spent workspace
        # would otherwise record a skipped row every check until it frees up.
        if await self._gate(workspace, settings) is not None:
            return
        count, sig = hot[0]
        answer = await self.start_run(workspace, "burst", [
            f'signature "{_label(sig, 200)}": {count} times in the last {settings["burst_minutes"]} minutes'])
        if answer.get("status") == "ok":
            fired[sig] = now
            await asyncio.to_thread(self.store.save_bursts, workspace, fired)

    async def _reclaim_timed_out(self, workspace: str, now: int) -> None:
        """Reclaim the pane of a run that timed out and never reported, once
        the grace from Settings → Resource limits has passed (0 = never)."""
        from . import resource_limits

        grace = resource_limits.evolve_timeout_reclaim_minutes(resource_limits.read_settings(self._limits))
        if grace <= 0:
            return
        for run in await asyncio.to_thread(self.store.timed_out_unreclaimed, workspace):
            if run["mode"] != "auto" or run["id"] in self._timeout_reclaims:
                continue
            if now - int(run.get("ended_at") or now) < grace * 60_000:
                continue
            self._timeout_reclaims.add(run["id"])
            self._spawn(self._reclaim(workspace, run["id"], run["pane_id"]))

    async def _watch_run(self, workspace: str, settings: dict[str, Any], run: dict[str, Any], now: int) -> None:
        fields: dict[str, Any] = {}
        tokens = self.host.pane_tokens(run["pane_id"]) if run["pane_id"] else None
        if tokens is not None and tokens != run.get("tokens"):
            fields["tokens"] = tokens
        if tokens and run["id"] in self._unconfirmed:
            # The pane is spending tokens, so the task did arrive.
            del self._unconfirmed[run["id"]]
            fields["detail"] = (str(run.get("detail") or "") + " kickoff confirmed: the pane is working").strip()
        budget = int(settings["token_budget"])
        if tokens is not None and tokens > budget * OVER_BUDGET_FACTOR and not run["interrupted"]:
            answer = await self.host.pane_action(workspace, "ui.pane.interrupt", run["pane_id"])
            # Ended here rather than left idling to its time limit: an
            # interrupted pane got no turn end, so it was never nudged either.
            fields.update(interrupted=True, status="error", reason="over_budget", ended_at=now)
            fields["detail"] = (str(fields.get("detail") or run.get("detail") or "")
                                + f" interrupted at {tokens} tokens"
                                + ("" if answer.get("ok") else " (interrupt not delivered)")).strip()
            self._unconfirmed.pop(run["id"], None)
            await asyncio.to_thread(self.store.update, workspace, run["id"], fields)
            await self._notice(workspace, "over_budget", {**run, **fields})
            await self._changed(workspace)
            if run["mode"] == "auto" and run["pane_id"]:
                self._timeout_reclaims.add(run["id"])
                self._spawn(self._reclaim(workspace, run["id"], run["pane_id"]))
            return
        if now - int(run["started_at"]) > int(settings["max_minutes"]) * 60_000:
            fields.update(status="timeout", reason="timeout", ended_at=now)
            await self._notice(workspace, "timeout", {**run, **fields})
        else:
            await self._nudge_if_idle(workspace, run, now)
        if fields:
            await asyncio.to_thread(self.store.update, workspace, run["id"], fields)
            await self._changed(workspace)

    async def _nudge_if_idle(self, workspace: str, run: dict[str, Any], now: int) -> None:
        """Tell a run's pane that sat idle without reporting to finish (bounded)."""
        key = workspace + "\0" + run["id"]
        entry = self.host.pane(run["pane_id"]) if run["pane_id"] else None
        since, sent = self._idle.get(key, (None, 0))
        if entry is None or getattr(entry, "busy", False) or getattr(entry, "offline", False):
            self._idle[key] = (None, sent)
            return
        if since is None:
            since = now
        self._idle[key] = (since, sent)
        if sent >= IDLE_NUDGE_MAX or now - since < IDLE_NUDGE_AFTER_S * 1000:
            return
        task = self._unconfirmed.pop(run["id"], None)
        if task is not None:
            # Kickoff was never confirmed and the pane has done nothing since:
            # the task, not a "finish now", is what it is missing.
            answer = await self.host.send(entry.pane_id, task)
            self._idle[key] = (now, sent + 1)
            detail = (str(run.get("detail") or "") + " task sent again: the pane stayed idle with no activity"
                      + ("" if answer.get("ok") else " (not delivered)")).strip()
            await asyncio.to_thread(self.store.update, workspace, run["id"], {"detail": detail})
            await self._notice(workspace, "nudged", {**run, "detail": detail, "nudges": sent + 1,
                                                     "delivered": bool(answer.get("ok"))})
            await self._changed(workspace)
            return
        answer = await self.host.send(entry.pane_id, IDLE_NUDGE_TEXT.format(run_id=run["id"]))
        self._idle[key] = (now, sent + 1)
        await self._notice(workspace, "nudged", {**run, "nudges": sent + 1, "delivered": bool(answer.get("ok"))})

    # ── the proposal ledger ──────────────────────────────────────────────

    async def _sync_proposals(self, workspace: str, git: dict[str, Any]) -> None:
        """Bring each open ledger row up to date with its plan's stage. Never
        raises: a ledger that cannot be read must not stop a run or the panel."""
        try:
            rows = await asyncio.to_thread(self.store.proposals, workspace)
            root = git.get("root") or workspace
            for row in rows:
                if row["status"] in _LEDGER_FINAL:
                    continue
                fields = await self._derive(workspace, root, row)
                changed = {k: v for k, v in fields.items() if row.get(k) != v}
                if changed:
                    changed["updated_at"] = self.now_ms()
                    await asyncio.to_thread(self.store.update_proposal, workspace, row["id"], changed)
        except Exception as err:  # noqa: BLE001
            log.warning("evolve: syncing the proposal ledger failed: %s", err)

    async def _derive(self, workspace: str, root: str, row: dict[str, Any]) -> dict[str, Any]:
        meta = await asyncio.to_thread(_read_plan_meta, workspace, row["rel_path"])
        if meta is None:
            return {"status": "abandoned"}
        if meta is False:  # there, but not readable as a plan: leave it as it is
            return {}
        stage = meta.get("stage")
        notes = [n for n in meta.get("reviewNotes") or [] if isinstance(n, dict)]
        if stage == "abandoned":
            user = [n for n in notes if n.get("author") == "user" and isinstance(n.get("text"), str)]
            return {"status": "rejected", "reason": mask(user[-1]["text"])[:500] if user else ""}
        if stage == "done":
            text = "\n".join(
                str(n.get(k) or "") for n in notes for k in ("text", "reply")
            ) + "\n" + json.dumps({k: v for k, v in meta.items() if k in ("commit", "commits", "pr")})
            commits: list[str] = []
            for candidate in list(dict.fromkeys(_NOTE_COMMIT_RE.findall(text)))[:_MAX_COMMIT_CANDIDATES]:
                if await self.host.commit_exists(root, candidate):
                    commits.append(candidate)
            pr = _NOTE_PR_RE.search(text)
            if commits or pr:
                return {"status": "landed", "commits": commits, "pr": f"#{pr.group(1)}" if pr else ""}
            return {"status": "in-progress"}
        status = _STAGE_STATUS.get(str(stage))
        return {"status": status} if status else {}

    # ── effect check, adoption and cadence (S4) ──────────────────────────

    async def _review(self, workspace: str, git: dict[str, Any]) -> None:
        """Judge landed proposals that are due, and lower a source whose
        proposals keep being turned down. Never raises, like the ledger sync."""
        try:
            await self._check_effects(workspace, git.get("root") or workspace)
            await self._lower_sources(workspace)
        except Exception as err:  # noqa: BLE001
            log.warning("evolve: reviewing the proposal ledger failed: %s", err)

    async def _check_effects(self, workspace: str, root: str) -> None:
        now = self.now_ms()
        due = [p for p in await asyncio.to_thread(self.store.proposals, workspace)
               if p["status"] == "landed" and not p["effect"] and now - int(p["updated_at"]) >= WEEK_MS]
        if not due:
            return
        errors, oldest = await asyncio.to_thread(self.host.error_rows, workspace)
        flaky = await asyncio.to_thread(self.host.flaky_tests, root)
        for row in due:
            verdict = _effect(row, errors, oldest, flaky)
            # updated_at stays the time it landed: the windows are measured from it.
            await asyncio.to_thread(self.store.update_proposal, workspace, row["id"],
                                    {**verdict, "effect_checked_at": now})

    async def _lower_sources(self, workspace: str) -> None:
        rows = await asyncio.to_thread(self.store.proposals, workspace)
        async with self._lock:
            settings = await asyncio.to_thread(self.store.settings, workspace)
            if settings is None:
                return
            cadence = await asyncio.to_thread(self.store.cadence, workspace)
            freq = dict(settings["retro_freq"])
            lowered = []
            for src in SOURCES:
                if freq[src] != "daily":
                    continue
                since = int(cadence["raised_at"].get(src) or 0)
                recent = sorted((r for r in rows if _source(r["kind"]) == src and r["created_at"] > since
                                 and r["status"] in _ADOPTED + _NOT_ADOPTED),
                                key=lambda r: r["created_at"], reverse=True)[:LOWER_AFTER]
                if len(recent) == LOWER_AFTER and all(r["status"] in _NOT_ADOPTED for r in recent):
                    freq[src] = "weekly"
                    cadence["lowered"][src] = {
                        "at": self.now_ms(),
                        "reason": f"the last {LOWER_AFTER} {src} proposals in a row were not adopted"
                                  " (rejected or abandoned)",
                    }
                    lowered.append(src)
            if lowered:
                # Disclosed in the panel (get's cadence.lowered), with the reason.
                await asyncio.to_thread(self.store.save_settings, workspace, {**settings, "retro_freq": freq})
                await asyncio.to_thread(self.store.save_cadence, workspace, cadence)

    async def _cadence_into(self, workspace: str, settings: dict[str, Any], render: dict[str, Any]) -> None:
        """Which sections this run gets, and the S4 records it carries."""
        now = self.now_ms()
        cadence = await asyncio.to_thread(self.store.cadence, workspace)
        freq = settings["retro_freq"]

        def due(src: str) -> bool:
            return freq[src] == "daily" or now - int(cadence["included_at"].get(src) or 0) >= WEEK_MS

        render["failures_due"] = due("failures")
        render["retro_tools"] = bool(settings["retro_tools"]) and due("tools")
        render["retro_corrections"] = bool(settings["retro_corrections"]) and due("corrections")
        for src, on in (("failures", render["failures_due"]), ("tools", render["retro_tools"]),
                        ("corrections", render["retro_corrections"])):
            if on:
                cadence["included_at"][src] = now
        rows = await asyncio.to_thread(self.store.proposals, workspace)
        lines = [
            f'not-effective: "{_label(p["name"], 80)}" ({_label(p["rel_path"], 80)}) signature'
            f' "{_label(p["signature"], 120)}": {p["effect_before"]} before, {p["effect_after"]} after'
            for p in rows if p["effect"] == "not-effective"
            and now - int(p["effect_checked_at"] or 0) < LEDGER_DAYS * 86_400_000
        ]
        for src, why in cadence["lowered"].items():
            if src in SOURCES and freq.get(src) == "weekly":
                lines.append(f"cadence: {src} is weekly since {_day(why.get('at'))}: {_label(why.get('reason'), 120)}")
        week = [p for p in rows if p["created_at"] >= now - WEEK_MS]
        if week and now - int(cadence["summary_at"] or 0) >= WEEK_MS:
            proposed = len(week)
            line = (f"weekly summary: {proposed} proposed, {sum(p['status'] in _ADOPTED for p in week)} adopted,"
                    f" {sum(p['status'] == 'landed' for p in week)} landed,"
                    f" {sum(p['effect'] == 'effective' for p in week)} effective")
            if proposed < EFFECT_MIN:
                line += f" (sample of {proposed}, under {EFFECT_MIN})"
            lines.append(line)
            render["review_summary"] = True
            cadence["summary_at"] = now
        render["review_data"] = lines
        await asyncio.to_thread(self.store.save_cadence, workspace, cadence)

    # ── events ───────────────────────────────────────────────────────────

    async def _changed(self, workspace: str) -> None:
        try:
            await self.host.broadcast("evolve.changed", {"workspace": workspace, "badge": await self.badge(workspace)})
        except Exception as err:  # noqa: BLE001
            log.warning("evolve.changed broadcast failed: %s", err)

    async def _notice(self, workspace: str, kind: str, run: dict[str, Any]) -> None:
        try:
            await self.host.broadcast("evolve.notice", {"workspace": workspace, "kind": kind, "run": run})
        except Exception as err:  # noqa: BLE001
            log.warning("evolve.notice broadcast failed: %s", err)


def _clean_list(value: Any, keys: tuple[str, str]) -> list[dict[str, str]]:
    out = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict):
            out.append({key: mask(str(item.get(key) or ""))[:300] for key in keys})
    return out[:20]


def _ledger_items(value: Any) -> list[dict[str, str]]:
    """The reported proposals as ledger rows: the same items run.proposals
    keeps, plus the optional kind and signature."""
    return [{
        "rel_path": mask(str(item.get("rel_path") or ""))[:300],
        "name": mask(str(item.get("name") or ""))[:300],
        "kind": mask(str(item.get("kind") or ""))[:80],
        "signature": mask(str(item.get("signature") or ""))[:300],
    } for item in (value if isinstance(value, list) else []) if isinstance(item, dict)][:20]


def _retro_key(text: Any) -> str:
    """A record's group key: masked, without timestamps, hashes or digits,
    lower case on one line, the first few words."""
    out = _TIMESTAMP_RE.sub(" ", mask(str(text or "")))
    out = re.sub(r"\d+", "", _HASH_RE.sub(" ", out))
    return re.sub(r"\s+", " ", out).strip().lower()[:_RETRO_KEY_CHARS].strip()


def _label(text: Any, limit: int = 30) -> str:
    return re.sub(r"\s+", " ", mask(str(text or ""))).strip()[:limit]


def _same_ws(value: Any, workspace: str) -> bool:
    return bool(value) and _canonical(str(value)) == workspace


def _tools_records(workspace: str, rows: list[dict[str, Any]], jobs: list[dict[str, Any]],
                   since: int) -> list[str]:
    """This workspace's repeated messages and job runs as "key: count" lines.

    A message row is this workspace's when the backend stamped one of its
    sides with this workspace's path; the other side, when stamped with
    another workspace (or not at all), is named only as such. Unstamped rows
    belong to no workspace and are left out. Jobs are this workspace's when
    their owner or action names it; evolve's own job is left out.
    """
    groups: dict[str, int] = {}
    for row in rows:
        if int(row.get("created_at") or 0) < since:
            continue
        mine_s = _same_ws(row.get("sender_workspace"), workspace)
        mine_r = _same_ws(row.get("recipient_workspace"), workspace)
        if not (mine_s or mine_r):
            continue
        key = _retro_key(row.get("content"))
        if not key:
            continue
        sender = _label(row.get("sender")) if mine_s else "(another workspace)"
        recipient = _label(row.get("recipient")) if mine_r else "(another workspace)"
        line = f'messages {sender} -> {recipient} "{key}"'
        groups[line] = groups.get(line, 0) + 1
    out = [f"{line}: {n}" for line, n in sorted(groups.items(), key=lambda kv: -kv[1]) if n >= RETRO_TOOLS_MIN]
    own_job = job_id_for(workspace)
    for job in jobs:
        owner, action = job.get("owner") or {}, job.get("action") or {}
        if job.get("id") == own_job or (owner.get("kind") == "system" and owner.get("feature") == FEATURE):
            continue
        if not (_same_ws(owner.get("workspace"), workspace) or _same_ws(action.get("workspace"), workspace)):
            continue
        runs = [r for r in job.get("runs") or [] if int(r.get("started_at") or 0) >= since]
        if len(runs) < RETRO_TOOLS_MIN:
            continue
        statuses: dict[str, int] = {}
        for run in runs:
            status = _label(run.get("status"), 12)
            statuses[status] = statuses.get(status, 0) + 1
        detail = ", ".join(f"{k} {v}" for k, v in sorted(statuses.items()))
        out.append(f'schedule "{_label(job.get("name"), 60)}": {len(runs)} runs ({detail})')
    return [line[:120] for line in out[:RETRO_MAX_GROUPS]]


def _corrections_records(workspace: str, ledger: list[dict[str, Any]], since: int) -> list[str]:
    """Corrections the user repeated, as "key: count" lines: the user's review
    notes on this workspace's plans changed in the window, and the ledger's
    rejection reasons, each plan counted once per key."""
    from navide_plugin_sdk.plan_meta import parse_plan_meta

    seen: set[tuple[str, str]] = set()
    plans = os.path.join(workspace, ".agent-team", "plans")
    try:
        names = sorted(n for n in os.listdir(plans) if n.endswith(".html") and not n.startswith((".", "_")))
    except OSError:
        names = []
    for name in names:
        path = os.path.join(plans, name)
        try:
            if os.path.getmtime(path) * 1000 < since:
                continue
            with open(path, encoding="utf-8", errors="replace") as handle:
                meta = parse_plan_meta(handle.read()) or {}
        except OSError:
            continue
        for note in meta.get("reviewNotes") or []:
            if isinstance(note, dict) and note.get("author") == "user" and (key := _retro_key(note.get("text"))):
                seen.add((f".agent-team/plans/{name}", key))
    for row in ledger:
        if row.get("reason") and int(row.get("updated_at") or 0) >= since and (key := _retro_key(row["reason"])):
            seen.add((row["rel_path"], key))
    counts: dict[str, int] = {}
    for _plan, key in seen:
        counts[key] = counts.get(key, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [f'"{key}": {n}'[:120] for key, n in ranked if n >= RETRO_CORRECTIONS_MIN][:RETRO_MAX_GROUPS]


def normalize_signature(text: Any) -> str:
    """The F1 triage signature: masked, with paths, hex ids and numbers
    stripped, on one line in lower case."""
    out = _PATH_RE.sub(" ", mask(str(text or "")))
    out = re.sub(r"\d+", " ", _HASH_RE.sub(" ", out))
    return re.sub(r"\s+", " ", out).strip().lower()[:300]


def error_signature(row: dict[str, Any]) -> str:
    """An error-ledger row's signature: its code plus its message (F1)."""
    return normalize_signature(f"{row.get('code') or ''} {row.get('message') or ''}")


def _ts_ms(value: Any) -> int | None:
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def _day(ms: Any) -> str:
    return datetime.fromtimestamp(int(ms or 0) / 1000).strftime("%Y-%m-%d")


def _source(kind: Any) -> str:
    src = str(kind or "").split(":", 1)[0].strip()
    return src if src in SOURCES else ""


def _adoption(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Per source: proposals, resolved ones, adopted ones, adopted ÷ resolved."""
    out = {}
    for src in SOURCES:
        mine = [r for r in rows if _source(r["kind"]) == src]
        resolved = [r for r in mine if r["status"] in _ADOPTED + _NOT_ADOPTED]
        adopted = sum(r["status"] in _ADOPTED for r in resolved)
        out[src] = {"proposed": len(mine), "resolved": len(resolved), "adopted": adopted,
                    "rate": adopted / len(resolved) if resolved else None}
    return out


def _effect(row: dict[str, Any], errors: list[dict[str, Any]], oldest: int | None,
            flaky: list[dict[str, Any]]) -> dict[str, Any]:
    """Count a landed proposal's signature 7 days before and after it landed."""
    landed = int(row["updated_at"])
    start, end = landed - EFFECT_DAYS * 86_400_000, landed + EFFECT_DAYS * 86_400_000
    before = after = 0

    def count(at: int | None) -> None:
        nonlocal before, after
        if at is None:
            return
        if start <= at < landed:
            before += 1
        elif landed <= at < end:
            after += 1

    signature = normalize_signature(row["signature"])
    if signature:
        for entry in errors:
            if error_signature(entry) == signature:
                count(_ts_ms(entry.get("ts")))
    test_id = str(row["signature"] or "").strip()
    for test in flaky:
        if test_id and test.get("test") == test_id:
            for run in test.get("runs") or []:
                if isinstance(run, dict):
                    count(_ts_ms(run.get("at")))
    # A ledger rotated past the window would undercount "before".
    complete = oldest is None or oldest <= start
    if not complete or before + after < EFFECT_MIN:
        effect = "insufficient"
    else:
        effect = "effective" if after < before else "not-effective"
    return {"effect": effect, "effect_before": before, "effect_after": after}


def _read_plan_meta(workspace: str, rel_path: str) -> dict[str, Any] | bool | None:
    """A ledger row's plan meta: None when the plan is gone (or lies outside
    this workspace, which is never read), False when it is there but has no
    readable plan-meta."""
    from navide_plugin_sdk.plan_meta import parse_plan_meta

    if not rel_path:
        return None
    base = os.path.realpath(workspace)
    path = os.path.realpath(os.path.join(base, rel_path))
    if not path.startswith(base + os.sep) or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            meta = parse_plan_meta(handle.read())
    except OSError:
        return None
    return meta if meta is not None else False


_service: EvolveService | None = None


def get_service() -> EvolveService:
    global _service
    if _service is None:
        from . import app

        _service = EvolveService(app.workspace_databases, limits=lambda: app.ui_settings_store.get())
    return _service


async def shutdown() -> None:
    global _service
    if _service is not None:
        service, _service = _service, None
        await service.close()
