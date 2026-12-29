"""Anonymous usage statistics and crash reports, sent only with consent.

Plan q27-b-c_7fb455. Two switches, both off by default: ``usage_enabled``
(one bucketed summary a week) and ``crash_enabled`` (one entry per crash
group a day). Off, nothing here runs: no task, no outbox, no HTTP client.
This is the only module that sends them; the local statistics module
(usage_stats) never touches the network.

What leaves is built by :func:`usage_body` / :func:`crash_body` as UTF-8
bytes and frozen before it is sent, so the preview the user reads is the very
string that is POSTed. Only counts in fixed buckets, fixed ids and fixed
codes leave: never a message, path, workspace, pane, account or host name.

State lives in the global db kv: :data:`SETTINGS_KEY` (the switches and the
random install id), :data:`STATE_KEY` (outbox, last sent), :data:`CRASH_KEY`
(the crash queue), :data:`DELETES_KEY` (the ids still to be deleted) and
:data:`EVER_ON_KEY` (whether a switch was ever on).

WS (main window only): ``telemetry.get``, ``telemetry.preview``
``{kind}``, ``telemetry.set`` ``{usage_enabled?, crash_enabled?,
delete_sent?}``, ``telemetry.delete_sent``. ``telemetry.crash_event``
``{kind, reason, exit_code, code}`` comes from Electron main's Host session
(or a main window).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import platform
import re
import sqlite3
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Callable, Protocol

from . import __version__, osplat
from .db import Database
from .ipc import make_error, make_response

log = logging.getLogger(__name__)

#: Whether the service that receives these exists yet. While False nothing here
#: connects: no send, no retry and no delete request, whatever the switches say.
#: A person's choices are still kept. Turning it on takes a new app version.
SERVICE_READY = False
BASE_URL = "https://server.navide.dev/telemetry/v1"
USER_AGENT = "navide-telemetry/1"
TIMEOUT_S = 15.0
SETTINGS_KEY = "telemetry.settings"
STATE_KEY = "telemetry.state"
CRASH_KEY = "telemetry.crash_pending"
#: Install ids whose delete request has not gone through yet, oldest first.
DELETES_KEY = "telemetry.deletes"
#: Set once a switch was on. Without it nothing here connects, a delete included.
EVER_ON_KEY = "telemetry.ever_on"
SCHEMA = 1
TICK_S = 6 * 3600.0
CRASH_DELAY_S = 60.0
CRASH_MAX_ENTRIES = 50
CRASH_MAX_AGE_DAYS = 30
CRASH_MAX_COUNT = 10000
MAP_MAX_KEYS = 64

BUCKETS = ("0", "1-9", "10-49", "50-199", "200+")
ERROR_GROUPS = ("timeout", "quota", "login", "other")
CRASH_KINDS = ("renderer_gone", "child_process_gone", "backend_exit", "main_uncaught")
CRASH_REASONS = ("clean-exit", "abnormal-exit", "killed", "crashed", "oom", "launch-failed",
                 "integrity-failure", "memory-eviction")
#: Shown by the preview before any crash happened; never sent as such.
SAMPLE_CRASH = {"kind": "renderer_gone", "reason": "crashed", "exit_code": 0, "code": "other"}

_MAP_KEY = re.compile(r"[a-z_]{1,40}")
_CRASH_CODE = re.compile(r"[a-z0-9_.]{1,64}")
_INT32 = (-(2**31), 2**31 - 1)
#: The same table as usage_stats.ERROR_GROUPS, for when that module is absent.
_ERROR_WORDS = (
    ("timeout", ("timeout", "timed_out", "timedout")),
    ("quota", ("quota", "rate_limit", "ratelimit", "usage_limit")),
    ("login", ("login", "auth", "expired", "unauthorized")),
)


def bucket(n: int) -> str:
    if n <= 0:
        return "0"
    if n < 10:
        return "1-9"
    if n < 50:
        return "10-49"
    if n < 200:
        return "50-199"
    return "200+"


def encode(obj: dict[str, Any]) -> str:
    """The one serialisation of a payload; its UTF-8 bytes are what is sent."""
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False)


def _fallback_error_group(code: str) -> str:
    text = str(code or "").lower()
    for group, words in _ERROR_WORDS:
        if any(word in text for word in words):
            return group
    return "other"


def _local_ts(day: date) -> float:
    return datetime(day.year, day.month, day.day).timestamp()


def last_completed_week(today: date) -> date:
    """The Monday of the last week (Monday to Sunday) that has ended."""
    return today - timedelta(days=today.weekday() + 7)


def app_info() -> dict[str, str]:
    os_name = {"darwin": "macos", "win32": "windows"}.get(osplat.platform_id, "linux")
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    channel = "beta" if "-" in __version__ else "stable"
    return {"version": __version__, "channel": channel, "os": os_name, "arch": arch}


# ── sources (a seam: tests pass their own) ────────────────────────────────


class Sources:
    """Where the weekly counts come from: the global db and the error ledger."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def _usage_stats(self) -> Any:
        try:
            return importlib.import_module(f"{__package__}.usage_stats")
        except ImportError:
            return None

    def _rows(self, sql: str, params: tuple[Any, ...]) -> list[Any]:
        try:
            with self._db.transaction() as cur:
                return cur.execute(sql, params).fetchall()
        except sqlite3.Error:
            return []

    def features(self, first: date, last: date) -> dict[str, int]:
        module = self._usage_stats()
        if module is None or not self._rows(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'feature_use'", ()):
            return {}
        rows = self._rows("SELECT feature, SUM(count) FROM feature_use WHERE day >= ? AND day <= ?"
                          " GROUP BY feature", (first.isoformat(), last.isoformat()))
        counts = {r[0]: int(r[1] or 0) for r in rows}
        return {f: counts.get(f, 0) for f in module.FEATURES}

    def cli(self, start: float, end: float) -> dict[str, int]:
        rows = self._rows("SELECT vendor, COUNT(*) FROM usage_calls WHERE ts >= ? AND ts < ? GROUP BY vendor",
                          (int(start), int(end)))
        return {str(r[0]): int(r[1] or 0) for r in rows}

    def panes(self, start: float, end: float) -> int:
        rows = self._rows("SELECT COUNT(DISTINCT pane) FROM pane_sessions WHERE last_ts >= ? AND last_ts < ?"
                          " AND pane != ''", (int(start), int(end)))
        return int(rows[0][0] or 0) if rows else 0

    def error_codes(self, start: float, end: float) -> list[str]:
        from . import error_ledger

        out = []
        for entry in error_ledger.get().read(limit=100000):
            if entry.get("level") != "error":
                continue
            try:
                ts = datetime.fromisoformat(str(entry.get("ts") or "")).timestamp()
            except ValueError:
                continue
            if start <= ts < end:
                out.append(str(entry.get("code") or ""))
        return out

    def error_group(self, code: str) -> str:
        module = self._usage_stats()
        group = getattr(module, "error_group", None) if module is not None else None
        result = group(code) if callable(group) else _fallback_error_group(code)
        return result if result in ERROR_GROUPS else "other"


def _count_map(counts: dict[str, int]) -> dict[str, str]:
    keys = sorted(k for k in counts if _MAP_KEY.fullmatch(k))[:MAP_MAX_KEYS]
    return {k: bucket(counts[k]) for k in keys}


def usage_body(sources: Any, install_id: str, week: date) -> str:
    end_day = week + timedelta(days=7)
    start, end = _local_ts(week), _local_ts(end_day)
    errors = dict.fromkeys(ERROR_GROUPS, 0)
    for code in sources.error_codes(start, end):
        errors[sources.error_group(code)] += 1
    return encode({
        "schema": SCHEMA,
        "install_id": install_id,
        "week": week.isoformat(),
        "app": app_info(),
        "features": _count_map(sources.features(week, week + timedelta(days=6))),
        "cli": _count_map(sources.cli(start, end)),
        "panes": bucket(sources.panes(start, end)),
        "errors": {g: bucket(errors[g]) for g in ERROR_GROUPS},
    })


def crash_body(install_id: str, entry: dict[str, Any]) -> str:
    info = app_info()
    return encode({
        "schema": SCHEMA,
        "install_id": install_id,
        "day": entry["day"],
        "app": {"version": info["version"], "os": info["os"], "arch": info["arch"]},
        "kind": entry["kind"],
        "reason": entry["reason"],
        "exit_code": entry["exit_code"],
        "code": entry["code"],
        "count": entry["count"],
    })


def clean_crash_event(payload: Any) -> dict[str, Any] | None:
    """The four fields of a crash event in their allowed forms; None for an
    unknown kind."""
    if not isinstance(payload, dict) or payload.get("kind") not in CRASH_KINDS:
        return None
    reason = payload.get("reason")
    exit_code = payload.get("exit_code")
    if isinstance(exit_code, bool) or not isinstance(exit_code, int):
        exit_code = 0
    code = str(payload.get("code") or "").lower().replace("-", "_")
    return {
        "kind": payload["kind"],
        "reason": reason if reason in CRASH_REASONS else "other",
        "exit_code": min(max(exit_code, _INT32[0]), _INT32[1]),
        "code": code if _CRASH_CODE.fullmatch(code) else "other",
    }


# ── transport ─────────────────────────────────────────────────────────────


class Transport(Protocol):
    async def post(self, path: str, body: bytes) -> int: ...

    async def delete(self, path: str) -> int: ...


class HttpTransport:
    """HTTPS only, no auth, no cookies, no redirects."""

    def __init__(self, base_url: str = BASE_URL) -> None:
        if not base_url.lower().startswith("https://"):
            raise ValueError("telemetry base URL must be https")
        self._base = base_url.rstrip("/")

    async def _request(self, method: str, path: str, body: bytes | None) -> int:
        import httpx

        from .http_ssl import default_ssl_context

        headers = {"User-Agent": USER_AGENT}
        if body is not None:
            headers["Content-Type"] = "application/json"
        async with httpx.AsyncClient(verify=await default_ssl_context(), timeout=TIMEOUT_S,
                                     follow_redirects=False, trust_env=False) as client:
            response = await client.request(method, self._base + path, content=body, headers=headers)
            return response.status_code

    async def post(self, path: str, body: bytes) -> int:
        return await self._request("POST", path, body)

    async def delete(self, path: str) -> int:
        return await self._request("DELETE", path, None)


def _ok(status: int) -> bool:
    return 200 <= status < 300


def _rejected(status: int) -> bool:
    """Schema rejected or too large: that body is dropped, never retried."""
    return status in (400, 413)


# ── the service ───────────────────────────────────────────────────────────


def turned_on_unsent(key: str, value: Any) -> bool:
    """Whether setting ``key`` to ``value`` turns a switch on while nothing is
    sent yet: the card that asks the user says so."""
    return not SERVICE_READY and value is True and key in ("telemetry.usage_enabled", "telemetry.crash_enabled")


class Telemetry:
    def __init__(self, db: Database, *, transport_factory: Callable[[], Transport] = HttpTransport,
                 sources: Any = None, now: Callable[[], float] = time.time,
                 today: Callable[[], date] | None = None) -> None:
        self._db = db
        self._factory = transport_factory
        self._transport: Transport | None = None
        self.sources = sources if sources is not None else Sources(db)
        self._now = now
        self._today = today or (lambda: datetime.now().date())
        self._lock = asyncio.Lock()
        self._loop_task: asyncio.Task[None] | None = None
        self._crash_task: asyncio.Task[None] | None = None
        self._logged_rejects: set[str] = set()

    # ── stored state ──────────────────────────────────────────────────

    def _get(self, key: str, default: Any) -> Any:
        value = self._db.kv_get(key, None)
        return value if isinstance(value, type(default)) else default

    def _put(self, key: str, value: Any) -> None:
        self._db.kv_set(key, value, now=int(self._now()))

    def settings(self) -> dict[str, Any]:
        raw = self._get(SETTINGS_KEY, {})
        return {"usage_enabled": raw.get("usage_enabled") is True,
                "crash_enabled": raw.get("crash_enabled") is True,
                "install_id": raw.get("install_id") if isinstance(raw.get("install_id"), str) else None}

    def state(self) -> dict[str, Any]:
        raw = self._get(STATE_KEY, {})
        return {"outbox": raw.get("outbox"), "consent_outbox": raw.get("consent_outbox"),
                "last_sent": raw.get("last_sent"), "sent_week": raw.get("sent_week"),
                "delete_pending": raw.get("delete_pending"), "service_seen": raw.get("service_seen") is True}

    def _crash_queue(self) -> list[dict[str, Any]]:
        cutoff = (self._today() - timedelta(days=CRASH_MAX_AGE_DAYS)).isoformat()
        return [e for e in self._get(CRASH_KEY, []) if isinstance(e, dict) and str(e.get("day")) >= cutoff]

    def _ever_on(self) -> bool:
        """Whether a switch was ever on here. Up to 0.2.59 that was not written
        down: one that is on, something sent, or the delete it left waiting
        (its window offered that only then) tells."""
        current, state = self.settings(), self.state()
        return (self._get(EVER_ON_KEY, False) or current["usage_enabled"] or current["crash_enabled"]
                or state["last_sent"] is not None or bool(state["delete_pending"]))

    def _deletes(self) -> list[str]:
        """The ids still to be deleted; none where no switch was ever on. Up to
        0.2.59 there was room for one, in the state."""
        if not self._ever_on():
            return []
        waiting = [self.state()["delete_pending"], *self._get(DELETES_KEY, [])]
        return list(dict.fromkeys(i for i in waiting if isinstance(i, str) and i))

    def _put_deletes(self, ids: list[str]) -> None:
        self._put(EVER_ON_KEY, True)
        self._put(DELETES_KEY, ids)
        if self.state()["delete_pending"]:
            self._put(STATE_KEY, {**self.state(), "delete_pending": None})

    def install_id(self) -> str:
        """The install id, made on first need."""
        current = self.settings()
        if current["install_id"]:
            return current["install_id"]
        current["install_id"] = str(uuid.uuid4())
        self._put(SETTINGS_KEY, current)
        return current["install_id"]

    def _week(self) -> date:
        return last_completed_week(self._today())

    def _pending_crashes(self) -> list[dict[str, Any]]:
        return [e for e in self._crash_queue() if e["count"] > e.get("sent_count", 0)]

    def _freeze_usage(self, slot: str = "outbox") -> dict[str, Any]:
        """The last completed week's body in ``slot``, built and stored the
        first time it is needed and never rebuilt after: what is previewed is
        what is sent. "consent_outbox" holds the one shown before the switch
        is on."""
        week = self._week().isoformat()
        stored = self.state()[slot]
        if isinstance(stored, dict) and stored.get("week") == week:
            return stored
        body = usage_body(self.sources, self.install_id(), self._week())
        # Checked again under the db lock: a preview and a send racing keep
        # whichever body was stored first.
        with self._db.transaction():
            state = self.state()
            stored = state[slot]
            if isinstance(stored, dict) and stored.get("week") == week:
                return stored
            stored = {"week": week, "body": body}
            self._put(STATE_KEY, {**state, slot: stored})
            return stored

    def _freeze_crashes(self) -> list[dict[str, Any]]:
        """Store the body of every entry waiting to be sent that has none yet."""
        with self._db.transaction():
            queue = self._crash_queue()
            if any(e["count"] > e.get("sent_count", 0) and not e.get("body") for e in queue):
                install_id = self.install_id()
                for entry in queue:
                    if entry["count"] > entry.get("sent_count", 0) and not entry.get("body"):
                        entry["body"] = crash_body(install_id, entry)
                self._put(CRASH_KEY, queue)
            return queue

    # ── answers for the window ────────────────────────────────────────

    def status(self) -> dict[str, Any]:
        current, state = self.settings(), self.state()
        last = state["last_sent"]
        week = self._week()
        next_week = week + timedelta(days=7) if state["sent_week"] == week.isoformat() else week
        return {
            "usage_enabled": current["usage_enabled"],
            "crash_enabled": current["crash_enabled"],
            "last_sent": {"kind": last["kind"], "at": last["at"]} if isinstance(last, dict) else None,
            # The day the next weekly summary can go: the Monday after its week.
            "next_usage_send_day": (next_week + timedelta(days=7)).isoformat()
            if SERVICE_READY and current["usage_enabled"] else None,
            "delete_pending": bool(self._deletes()),
            "service_ready": SERVICE_READY,
            "pending_crash_count": len(self._pending_crashes()) if current["crash_enabled"] else 0,
        }

    def last_sent_body(self) -> str | None:
        last = self.state()["last_sent"]
        return last.get("body") if isinstance(last, dict) else None

    def preview(self, kind: str) -> dict[str, Any]:
        """Exactly what would be POSTed next for ``kind``, frozen on first
        need. With usage off it is the body turning it on will send."""
        if kind == "usage":
            if self.settings()["usage_enabled"]:
                return {"body": self._freeze_usage()["body"], "frozen": True}
            return {"body": self._freeze_usage("consent_outbox")["body"], "frozen": False}
        if self.settings()["crash_enabled"]:
            pending = [e for e in self._freeze_crashes() if e["count"] > e.get("sent_count", 0)]
            if pending:
                return {"body": pending[0]["body"], "frozen": True}
        sample = {**SAMPLE_CRASH, "day": self._today().isoformat(), "count": 1}
        return {"body": crash_body(self.install_id(), sample), "frozen": False}

    # ── switches ──────────────────────────────────────────────────────

    async def set(self, *, usage_enabled: bool | None = None, crash_enabled: bool | None = None,
                  delete_sent: bool = False) -> dict[str, Any]:
        for value in (usage_enabled, crash_enabled):
            if value is not None and not isinstance(value, bool):
                raise ValueError("usage_enabled and crash_enabled must be true or false")
        if usage_enabled or crash_enabled or self._ever_on():
            self._put(EVER_ON_KEY, True)
        current = self.settings()
        if usage_enabled is not None:
            current["usage_enabled"] = usage_enabled
        if crash_enabled is not None:
            current["crash_enabled"] = crash_enabled
            if not crash_enabled:
                # Off means not stored at all, the queue included.
                self._put(CRASH_KEY, [])
        if (current["usage_enabled"] or current["crash_enabled"]) and not current["install_id"]:
            current["install_id"] = str(uuid.uuid4())
        self._put(SETTINGS_KEY, current)
        state = self.state()
        if usage_enabled is False:
            self._put(STATE_KEY, {**state, "outbox": None, "consent_outbox": None})
        elif usage_enabled is True:
            # The body the user read in the consent dialog is the one sent.
            consent = state["consent_outbox"]
            if isinstance(consent, dict) and consent.get("week") == self._week().isoformat():
                self._put(STATE_KEY, {**state, "outbox": consent, "consent_outbox": None})
        self._reconcile()
        if delete_sent:
            await self.delete_sent()
        return self.status()

    # ── crash events ──────────────────────────────────────────────────

    def record_crash(self, payload: Any) -> bool:
        """Queue one crash event; False when it was not stored (switch off or
        not a crash event)."""
        if not self.settings()["crash_enabled"]:
            return False
        event = clean_crash_event(payload)
        if event is None:
            return False
        day = self._today().isoformat()
        with self._db.transaction():
            self._store_crash(day, event)
        self._schedule_crash_send()
        return True

    def _store_crash(self, day: str, event: dict[str, Any]) -> None:
        queue = self._crash_queue()
        for entry in queue:
            if entry["day"] == day and all(entry[k] == event[k] for k in event):
                entry["count"] = min(entry["count"] + 1, CRASH_MAX_COUNT)
                entry["body"] = None
                break
        else:
            queue.append({"day": day, **event, "count": 1, "sent_count": 0, "body": None})
        if len(queue) > CRASH_MAX_ENTRIES:
            # Sent groups go first, then the oldest.
            queue.sort(key=lambda e: (e["count"] > e.get("sent_count", 0), e["day"]))
            queue = queue[len(queue) - CRASH_MAX_ENTRIES:]
        self._put(CRASH_KEY, queue)

    # ── sending ───────────────────────────────────────────────────────

    def _client(self) -> Transport:
        if self._transport is None:
            self._transport = self._factory()
        return self._transport

    def _log_reject(self, kind: str, status: int) -> None:
        if kind not in self._logged_rejects:
            self._logged_rejects.add(kind)
            log.warning("telemetry %s body refused by the server (HTTP %d); dropped", kind, status)

    def _remember_sent(self, kind: str, body: str) -> None:
        self._put(STATE_KEY, {**self.state(), "last_sent": {"kind": kind, "at": int(self._now()), "body": body}})

    async def send_usage(self) -> None:
        """Send the last completed week once; never an older one."""
        async with self._lock:
            if not SERVICE_READY or not self.settings()["usage_enabled"]:
                return
            week = self._week().isoformat()
            state = self.state()
            if state["sent_week"] == week:
                return
            outbox = self._freeze_usage()
            try:
                status = await self._client().post("/usage", outbox["body"].encode("utf-8"))
            except Exception as err:  # noqa: BLE001 — retried on the next tick
                log.info("telemetry usage send failed: %s", err)
                return
            if not (_ok(status) or _rejected(status)):
                return
            if _rejected(status):
                self._log_reject("usage", status)
            else:
                self._remember_sent("usage", outbox["body"])
            self._put(STATE_KEY, {**self.state(), "outbox": None, "sent_week": week})

    async def send_crashes(self) -> None:
        async with self._lock:
            if not SERVICE_READY or not self.settings()["crash_enabled"]:
                return
            queue = self._freeze_crashes()
            for entry in queue:
                if entry["count"] <= entry.get("sent_count", 0):
                    continue
                try:
                    status = await self._client().post("/crash", entry["body"].encode("utf-8"))
                except Exception as err:  # noqa: BLE001 — retried later
                    log.info("telemetry crash send failed: %s", err)
                    break
                if _ok(status):
                    self._remember_sent("crash", entry["body"])
                elif _rejected(status):
                    self._log_reject("crash", status)
                else:
                    break
                self._mark_crash_sent(entry)

    def _mark_crash_sent(self, sent: dict[str, Any]) -> None:
        """Record a sent entry against the stored queue, where an event that
        arrived during the send may have raised the count (and cleared the body)."""
        with self._db.transaction():
            queue = self._crash_queue()
            for entry in queue:
                if all(entry[k] == sent[k] for k in ("day", "kind", "reason", "exit_code", "code")):
                    entry["sent_count"] = max(entry.get("sent_count", 0), sent["count"])
                    if entry.get("body") == sent["body"]:
                        entry["body"] = None
            self._put(CRASH_KEY, queue)

    async def delete_sent(self) -> bool:
        """Ask the server to delete what this install sent; a new id is used
        from now on. Retried on the next start or tick until it succeeds; before
        the service exists the id waits for it. Nothing else is kept, and not
        the id either where no switch was ever on: nothing was sent under it."""
        current = self.settings()
        if current["install_id"]:
            with self._db.transaction():
                if self._ever_on():
                    self._put_deletes([*self._deletes(), current["install_id"]])
                self._put(SETTINGS_KEY, {**current, "install_id": None})
                self._put(CRASH_KEY, [])
                self._put(STATE_KEY, {**self.state(), "outbox": None, "consent_outbox": None, "last_sent": None})
        ok = await self.retry_delete()
        self._reconcile()
        return ok

    async def retry_delete(self) -> bool:
        """Ask for every delete that waits, whatever the switches say. An id is
        let go once the server says it is done or not there. True: none is left."""
        for install_id in self._deletes() if SERVICE_READY else []:
            try:
                status = await self._client().delete(f"/installs/{install_id}")
            except Exception as err:  # noqa: BLE001 — retried later
                log.info("telemetry delete failed: %s", err)
                break
            if _ok(status) or status == 404:
                with self._db.transaction():
                    self._put_deletes([i for i in self._deletes() if i != install_id])
        return not self._deletes()

    # ── schedule ──────────────────────────────────────────────────────

    def start(self) -> None:
        if SERVICE_READY and not self.state()["service_seen"]:
            self._start_afresh()
        self._reconcile()
        if self.settings()["crash_enabled"]:
            self._schedule_crash_send()

    def _start_afresh(self) -> None:
        """The first start with a service: what piled up before it existed is
        dropped, so switches turned on back then send from the next full week.
        The deletes asked for back then stay, and go out."""
        current = self.settings()
        state = {**self.state(), "service_seen": True}
        if current["usage_enabled"] or current["crash_enabled"]:
            state.update(outbox=None, consent_outbox=None, sent_week=self._week().isoformat())
            self._put(CRASH_KEY, [])
        self._put(STATE_KEY, state)

    async def stop(self) -> None:
        for task in (self._loop_task, self._crash_task):
            if task is not None:
                task.cancel()
        self._loop_task = self._crash_task = None

    def _reconcile(self) -> None:
        """A 6 h loop while usage is on or a delete waits; none otherwise, and
        none before the service exists."""
        wanted = SERVICE_READY and (self.settings()["usage_enabled"] or bool(self._deletes()))
        if wanted and self._loop_task is None:
            self._loop_task = asyncio.get_running_loop().create_task(self._loop())
        elif not wanted and self._loop_task is not None:
            self._loop_task.cancel()
            self._loop_task = None
        if not self.settings()["crash_enabled"] and self._crash_task is not None:
            self._crash_task.cancel()
            self._crash_task = None

    async def tick(self) -> None:
        await self.retry_delete()
        await self.send_usage()

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 — the next tick tries again
                log.exception("telemetry tick failed")
            if not (self.settings()["usage_enabled"] or self._deletes()):
                self._loop_task = None
                return
            await asyncio.sleep(TICK_S)

    def _schedule_crash_send(self) -> None:
        if not SERVICE_READY:
            return
        if self._crash_task is not None and not self._crash_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def later() -> None:
            await asyncio.sleep(CRASH_DELAY_S)
            self._crash_task = None
            await self.send_crashes()

        self._crash_task = loop.create_task(later())


# ── module instance and WS handlers ───────────────────────────────────────

_instance: Telemetry | None = None


def get() -> Telemetry:
    global _instance
    if _instance is None:
        from . import app

        _instance = Telemetry(app.database)
    return _instance


def install(service: Telemetry | None) -> None:
    global _instance
    _instance = service


async def _main_only(session: Any, msg_id: str, msg_type: str) -> bool:
    from . import app

    if app.is_main_window(session):
        return True
    await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "Only a Navide main window can ask this."))
    return False


async def telemetry_get(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if not await _main_only(session, msg_id, msg_type):
        return
    service = get()
    await session.send_json(make_response(msg_id, msg_type, {**service.status(),
                                                             "last_sent_body": service.last_sent_body()}))


async def telemetry_preview(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if not await _main_only(session, msg_id, msg_type):
        return
    kind = payload.get("kind") if isinstance(payload, dict) else None
    if kind not in ("usage", "crash"):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "kind must be usage or crash"))
        return
    from .db_executor import run_in_db_thread

    await session.send_json(make_response(msg_id, msg_type, await run_in_db_thread(get().preview, kind)))


async def telemetry_set(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The user's own action in the main window's consent dialog."""
    if not await _main_only(session, msg_id, msg_type):
        return
    payload = payload if isinstance(payload, dict) else {}
    if set(payload) - {"usage_enabled", "crash_enabled", "delete_sent"} or not isinstance(
            payload.get("delete_sent", False), bool):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST",
                                           "expected {usage_enabled?, crash_enabled?, delete_sent?}"))
        return
    try:
        status = await get().set(usage_enabled=payload.get("usage_enabled"),
                                 crash_enabled=payload.get("crash_enabled"),
                                 delete_sent=payload.get("delete_sent", False))
    except ValueError as err:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", str(err)))
        return
    await session.send_json(make_response(msg_id, msg_type, status))


async def telemetry_delete_sent(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if not await _main_only(session, msg_id, msg_type):
        return
    deleted = await get().delete_sent()
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "deleted": deleted,
                                                             **get().status()}))


async def telemetry_crash_event(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """From Electron main's Host session (host.register), or a main window."""
    from . import app

    if not (getattr(session, "host_authenticated", False) or app.is_main_window(session)):
        await session.send_json(make_error(msg_id, msg_type, "UNAUTHORIZED", "Host session is not authenticated"))
        return
    if clean_crash_event(payload) is None:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST",
                                           f"kind must be one of {', '.join(CRASH_KINDS)}"))
        return
    stored = get().record_crash(payload)
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "stored": stored}))


HANDLERS = {
    "telemetry.get": telemetry_get,
    "telemetry.preview": telemetry_preview,
    "telemetry.set": telemetry_set,
    "telemetry.delete_sent": telemetry_delete_sent,
    "telemetry.crash_event": telemetry_crash_event,
}
