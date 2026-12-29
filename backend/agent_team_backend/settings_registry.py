"""The settings an agent may read and change through the settings_* MCP tools.

Plan cli-settings-mcp_9b3777. Every setting an agent can see is listed here
with its type, range, default and tier; a setting that is not listed does not
exist for an agent, so the generic UI settings document is never writable as
a whole.

Tiers:

* ``a`` — only the user's own experience and easy to change back: an agent
  changes it directly, and every change is recorded, shown in the main window
  and can be undone there with one click (settings_changes).
* ``b`` — security, other panes, cost or outside services: an agent only files
  a draft, and the user confirms it in the main window. With Guard off it is
  written at once, all but the few guard_off.asks names.
* ``c`` — trust, pairing, keys and the permission bypass: no tool changes it,
  and no value is ever returned, only that the setting exists.

A setting with ``safer`` set is tiered by direction: a change toward the safer
end (a lower cap, Guard on) is tier ``a`` whatever its tier otherwise is; a
change the other way keeps ``tier``. A setting added later without a tier is a
mistake the registry test catches; there is no default tier.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any

from . import prompt_skills

#: Read when a stored value is missing or unreadable: the setting's default.
MISSING = object()

TIERS = ("a", "b", "c")
TYPES = ("int", "bool", "enum", "limit", "list", "color", "font", "hidden")

#: Where each Settings page is, for the agent to point the user at.
_RESOURCES = "Settings → General → Resource limits"
_PLUGIN_LIMITS = "Settings → General → Resource limits → Navide plugins"
_SCHEDULER = "Settings → Scheduler"
_CHANNELS = "Settings → Channels"
_PIPELINES = "Settings → Pipelines"
_MESSAGES = "Settings → Messages"
_SECURITY = "Settings → Security"
_AGENTS = "Settings → CLI Agents"
_DEVICES = "Settings → Account → Devices"
_CREDENTIALS = "Settings → Credentials & Keys"
_LANGUAGE = "Settings → Language"
_BEHAVIOR = "Settings → General → General behavior"
_NOTIFICATIONS = "Settings → Notifications"
_VOICE = "Settings → Voice Input"
_PANE_TEXT = "Settings → Appearance → Pane text"
_PRIVACY = "Settings → System → Privacy & network"


@dataclass(frozen=True)
class Store:
    """How one setting is read and written. Both run on the event loop; a
    write raises ValueError for a value its own module refuses."""

    read: Callable[[], Awaitable[Any]]
    write: Callable[[Any], Awaitable[None]]
    #: The UI settings key when the value lives in that document (the write is
    #: then broadcast as ui.settings_changed so open windows repaint).
    ui_key: str = ""
    #: For a list: writes only what changed from the value a change was asked
    #: against to the new one, so what the user changed meanwhile stays.
    change: Callable[[Any, Any], Awaitable[None]] | None = None


@dataclass(frozen=True)
class Spec:
    key: str
    title: str
    category: str
    tier: str
    type: str
    default: Any
    description: str
    settings_path: str
    store: Store | None = None
    low: int | None = None
    high: int | None = None
    #: None is a valid value and means "no limit".
    nullable: bool = False
    #: Values meaning "no limit" besides None (0 for some caps).
    unlimited: tuple[Any, ...] = ()
    enum: tuple[str, ...] = ()
    #: A "limit" type also takes these words.
    words: tuple[str, ...] = ()
    #: "lower" / "higher" for numbers, True / False for a switch, the enum
    #: values from the safest on, or "fewer" for a list: the safer end.
    safer: Any = None
    #: Unit of an integer, for the agent: "minutes", "ms", "MB"...
    unit: str = ""
    #: The i18n key of the row's label in Settings, for the main window's notice.
    label_key: str = ""
    aliases: tuple[str, ...] = field(default=())


# ── stores ────────────────────────────────────────────────────────────────


def _ui(key: str) -> Store:
    async def read() -> Any:
        from . import app
        from .db_executor import run_in_db_thread

        doc = await run_in_db_thread(app.ui_settings_store.get)
        return doc.get(key, MISSING)

    async def write(value: Any) -> None:
        from . import app
        from .db_executor import run_in_db_thread
        from .ipc import make_event

        # None deletes the key: the setting reads its default again.
        delta = await run_in_db_thread(app.ui_settings_store.set, {key: value})
        if delta:
            await app.broadcast(make_event("ui.settings_changed", {"settings": delta}))

    return Store(read=read, write=write, ui_key=key)


def _live_cli_mode() -> Store:
    """The cap mode; unset, it is manual when a cap number is stored (as the
    Settings page and auto_reclaim read it)."""
    base = _ui("agentTeam.resources.maxLiveClisMode")

    async def read() -> Any:
        from . import app
        from .db_executor import run_in_db_thread

        doc = await run_in_db_thread(app.ui_settings_store.get)
        mode = doc.get(base.ui_key)
        if mode in ("auto", "manual", "unlimited"):
            return mode
        return "manual" if doc.get("agentTeam.resources.maxLiveClis") is not None else "auto"

    return Store(read=read, write=base.write, ui_key=base.ui_key)


def _ui_flag(key: str) -> Store:
    """A switch the Settings page stores as '1' / '0' rather than a JSON
    boolean; read the way the window reads it (anything but an explicit off is
    on), and written the way its toggle writes it."""
    base = _ui(key)

    async def read() -> Any:
        raw = await base.read()
        if raw is MISSING or isinstance(raw, bool):
            return raw
        return not (raw == 0 or raw in ("0", "false"))

    async def write(value: Any) -> None:
        await base.write(None if value is None else ("1" if value else "0"))

    return Store(read=read, write=write, ui_key=key)


def _share_open_notify() -> Store:
    async def read() -> Any:
        from . import app
        from .channels.store import KV_SHARE_OPEN_NOTIFY
        from .db_executor import run_in_db_thread

        return bool(await run_in_db_thread(app.database.kv_get, KV_SHARE_OPEN_NOTIFY, True))

    async def write(value: Any) -> None:
        from . import app
        from .channels import get_manager
        from .channels.store import KV_SHARE_OPEN_NOTIFY
        from .db_executor import run_in_db_thread

        manager = get_manager()
        if manager is not None:
            await run_in_db_thread(manager.store.set_share_open_notify, bool(value))
        else:
            await run_in_db_thread(
                lambda: app.database.kv_set(KV_SHARE_OPEN_NOTIFY, bool(value), now=int(time.time()))
            )

    return Store(read=read, write=write)


def _scheduler(name: str) -> Store:
    async def read() -> Any:
        from . import scheduler

        return (await scheduler.get_service().settings())[name]

    async def write(value: Any) -> None:
        from . import scheduler

        try:
            await scheduler.get_service().set_settings({name: value})
        except scheduler.JobInvalid as err:
            raise ValueError(str(err)) from err

    return Store(read=read, write=write)


def _pipeline(name: str) -> Store:
    async def read() -> Any:
        from . import app, pipeline_limits
        from .db_executor import run_in_db_thread

        return (await run_in_db_thread(pipeline_limits.read, app.database))[name]

    async def write(value: Any) -> None:
        from . import app, pipeline_limits
        from .db_executor import run_in_db_thread

        try:
            await run_in_db_thread(pipeline_limits.save, app.database, {name: value})
        except pipeline_limits.LimitsInvalid as err:
            raise ValueError(str(err)) from err

    return Store(read=read, write=write)


def _chat_rate() -> Store:
    async def read() -> Any:
        from . import app
        from .channels.store import KV_CHAT_RATE_MAX
        from .db_executor import run_in_db_thread

        value = await run_in_db_thread(app.database.kv_get, KV_CHAT_RATE_MAX, None)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else None

    async def write(value: Any) -> None:
        from . import app
        from .channels import get_manager
        from .channels.store import KV_CHAT_RATE_MAX
        from .db_executor import run_in_db_thread

        manager = get_manager()
        if manager is not None:
            await run_in_db_thread(manager.store.set_chat_rate_max, value)
        else:
            await run_in_db_thread(
                lambda: app.database.kv_set(KV_CHAT_RATE_MAX, value, now=int(time.time()))
            )

    return Store(read=read, write=write)


def _retention() -> Store:
    async def read() -> Any:
        from . import app
        from .db_executor import run_in_db_thread

        return await run_in_db_thread(app.agent_message_log.retention_days)

    async def write(value: Any) -> None:
        from . import app
        from .db_executor import run_in_db_thread

        await run_in_db_thread(
            lambda: app.agent_message_log.set_retention_days(value, now=int(time.time() * 1000))
        )
        # A shorter retention applies at once, as when the user saves it.
        asyncio.create_task(app.purge_expired_messages())

    return Store(read=read, write=write)


def _telemetry(name: str) -> Store:
    """One of the two consent switches in telemetry.settings."""

    async def read() -> Any:
        from . import telemetry
        from .db_executor import run_in_db_thread

        return (await run_in_db_thread(telemetry.get().settings))[name]

    async def write(value: Any) -> None:
        from . import telemetry

        await telemetry.get().set(**{name: value})

    return Store(read=read, write=write)


def _trust_refresh() -> Store:
    """Main's "Marketplace trust refresh" switch, over the Host socket; a read
    without a Host raises, so the value shows as unavailable."""

    async def read() -> Any:
        from . import marketplace_trust_refresh

        return await marketplace_trust_refresh.request("get")

    async def write(value: Any) -> None:
        from . import marketplace_trust_refresh

        await marketplace_trust_refresh.request("set", value)

    return Store(read=read, write=write)


def _yolo() -> Store:
    """The permission bypass switch, stored as "1" / "0" as the Settings page
    writes it; unset it is on."""
    base = _ui("agentTeam.yolo")

    async def read() -> Any:
        raw = await base.read()
        return raw if raw is MISSING else raw != "0"

    async def write(value: Any) -> None:
        await base.write("1" if value else "0")

    return Store(read=read, write=write, ui_key=base.ui_key)


#: The CLIs a per-CLI permission key may name (agentTeam.cliPermission.<cli>).
_CLI_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


def _cli_permission(key: str) -> Store:
    """One CLI's own permission mode; "inherit" is no override, so it is
    stored as no key at all, as the Settings page does."""
    base = _ui(key)

    async def read() -> Any:
        return await base.read()

    async def write(value: Any) -> None:
        await base.write(None if value == "inherit" else value)

    return Store(read=read, write=write, ui_key=key)


def _no_cli() -> Store:
    async def read() -> Any:
        return MISSING

    async def write(value: Any) -> None:
        raise ValueError("name the CLI: agentTeam.cliPermission.<cli>")

    return Store(read=read, write=write)


def _guard_allow_prefixes() -> Store:
    """Guard's terminal allow prefixes. A change adds the ones it added and
    drops the ones it dropped; any other prefix is left as it is."""

    async def read() -> Any:
        from .db_executor import run_in_db_thread
        from .guard import runtime

        return list(await run_in_db_thread(lambda: runtime.store().terminal_settings().allow_prefixes))

    async def change(before: Any, after: Any) -> None:
        from .db_executor import run_in_db_thread
        from .guard import runtime

        added = [p for p in after if p not in before]
        removed = {p for p in before if p not in after}

        def apply() -> None:
            store = runtime.store()
            rows = [r for r in store.terminal_patterns() if r["kind"] == "allow"]
            for row in rows:
                if row["pattern"] in removed:
                    store.terminal_remove_pattern(row["id"])
            have = {r["pattern"] for r in rows}
            for pattern in added:
                if pattern not in have:
                    store.terminal_add_pattern("allow", pattern)

        await run_in_db_thread(apply)

    async def write(value: Any) -> None:
        await change(await read(), value)

    return Store(read=read, write=write, change=change)


def _guard() -> Store:
    async def read() -> Any:
        from .db_executor import run_in_db_thread
        from .guard import runtime

        return await run_in_db_thread(lambda: runtime.store().master_enabled())

    async def write(value: Any) -> None:
        from . import folder_start
        from .db_executor import run_in_db_thread
        from .guard import runtime

        await folder_start.switch_guard(
            bool(value), lambda: run_in_db_thread(lambda: runtime.store().set_enabled(bool(value))))

    return Store(read=read, write=write)


def _quota_policy() -> Store:
    async def read() -> Any:
        from . import app

        return app.quota_failover.policy_mode()

    async def write(value: Any) -> None:
        from . import app

        await app.quota_failover.set_policy(value)

    return Store(read=read, write=write)


def _usage_refresh() -> Store:
    """Seconds, stored as a number; offered as the window's four choices."""
    base = _ui("agentTeam.usageBadge.refreshSec")

    async def read() -> Any:
        raw = await base.read()
        return str(raw) if isinstance(raw, int) and not isinstance(raw, bool) else raw

    async def write(value: Any) -> None:
        await base.write(None if value is None else int(value))

    return Store(read=read, write=write, ui_key=base.ui_key)


def _live_cli_cap() -> Store:
    """The live CLI cap as the window's one field shows it: "auto",
    "unlimited" or a number (manual mode)."""
    mode = _live_cli_mode()
    number = _ui("agentTeam.resources.maxLiveClis")

    async def read() -> Any:
        current = await mode.read()
        if current != "manual":
            return current
        value = await number.read()
        return 40 if value is MISSING else value

    async def write(value: Any) -> None:
        if isinstance(value, int) and not isinstance(value, bool):
            await number.write(value)
            await mode.write("manual")
        else:
            await mode.write(value)

    return Store(read=read, write=write)


def _guard_commands() -> Store:
    async def read() -> Any:
        from .db_executor import run_in_db_thread
        from .guard import runtime

        return await run_in_db_thread(lambda: runtime.store().commands_enabled())

    async def write(value: Any) -> None:
        from .db_executor import run_in_db_thread
        from .guard import runtime

        await run_in_db_thread(lambda: runtime.store().set_commands_enabled(bool(value)))

    return Store(read=read, write=write)


def _guard_switch(name: str) -> Store:
    async def read() -> Any:
        from .db_executor import run_in_db_thread
        from .guard import runtime

        return await run_in_db_thread(lambda: runtime.store().switch_enabled(name))

    async def write(value: Any) -> None:
        from .db_executor import run_in_db_thread
        from .guard import runtime

        await run_in_db_thread(lambda: runtime.store().set_switch(name, bool(value)))

    return Store(read=read, write=write)


# ── the registry ──────────────────────────────────────────────────────────


def _resource(key: str, title: str, tier: str, type_: str, default: Any, description: str,
              **extra: Any) -> Spec:
    return Spec(key=key, title=title, category="resources", tier=tier, type=type_, default=default,
                description=description, settings_path=_RESOURCES, store=_ui(key), **extra)


def _plugin_limit(name: str, title: str, default: Any, low: int, high: int, *,
                  auto: bool = False, unit: str = "") -> Spec:
    key = f"agentTeam.plugins.{name}"
    return Spec(
        key=key, title=title, category="plugin-limits", tier="b", type="limit", default=default,
        description=f"{title}: a whole number {low}–{high}, \"unlimited\""
                    + (', or "auto" (sized from this machine\'s memory)' if auto else "")
                    + ". Lowering it is applied at once; raising it needs the user's confirmation while guard.enabled is "
                      "on, and is applied at once while it is off.",
        settings_path=_PLUGIN_LIMITS, store=_ui(key), low=low, high=high,
        words=("auto", "unlimited") if auto else ("unlimited",), unlimited=("unlimited",),
        safer="lower", unit=unit,
    )


def _pane_text_specs() -> list[Spec]:
    """Pane text: conversation text (the rich view) and code & terminal text.
    The window reads the same keys; unset follows the theme."""
    specs = []
    for group, title, size, where in (
        ("chat", "Conversation text", 14, "the conversation in a pane's Formatted view"),
        ("code", "Code and terminal text", 12, "the Terminal tab and code in the Formatted view"),
    ):
        specs += [
            Spec(f"paneText.{group}.fontSize", f"{title} size", "appearance", "a", "int", size,
                 f"Font size in pixels of {where}.", _PANE_TEXT, _ui(f"paneText.{group}.fontSize"),
                 low=1, high=200),
            Spec(f"paneText.{group}.fontFamily", f"{title} font", "appearance", "a", "font", None,
                 f"Font family name of {where}. null uses the default font.",
                 _PANE_TEXT, _ui(f"paneText.{group}.fontFamily"), nullable=True),
            Spec(f"paneText.{group}.color", f"{title} color", "appearance", "a", "color", None,
                 f"Text colour of {where}"
                 + (" (a CLI's own coloured text keeps its colours)" if group == "code" else "")
                 + ". null follows the theme.",
                 _PANE_TEXT, _ui(f"paneText.{group}.color"), nullable=True),
            Spec(f"paneText.{group}.background", f"{title} background", "appearance", "a", "color", None,
                 f"Background colour of {where}. null follows the theme.",
                 _PANE_TEXT, _ui(f"paneText.{group}.background"), nullable=True),
        ]
    return specs


def _build() -> list[Spec]:
    from . import pipeline_graph, scheduler
    from .agent_message_log import DEFAULT_RETENTION_DAYS, MAX_RETENTION_DAYS
    from .disk_monitor import DISK_FREE_DEFAULT_GB, DISK_FREE_MAX_GB, DISK_FREE_MIN_GB
    from .resource_limits import (
        ARENA_MAX_CANDIDATES_DEFAULT,
        EVOLVE_RECLAIM_DEFAULT_MINUTES,
        EVOLVE_RECLAIM_MAX_MINUTES,
        FILE_TREE_BATCH_DEFAULT,
        STUCK_CHILD_TIMEOUT_DEFAULT_MINUTES,
        STUCK_CHILD_TIMEOUT_MAX_MINUTES,
        TEST_WORKERS_MAX,
    )

    every_low = scheduler.MIN_EVERY_MS
    every_high = scheduler.EVERY_CEILING_MS
    specs = [
        # ── tier a: the user's own experience ─────────────────────────────
        _resource("agentTeam.resources.stuckChildTimeout", "Stuck process notice", "a", "int",
                  STUCK_CHILD_TIMEOUT_DEFAULT_MINUTES,
                  "Minutes a process a pane started may make no CPU progress before the pane is told "
                  "(Navide never stops it). 0 turns the notice off.",
                  low=0, high=STUCK_CHILD_TIMEOUT_MAX_MINUTES, unit="minutes"),
        _resource("agentTeam.limits.testMaxWorkers", "Test worker cap", "a", "int", 0,
                  "Most test workers a new pane's test runner starts. 0 is no cap.",
                  low=0, high=TEST_WORKERS_MAX),
        _resource("agentTeam.resources.deferHeavyJobs", "Defer heavy scheduled jobs", "a", "bool", True,
                  "Hold heavy scheduled jobs while memory is short, and run them when it recovers."),
        _resource("agentTeam.resources.monitor", "Resource monitor", "a", "bool", True,
                  "Show memory pressure in the status bar."),
        _resource("agentTeam.resources.snapshot", "Resource snapshot", "a", "bool", True,
                  "Keep a snapshot of what used memory when pressure rises."),
        _resource("agentTeam.resources.alerts", "Resource alerts", "a", "bool", True,
                  "Notify when memory pressure gets high."),
        _resource("agentTeam.limits.trackDetachedServers", "Track servers left running", "a", "bool", True,
                  "Mark each new pane so a server it leaves running can be listed."),
        _resource("agentTeam.limits.fileTreeBatchSize", "File tree batch size", "a", "int",
                  FILE_TREE_BATCH_DEFAULT,
                  "Entries one file-tree listing loads at a time. 0 loads a folder whole.",
                  low=0, high=2**31 - 1),
        Spec("agentTeam.voiceInputEnabled", "Voice input", "voice", "a", "bool", False,
             "Hold the dictation shortcut to speak into the focused pane; speech is transcribed on this "
             "computer and nothing is sent until the user presses Enter.",
             _VOICE, _ui("agentTeam.voiceInputEnabled")),
        Spec("agentTeam.voiceRecordingMode", "Recording mode", "voice", "a", "enum", "hold-tap",
             "How the dictation shortcut records: hold-tap (hold to talk, a quick tap keeps recording "
             "until the next press), hold (hold only) or toggle (press to start, press again to stop).",
             _VOICE, _ui("agentTeam.voiceRecordingMode"), enum=("hold-tap", "hold", "toggle")),
        Spec("agentTeam.voiceChineseScript", "Chinese output", "voice", "a", "enum", "hant-tw",
             "Script dictated Chinese is converted to: hant-tw (Traditional, Taiwan), hans (Simplified) "
             "or none (as transcribed).",
             _VOICE, _ui("agentTeam.voiceChineseScript"), enum=("hant-tw", "hans", "none")),
        # ── tier b: other panes, cost, security ───────────────────────────
        # Each turns off a reminder or an alert, so the user confirms it.
        _resource("agentTeam.resources.diskFreeGb", "Low disk space alert", "b", "limit", DISK_FREE_DEFAULT_GB,
                  "Free space, in GB, below which a workspace or temp disk is reported. "
                  '"unlimited" turns the alert off.',
                  low=DISK_FREE_MIN_GB, high=DISK_FREE_MAX_GB, words=("unlimited",), unlimited=("unlimited",),
                  unit="GB"),
        Spec("agentTeam.systemNotifyEnabled", "System notifications", "notifications", "b", "bool", True,
             "Show a system notification when a pane finishes or needs an answer while Navide is in "
             "the background.", _NOTIFICATIONS, _ui("agentTeam.systemNotifyEnabled")),
        Spec("agentTeam.voiceReadbackEnabled", "Read replies aloud", "voice", "b", "bool", False,
             "Speak a short notice when a pane marked for read-aloud finishes or needs an answer.",
             _VOICE, _ui("agentTeam.voiceReadbackEnabled")),
        _resource("agentTeam.limits.arenaMaxCandidates", "Models per comparison", "b", "int",
                  ARENA_MAX_CANDIDATES_DEFAULT,
                  "Most models one comparison (and one cli_multi_ask) may line up; each gets its own pane. "
                  "0 is no limit. Lowering it is applied at once.",
                  low=0, high=2**31 - 1, unlimited=(0,), safer="lower"),
        _resource("agentTeam.resources.autoReclaim", "Reclaim idle CLIs automatically", "b", "bool", True,
                  "Reclaim idle CLI panes when memory is short. It acts on every pane, not only yours."),
        _resource("agentTeam.resources.idleMinutes", "Idle minutes before reclaim", "b", "int", 10,
                  "Minutes a pane must be idle before automatic reclaim may take it.",
                  low=1, high=1440, unit="minutes"),
        replace(
            _resource("agentTeam.resources.maxLiveClisMode", "Live CLI cap mode", "b", "enum", "auto",
                      "How the live CLI cap is set: auto (from this machine's memory), manual or unlimited.",
                      enum=("auto", "manual", "unlimited")),
            store=_live_cli_mode(),
        ),
        _resource("agentTeam.resources.maxLiveClis", "Live CLI cap", "b", "int", 40,
                  "Most CLI panes kept running when the cap mode is manual; past it the idlest is reclaimed.",
                  low=1, high=500),
        _resource("agentTeam.limits.evolveTimeoutReclaimMinutes", "Reclaim timed-out self-evolution panes", "b",
                  "int", EVOLVE_RECLAIM_DEFAULT_MINUTES,
                  "Minutes after a self-evolution run times out before its pane is reclaimed. 0 is never.",
                  low=0, high=EVOLVE_RECLAIM_MAX_MINUTES, unit="minutes"),
        _resource("agentTeam.limits.focusedReclaimHours", "Reclaim idle focused panes", "b", "int", 0,
                  "Hours a focused pane may stay idle before it is reclaimed. 0 is never.",
                  low=0, high=48, unit="hours"),
        _resource("agentTeam.resources.autoReclaimIdlePanes", "Reclaim idle panes automatically", "b", "bool",
                  True,
                  "Master switch over both automatic reclaims (the timed idle sweep and the memory reclaim). "
                  "It acts on every pane, not only yours."),
        replace(
            _resource("agentTeam.idleReclaim", "Reclaim idle CLIs", "b", "bool", True,
                      "End CLIs idle past the threshold to free memory, leaving a click-to-resume placeholder. "
                      "It acts on every pane, not only yours."),
            store=_ui_flag("agentTeam.idleReclaim"),
        ),
        _resource("agentTeam.idleReclaimMinutes", "Reclaim idle CLIs after", "b", "enum", "30",
                  "Minutes a CLI must be idle before the timed sweep ends it, or never.",
                  enum=("15", "30", "60", "180", "480", "never"), unit="minutes"),
        Spec("agentTeam.resumeBehavior", "Resume conversations on open", "resume", "b", "enum", "always",
             "What CLI panes do when a workspace opens: always resume their conversations, never "
             "(start fresh) or ask.", _BEHAVIOR, _ui("agentTeam.resumeBehavior"),
             enum=("always", "never", "ask")),
        Spec("agentTeam.resumeMenuAuto", "When a pane is woken automatically", "resume", "b", "enum", "ask",
             "What a pane woken by a message, a schedule or a chat does when Claude Code asks whether to "
             "resume from a summary or the full session: ask the user, or answer summary or full. Panes the "
             "user opens and one pane the user moves to another account always ask. Panes moved in a bulk "
             "account switch, or by Navide because the quota ran out, follow this too, and ask resumes them "
             "from the summary; they ask the user when only the full session is left, unless this is full, "
             "and always on Windows or with an API key.", _BEHAVIOR, _ui("agentTeam.resumeMenuAuto"),
             enum=("ask", "summary", "full")),
        Spec("agentTeam.restoreScope", "Resume scope", "resume", "b", "enum", "single",
             "Which CLIs reopen when resume is always: single (one CLI), page (the current grid page), "
             "tab (the active tab), all, or auto (the ones running at last close).",
             _BEHAVIOR, _ui("agentTeam.restoreScope"), enum=("single", "page", "tab", "all", "auto")),
        Spec("agentTeam.resumeInterruptedOnLaunch", "Resume working panes after a restart", "resume", "b", "bool",
             True, "After Navide restarts, bring back the panes that were working when it closed.",
             _BEHAVIOR, _ui("agentTeam.resumeInterruptedOnLaunch")),
        Spec("agentTeam.resumeConcurrency", "Concurrent resume limit", "resume", "b", "int", 3,
             "Most resumed CLIs started at once; the rest wait. Lowering it is applied at once.",
             _BEHAVIOR, _ui("agentTeam.resumeConcurrency"), low=1, high=10, safer="lower"),
        Spec("agentTeam.quotaResetResume", "Continue when the quota is back", "resume", "b", "bool", True,
             "A pane stopped by its usage limit continues its task once the limit resets.",
             _BEHAVIOR, _ui("agentTeam.quotaResetResume")),
        Spec("agentTeam.paneRescue.auto", "Bring stopped panes back automatically", "resume", "b", "bool", True,
             "A pane that stops is brought back and told to continue. It acts on every pane, not only yours.",
             _BEHAVIOR, _ui("agentTeam.paneRescue.auto")),
        Spec("agentTeam.browser.autoReturn", "Give browser pages back to the agent automatically", "resume", "b",
             "bool", True,
             "A browser page the user took over from an agent goes back to it once they stop using it, close "
             "the browser panel or write to the agent. Pages with a password, a code or a payment wait for them.",
             _BEHAVIOR, _ui("agentTeam.browser.autoReturn")),
        _plugin_limit("webViewsPerPlugin", "Web views per Navide plugin", "auto", 1, 10_000, auto=True),
        _plugin_limit("webViewsAttached", "Web views attached at once", "auto", 1, 10_000, auto=True),
        _plugin_limit("uploadFiles", "Files per upload", 100, 1, 100_000),
        _plugin_limit("uploadTotalMb", "Upload size", 2048, 1, 1_048_576, unit="MB"),
        _plugin_limit("backendRestarts", "Backend restarts", "unlimited", 1, 10_000),
        _plugin_limit("networkResponseMb", "Network response size", 16, 1, 1_048_576, unit="MB"),
        _plugin_limit("networkTimeoutSeconds", "Network timeout", 120, 1, 86_400, unit="seconds"),
        _plugin_limit("networkRequests", "Network requests at once", 64, 1, 10_000),
        _plugin_limit("networkWebSockets", "WebSockets at once", 64, 1, 10_000),
        Spec("scheduler.settings.max_runs_per_day", "Runs per job per day", "scheduler", "b", "int",
             scheduler.DEFAULT_SETTINGS["max_runs_per_day"],
             "Most runs any scheduled job makes a day unless its own policy says otherwise. null is no cap.",
             _SCHEDULER, _scheduler("max_runs_per_day"), low=1, high=1440, nullable=True, safer="lower"),
        Spec("scheduler.settings.agent_max_runs_per_day", "Agent job runs per day", "scheduler", "b", "int",
             scheduler.DEFAULT_SETTINGS["agent_max_runs_per_day"],
             "Most runs one agent's scheduled job makes a day. null is no cap.",
             _SCHEDULER, _scheduler("agent_max_runs_per_day"), low=1, high=1440, nullable=True, safer="lower"),
        Spec("scheduler.settings.agent_min_every_ms", "Shortest agent job interval", "scheduler", "b", "int",
             scheduler.DEFAULT_SETTINGS["agent_min_every_ms"],
             "Shortest interval an agent's repeating job may use.",
             _SCHEDULER, _scheduler("agent_min_every_ms"), low=every_low, high=every_high, safer="higher",
             unit="ms"),
        Spec("scheduler.settings.max_every_ms", "Longest job interval", "scheduler", "b", "int",
             scheduler.DEFAULT_SETTINGS["max_every_ms"],
             "Longest interval any repeating job may use. null is no bound.",
             _SCHEDULER, _scheduler("max_every_ms"), low=every_low, high=every_high, nullable=True,
             safer="lower", unit="ms"),
        Spec("channels.chat_rate_max", "Chat messages per minute", "channels", "b", "int", None,
             "Lines one chat sender may send into one pane per minute. null is no cap.",
             _CHANNELS, _chat_rate(), low=1, high=1000, nullable=True, safer="lower"),
        Spec("channels.share_open_notify", "Share link opened notices", "channels", "b", "bool", True,
             "When a new device opens a share link made on this computer, tell the bound chats.",
             _CHANNELS, _share_open_notify()),
        *[
            Spec(f"pipeline.limits.{name}", title, "pipelines", "b", "int", pipeline_graph.DEFAULT_LIMITS[name],
                 f"{title}. null is no limit.", _PIPELINES, _pipeline(name), low=low, high=2**31 - 1,
                 nullable=True, safer="lower", unit=unit)
            for name, title, low, unit in (
                ("max_loops", "Loops per reject edge", 1, ""),
                ("max_tries", "Tries per step", 1, ""),
                ("max_retry_wait_ms", "Wait between retries", 0, "ms"),
                ("max_subpipeline_depth", "Sub-pipeline depth", 1, ""),
            )
        ],
        Spec("agent_message_log.retention_days", "Message log retention", "messages", "b", "int",
             DEFAULT_RETENTION_DAYS,
             "Days the message log is kept; older messages are deleted. null keeps everything. "
             "Keeping them longer is applied at once; a shorter retention deletes messages and needs "
             "the user's confirmation.",
             _MESSAGES, _retention(), low=1, high=MAX_RETENTION_DAYS, nullable=True, safer="higher",
             unit="days"),
        Spec("guard.enabled", "Guard", "security", "b", "bool", True,
             "Guard's master switch. Off, every protection under it stands down: the commands agents run "
             "are not checked, plugins' network limits do not apply, and unattended webhook runs go "
             "unchecked. It can only be switched on this computer, on or off: an instruction from a chat "
             "is refused; the user's instruction typed into your pane here switches it at once; without "
             "one the user confirms it in Navide's window.",
             _SECURITY, _guard()),
        Spec("quota_failover.policy", "Account switch when the quota runs out", "resume", "b", "enum", "notify",
             "What Navide does when a CLI account runs out of quota: off, notify (list accounts to switch "
             "to) or auto (switch automatically).", _BEHAVIOR, _quota_policy(), enum=("off", "notify", "auto")),
        Spec("agentTeam.loopFailoverResume", "Continue a loop right after an account switch", "resume", "b",
             "bool", False, "A looping pane that ran out of quota continues at once after switching account "
             "automatically.", _BEHAVIOR, _ui("agentTeam.loopFailoverResume")),
        Spec("agentTeam.accounts.followSwitch", "Pinned panes follow a Claude account switch", "resume", "b",
             "bool", False, "Claude panes that use an account's own sign-in folder move to the new account "
             "when the user switches.", _BEHAVIOR, _ui("agentTeam.accounts.followSwitch")),
        Spec("agentTeam.autoResumeOnReconnect", "Resume sessions after the background service restarts",
             "resume", "b", "bool", True, "Panes resume their conversations once the background service is "
             "back.", _BEHAVIOR, _ui("agentTeam.autoResumeOnReconnect")),
        Spec("agentTeam.usageBadge.enabled", "CLI quota badge", "appearance", "a", "bool", True,
             "Show the remaining quota in CLI pane headers.", _BEHAVIOR, _ui("agentTeam.usageBadge.enabled")),
        Spec("agentTeam.usageBadge.refreshSec", "Quota badge refresh interval", "appearance", "a", "enum", "300",
             "Seconds between quota badge refreshes.", _BEHAVIOR, _usage_refresh(),
             enum=("60", "300", "900", "1800"), unit="seconds"),
        replace(
            _resource("agentTeam.resources.liveCliCap", "Live CLI cap (mode and number)", "b", "limit", "auto",
                      'Most CLI panes kept running: a number, "auto" (from this machine\'s memory) or '
                      '"unlimited". Sets the cap mode and number together, as the Settings field does.',
                      low=1, high=500, words=("auto", "unlimited"), unlimited=("unlimited",)),
            store=_live_cli_cap(),
        ),
        Spec("guard.commands_enabled", "Check dangerous commands", "security", "b", "bool", True,
             "Under Guard's master switch: whether Guard checks the commands agents run. It does nothing "
             "while guard.enabled is off. Switched only on this computer, as guard.enabled is.",
             _SECURITY, _guard_commands()),
        Spec("guard.recheck_enabled", "Ask again after another message arrives", "security", "b", "bool", True,
             "Under Guard's master switch: whether an instruction the user gave stops counting, so that the "
             "change is asked about, once another message reached the agent before it acted. Off, it goes on "
             "counting, with guard.enabled off too. Switched only on this computer, as guard.enabled is.",
             _SECURITY, _guard_switch("recheck")),
        Spec("guard.mask_enabled", "Mask keys and passwords", "security", "b", "bool", True,
             "Under Guard's master switch: whether keys and passwords Navide recognises are masked in what it "
             "sends to a chat, in its record of what could not be sent there, and in the questions, replies and "
             "confirmation cards on the user's phone. It does nothing while guard.enabled "
             "is off. Switched only on this computer, as guard.enabled is.",
             _SECURITY, _guard_switch("mask")),
        Spec("guard.review_enabled", "AI reviews use your own settings", "security", "b", "bool", True,
             "Under Guard's master switch: whether AI reviews, and AI rewrites in the editor, leave out the "
             "settings a project brings, all but the rules by which it denies something. It does nothing while "
             "guard.enabled is off. Switched only on this computer, as guard.enabled is.",
             _SECURITY, _guard_switch("review")),
        Spec("guard.git_enabled", "Don't run a project's programs when viewing Git", "security", "b", "bool", True,
             "Under Guard's master switch: whether Navide reads a project's status, changes and history without "
             "running the programs its Git settings name and without connecting. An AI review's reads go by "
             "guard.review_enabled as well. It does nothing while guard.enabled is off. Switched only on this "
             "computer, as guard.enabled is.",
             _SECURITY, _guard_switch("git")),
        Spec(prompt_skills.LANGUAGE_KEY, "Display language", "appearance", "a", "enum", None,
             "The language of Navide's screens and its Telegram and channel messages. null follows "
             "the system language (the Settings button of that name).",
             _LANGUAGE, _ui(prompt_skills.LANGUAGE_KEY), nullable=True, enum=prompt_skills.LANGUAGES),
        *_pane_text_specs(),
        Spec("telemetry.usage_enabled", "Anonymous usage statistics", "privacy", "b", "bool", False,
             "Whether Navide sends one anonymous weekly summary of bucketed counts (features used, CLI "
             "calls, panes, error groups). Turning it on waits for the user's confirmation while "
             "guard.enabled is on, and is written at once while it is off; turning it off always is.",
             _PRIVACY, _telemetry("usage_enabled"), safer=False),
        Spec("telemetry.crash_enabled", "Crash reports", "privacy", "b", "bool", False,
             "Whether Navide sends anonymous crash reports (crash kind, reason, exit code, error code, "
             "app version). Turning it on waits for the user's confirmation while guard.enabled is on, "
             "and is written at once while it is off; turning it off always is.",
             _PRIVACY, _telemetry("crash_enabled"), safer=False),
        Spec("marketplace.trustRefresh", "Marketplace trust refresh", "privacy", "b", "bool", True,
             "Whether Navide re-checks installed Navide plugins' trust state against the Marketplace "
             "every 15 minutes. Installing or updating a plugin always checks it, whatever this says. "
             "Turning it off waits for the user's confirmation while guard.enabled is on, and is written "
             "at once while it is off; turning it on always is.",
             _PRIVACY, _trust_refresh(), safer=True),
        Spec("agentTeam.yolo", "Skip permission prompts (all CLIs)", "permissions", "b", "bool", True,
             "Whether the CLIs Navide starts skip their permission prompts. Turning it on waits for the "
             "user's confirmation while guard.enabled is on, and is written at once while it is off; "
             "turning it off always is. A pane takes it when it starts.",
             _AGENTS, _yolo(), safer=False),
        Spec("agentTeam.cliPermission", "Skip permission prompts (per CLI)", "permissions", "b", "enum", "inherit",
             "One CLI's own override of the switch above, as agentTeam.cliPermission.<cli>: inherit, "
             "force-on (always skip) or force-off (never skip). force-off is written at once; the rest "
             "wait for the user while guard.enabled is on, and are written at once while it is off. "
             "A pane takes it when it starts.",
             _AGENTS, _no_cli(), enum=("inherit", "force-on", "force-off"),
             safer=("force-off", "inherit", "force-on")),
        Spec("guard.allow_prefixes", "Guard allow prefixes", "security", "b", "list", [],
             "Command prefixes Guard's terminal check lets through, as a list. Adding one waits for the "
             "user's confirmation; removing one is written at once.",
             _SECURITY, _guard_allow_prefixes(), safer="fewer"),
        # ── tier c: never through a tool; no value is ever returned ───────
        Spec("sshRemoteTrusted", "Trusted SSH hosts", "trust", "c", "hidden", None,
             "Hosts the user trusted for SSH Remote panes.", _AGENTS),
        Spec("remoteDevcontainerTrusted", "Trusted remote containers", "trust", "c", "hidden", None,
             "Hosts and containers the user trusted for remote container panes.", _AGENTS),
        Spec("devices.trust", "Device pairing and trust", "trust", "c", "hidden", None,
             "Signing in to Navide Cloud, pairing devices and trusting or blocking one.", _DEVICES),
        Spec("credentials", "Credentials and keys", "credentials", "c", "hidden", None,
             "API keys, bot tokens and Navide plugin secrets. Their values never leave this machine; "
             "open Settings so the user can paste one.", _CREDENTIALS),
        Spec("app_lock", "App Lock and local accounts", "trust", "c", "hidden", None,
             "Passwords and the App Lock switch.", _SECURITY),
        Spec("sync", "Sync approvals", "trust", "c", "hidden", None,
             "What Navide Cloud sync may upload.", "Settings → Sync",
             aliases=("sync-approvals", "sync-detached", "sync-secret-dismissed", "sync-mcp-kept-elsewhere",
                      "sync-confirmed")),
    ]
    return specs


#: The i18n key of each setting's label in Settings, so the main window's
#: notice names it the way the Settings page does.
_LABELS = {
    "agentTeam.resources.stuckChildTimeout": "settings.limits.stuck-child",
    "agentTeam.limits.testMaxWorkers": "settings.limits.test-workers-value",
    "agentTeam.resources.deferHeavyJobs": "settings.limits.defer-heavy-jobs",
    "agentTeam.resources.monitor": "settings.limits.resource-monitor",
    "agentTeam.resources.snapshot": "settings.limits.resource-snapshot",
    "agentTeam.resources.alerts": "settings.limits.resource-alerts",
    "agentTeam.limits.trackDetachedServers": "settings.limits.detached",
    "agentTeam.limits.fileTreeBatchSize": "settings.limits.file-tree-batch",
    "agentTeam.limits.arenaMaxCandidates": "settings.limits.arena-max",
    "agentTeam.resources.autoReclaim": "settings.limits.memory-reclaim",
    "agentTeam.resources.idleMinutes": "settings.limits.memory-reclaim-idle",
    "agentTeam.resources.maxLiveClisMode": "settings.limits.memory-reclaim-max",
    "agentTeam.resources.maxLiveClis": "settings.limits.memory-reclaim-max",
    "agentTeam.limits.evolveTimeoutReclaimMinutes": "settings.limits.evolve-reclaim",
    "agentTeam.limits.focusedReclaimHours": "settings.limits.focused-reclaim",
    "agentTeam.plugins.webViewsPerPlugin": "settings.limits.plugin-web-views",
    "agentTeam.plugins.webViewsAttached": "settings.limits.plugin-web-views-shown",
    "agentTeam.plugins.uploadFiles": "settings.limits.plugin-upload-files",
    "agentTeam.plugins.uploadTotalMb": "settings.limits.plugin-upload-size",
    "agentTeam.plugins.backendRestarts": "settings.limits.plugin-backend-restarts",
    "agentTeam.plugins.networkResponseMb": "settings.limits.plugin-network-response",
    "agentTeam.plugins.networkTimeoutSeconds": "settings.limits.plugin-network-timeout",
    "agentTeam.plugins.networkRequests": "settings.limits.plugin-network-requests",
    "agentTeam.plugins.networkWebSockets": "settings.limits.plugin-network-sockets",
    "scheduler.settings.max_runs_per_day": "settings.scheduler.per-job",
    "scheduler.settings.agent_max_runs_per_day": "settings.scheduler.agent-job",
    "scheduler.settings.agent_min_every_ms": "settings.scheduler.agent-min-every",
    "scheduler.settings.max_every_ms": "settings.scheduler.max-every",
    "channels.chat_rate_max": "channels.chatRate.title",
    "pipeline.limits.max_loops": "settings.pipelineLimits.max-loops",
    "pipeline.limits.max_tries": "settings.pipelineLimits.max-tries",
    "pipeline.limits.max_retry_wait_ms": "settings.pipelineLimits.max-wait",
    "pipeline.limits.max_subpipeline_depth": "settings.pipelineLimits.max-depth",
    "agent_message_log.retention_days": "settings.message-log.retention",
    "guard.enabled": "guard.master.title",
    "guard.commands_enabled": "guard.commands.title",
    "guard.recheck_enabled": "guard.recheck.title",
    "guard.mask_enabled": "guard.mask.title",
    "guard.review_enabled": "guard.review.title",
    "guard.git_enabled": "guard.git.title",
    "agentTeam.resources.diskFreeGb": "settings.limits.disk-free",
    "agentTeam.systemNotifyEnabled": "settings.general.system-notify",
    "agentTeam.voiceInputEnabled": "settings.voice.enabled",
    "agentTeam.voiceRecordingMode": "settings.voice.mode",
    "agentTeam.voiceChineseScript": "settings.voice.script",
    "agentTeam.voiceReadbackEnabled": "settings.voice.readback",
    "agentTeam.resources.autoReclaimIdlePanes": "settings.limits.auto-reclaim",
    "agentTeam.idleReclaim": "settings.general.idle-reclaim",
    "agentTeam.idleReclaimMinutes": "settings.general.idle-reclaim-after",
    "agentTeam.resumeBehavior": "settings.appearance.resume-behavior",
    "agentTeam.resumeMenuAuto": "settings.appearance.resume-menu-auto",
    "agentTeam.restoreScope": "settings.appearance.restore-scope",
    "agentTeam.resumeInterruptedOnLaunch": "settings.general.resume-interrupted-on-launch",
    "agentTeam.resumeConcurrency": "settings.appearance.resume-concurrency",
    "agentTeam.quotaResetResume": "usage.quota-reset-resume-title",
    "agentTeam.paneRescue.auto": "rescue.setting.auto",
    "agentTeam.browser.autoReturn": "settings.general.browser-return",
    "channels.share_open_notify": "channels.shareOpenNotify.title",
    "agentTeam.yolo": "settings.cliPermission.global-label",
    "telemetry.usage_enabled": "settings.privacy.usage-enabled",
    "telemetry.crash_enabled": "settings.privacy.crash-enabled",
    "marketplace.trustRefresh": "settings.privacy.trust.title",
    "agentTeam.cliPermission": "settings.cliPermission.title",
    "guard.allow_prefixes": "guard.terminal.allow.title",
    "agent-team:language": "settings.appearance.language-display",
    "quota_failover.policy": "usage.failover-title",
    "agentTeam.loopFailoverResume": "usage.failover-loop-title",
    "agentTeam.accounts.followSwitch": "usage.follow-switch-title",
    "agentTeam.autoResumeOnReconnect": "settings.general.auto-resume-reconnect",
    "agentTeam.usageBadge.enabled": "usage.settings-enabled",
    "agentTeam.usageBadge.refreshSec": "usage.settings-refresh",
    "agentTeam.resources.liveCliCap": "settings.limits.memory-reclaim-max",
    **{
        f"paneText.{group}.{field}": f"settings.appearance.pane-text-label.{group}-{label}"
        for group in ("chat", "code")
        for field, label in (("fontSize", "size"), ("fontFamily", "font"), ("color", "color"),
                             ("background", "background"))
    },
}


_REGISTRY: dict[str, Spec] | None = None


def registry() -> dict[str, Spec]:
    global _REGISTRY
    if _REGISTRY is None:
        specs = [replace(spec, label_key=_LABELS.get(spec.key, "")) for spec in _build()]
        _REGISTRY = {spec.key: spec for spec in specs}
        for spec in specs:
            for alias in spec.aliases:
                _REGISTRY.setdefault(alias, spec)
    return _REGISTRY


def specs() -> list[Spec]:
    seen: dict[str, Spec] = {}
    for spec in registry().values():
        seen.setdefault(spec.key, spec)
    return list(seen.values())


def lookup(key: str) -> Spec | None:
    key = (key or "").strip()
    found = registry().get(key)
    if found is not None:
        return found
    # A per-CLI permission key names the CLI after the prefix.
    if key.startswith("agentTeam.cliPermission."):
        if not _CLI_NAME.fullmatch(key.removeprefix("agentTeam.cliPermission.")):
            return None
        return replace(registry()["agentTeam.cliPermission"], key=key, store=_cli_permission(key))
    return None


# ── values ────────────────────────────────────────────────────────────────


class InvalidValue(ValueError):
    pass


_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_FONT_REFUSED = re.compile(r"[\"'\\;{}<>\x00-\x1f\x7f]")


def _range_text(spec: Spec) -> str:
    parts = []
    if spec.type == "bool":
        return "true or false"
    if spec.type == "enum":
        return " | ".join(spec.enum)
    if spec.type == "list":
        return "a list of command prefixes"
    if spec.type == "color":
        return '"#rrggbb", null'
    if spec.type == "font":
        return "a font family name, null"
    if spec.low is not None:
        parts.append(f"a whole number {spec.low}–{spec.high}")
    parts.extend(f'"{word}"' for word in spec.words)
    if spec.nullable:
        parts.append("null")
    return ", ".join(parts)


def coerce(spec: Spec, value: Any) -> Any:
    """``value`` as the setting stores it; raises InvalidValue."""
    if spec.type == "hidden":
        raise InvalidValue("this setting has no value an agent can set")
    if value is None and spec.nullable:
        return None
    if spec.type == "bool":
        if isinstance(value, bool):
            return value
        raise InvalidValue(f"must be {_range_text(spec)}")
    if spec.type == "enum":
        if isinstance(value, str) and value in spec.enum:
            return value
        raise InvalidValue(f"must be one of {_range_text(spec)}")
    if spec.type == "color":
        if isinstance(value, str) and _HEX_COLOR.fullmatch(value.strip()):
            return value.strip().lower()
        raise InvalidValue(f"must be {_range_text(spec)}")
    if spec.type == "font":
        # The window puts the name into a CSS value: no quotes, braces or the like.
        name = value.strip() if isinstance(value, str) else ""
        if name and len(name) <= 100 and not _FONT_REFUSED.search(name):
            return name
        raise InvalidValue(f"must be {_range_text(spec)} (no quotes or punctuation)")
    if spec.type == "list":
        from .guard import terminal_policy

        if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
            raise InvalidValue(f"must be {_range_text(spec)}")
        out: list[str] = []
        for item in (v.strip() for v in value):
            problem = terminal_policy.validate_pattern(item)
            if problem:
                raise InvalidValue(f"{item!r}: {problem}")
            if item not in out:
                out.append(item)
        return out
    if isinstance(value, str) and value.strip() in spec.words:
        return value.strip()
    if isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            pass
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if (isinstance(value, int) and not isinstance(value, bool)
            and spec.low is not None and spec.low <= value <= (spec.high if spec.high is not None else value)):
        return value
    raise InvalidValue(f"must be {_range_text(spec)}")


def effective(spec: Spec, raw: Any) -> Any:
    """A stored value as the setting reads it: the default when unset or unreadable."""
    if raw is MISSING:
        return spec.default
    try:
        return coerce(spec, raw)
    except InvalidValue:
        return spec.default


def _rank(spec: Spec, value: Any) -> float | None:
    """A number to compare on the safer axis; None when not comparable."""
    if value is None or value in spec.unlimited:
        return math.inf
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def is_safer_or_equal(spec: Spec, old: Any, new: Any) -> bool:
    """Whether moving from ``old`` to ``new`` is toward the safer end."""
    if spec.safer is True or spec.safer is False:
        return new is spec.safer
    if isinstance(spec.safer, tuple):
        if old not in spec.safer or new not in spec.safer:
            return False
        return spec.safer.index(new) <= spec.safer.index(old)
    if spec.safer == "fewer":
        return isinstance(old, list) and isinstance(new, list) and set(new) <= set(old)
    if spec.safer not in ("lower", "higher"):
        return False
    a, b = _rank(spec, old), _rank(spec, new)
    if a is None or b is None:
        return False
    return b <= a if spec.safer == "lower" else b >= a


def tier_for(spec: Spec, old: Any, new: Any) -> str:
    """The tier of one change: ``a`` for a change toward the safer end."""
    if spec.tier == "c":
        return "c"
    if spec.safer is not None and is_safer_or_equal(spec, old, new):
        return "a"
    return spec.tier


async def read(spec: Spec) -> Any:
    """The value in force; never called for a tier c setting."""
    if spec.store is None:
        raise InvalidValue("this setting has no readable value")
    return effective(spec, await spec.store.read())


def _when_asked(spec: Spec) -> str:
    """When an agent's change to a tier b setting waits for the user: as the change gate decides it."""
    from . import guard_off

    if guard_off.asks("setting.set", [{"id": spec.key}]):
        return "user confirms"
    return "user confirms while guard.enabled is on, direct while it is off"


def describe(spec: Spec, value: Any = MISSING) -> dict[str, Any]:
    """What an agent is shown. A tier c setting shows no value at all."""
    entry: dict[str, Any] = {
        "key": spec.key,
        "title": spec.title,
        "category": spec.category,
        "tier": spec.tier,
        "scope": "app",
        "settings_path": spec.settings_path,
        "description": spec.description,
    }
    if spec.tier == "c":
        entry["agent_access"] = "none"
        return entry
    entry["type"] = spec.type
    entry["range"] = _range_text(spec)
    if spec.unit:
        entry["unit"] = spec.unit
    entry["default"] = spec.default
    if value is not MISSING:
        entry["value"] = value
    if spec.safer is not None:
        entry["safer"] = spec.safer
        entry["agent_access"] = f"direct toward the safer end, otherwise {_when_asked(spec)}"
    else:
        entry["agent_access"] = "direct" if spec.tier == "a" else _when_asked(spec)
    return entry


# ── how a confirmation card in a chat words a setting ─────────────────────

#: zh-TW and en names of the tier b settings an instruction may change, as
#: the Settings page labels them (without the unit, which the value carries).
#: A tier b setting added later needs its names here (test_settings_names).
#: The other card languages name them in change_gate_locales/<code>.json.
NAMES: dict[str, tuple[str, str]] = {
    "guard.enabled": ("Guard", "Guard"),
    "guard.commands_enabled": ("檢查危險指令", "Check dangerous commands"),
    "guard.recheck_enabled": ("收到別的訊息後再問一次", "Ask again after another message arrives"),
    "guard.mask_enabled": ("遮住金鑰和密碼", "Mask keys and passwords"),
    "guard.review_enabled": ("AI 審查用你自己的設定", "AI reviews use your own settings"),
    "guard.git_enabled": ("查看 Git 時不執行專案的程式", "Don't run a project's programs when viewing Git"),
    "agentTeam.yolo": ("預設略過權限提示", "Skip permission prompts by default"),
    "agentTeam.cliPermission": ("權限略過", "Permission bypass"),
    "guard.allow_prefixes": ("Guard 允許例外", "Guard allow exceptions"),
    "agentTeam.limits.arenaMaxCandidates": ("模型擂台最多幾個模型", "Most models per arena"),
    "agentTeam.resources.autoReclaim": ("記憶體吃緊時回收閒置分格", "Reclaim idle panes when memory runs short"),
    "agentTeam.resources.idleMinutes": ("閒置多久才回收", "Idle time before reclaiming"),
    "agentTeam.resources.maxLiveClisMode": ("同時執行的 CLI 上限方式", "How the running CLI cap is set"),
    "agentTeam.resources.maxLiveClis": ("同時執行的 CLI 上限", "Most CLIs running at once"),
    "agentTeam.limits.evolveTimeoutReclaimMinutes": ("回收逾時的自我進化分格", "Reclaim self-evolution panes that time out"),
    "agentTeam.limits.focusedReclaimHours": ("被聚焦的分格久未動也一併回收", "Also reclaim the focused pane when it sits untouched"),
    "agentTeam.plugins.webViewsPerPlugin": ("每個 Navide 外掛的網頁數", "Web pages per Navide plugin"),
    "agentTeam.plugins.webViewsAttached": ("每個 Navide 外掛同時顯示的網頁數", "Web pages a Navide plugin shows at once"),
    "agentTeam.plugins.uploadFiles": ("Navide 外掛每次上傳的檔案數", "Files per Navide plugin upload"),
    "agentTeam.plugins.uploadTotalMb": ("Navide 外掛每次上傳的大小", "Size of one Navide plugin upload"),
    "agentTeam.plugins.backendRestarts": ("Navide 外掛後端當掉時的重新啟動次數（每 10 分鐘）",
                                         "Restarts of a crashing Navide plugin backend (per 10 minutes)"),
    "agentTeam.plugins.networkResponseMb": ("Navide 外掛下載的大小", "Navide plugin download size"),
    "agentTeam.plugins.networkTimeoutSeconds": ("Navide 外掛請求等待時間", "Navide plugin request wait"),
    "agentTeam.plugins.networkRequests": ("Navide 外掛同時發出的請求數", "Navide plugin requests at once"),
    "agentTeam.plugins.networkWebSockets": ("Navide 外掛同時開啟的即時連線數", "Navide plugin live connections at once"),
    "scheduler.settings.max_runs_per_day": ("每個排程每天最多幾次", "Runs a day per job"),
    "scheduler.settings.agent_max_runs_per_day": ("分格建立的排程每天最多幾次", "Runs a day per job a pane created"),
    "scheduler.settings.agent_min_every_ms": ("分格建立的排程最短間隔", "Shortest interval for jobs a pane created"),
    "scheduler.settings.max_every_ms": ("排程週期最長", "Longest interval"),
    "channels.chat_rate_max": ("每分鐘訊息上限", "Messages per minute"),
    "pipeline.limits.max_loops": ("退回迴圈最多幾次", "Most send-backs per loop"),
    "pipeline.limits.max_tries": ("每個步驟最多試幾次", "Most tries per step"),
    "pipeline.limits.max_retry_wait_ms": ("重試前最長等待", "Longest wait between tries"),
    "pipeline.limits.max_subpipeline_depth": ("子流程最多幾層", "Deepest sub-pipeline nesting"),
    "agent_message_log.retention_days": ("訊息保留", "Keep messages for"),
    "agentTeam.resources.diskFreeGb": ("磁碟空間不足提醒", "Low disk space alert"),
    "agentTeam.systemNotifyEnabled": ("系統通知", "System notifications"),
    "agentTeam.voiceReadbackEnabled": ("朗讀回覆", "Read replies aloud"),
    "agentTeam.resources.autoReclaimIdlePanes": ("自動回收閒置分格", "Reclaim idle panes automatically"),
    "agentTeam.idleReclaim": ("回收閒置的 CLI", "Reclaim idle CLIs"),
    "agentTeam.idleReclaimMinutes": ("閒置多久後回收", "Reclaim after"),
    "agentTeam.resumeBehavior": ("開啟工作區時恢復對話", "Resume conversations on open"),
    "agentTeam.resumeMenuAuto": ("自動叫醒時的接續方式", "When a pane is woken automatically"),
    "agentTeam.restoreScope": ("恢復範圍", "Resume scope"),
    "agentTeam.resumeInterruptedOnLaunch": ("重開 Navide 後自動接回工作中的分格", "Resume working panes after restarting Navide"),
    "agentTeam.resumeConcurrency": ("同時恢復上限", "Concurrent resume limit"),
    "agentTeam.quotaResetResume": ("額度恢復後自動繼續", "Continue when the quota is back"),
    "agentTeam.paneRescue.auto": ("自動接回停住的分格", "Bring stopped panes back automatically"),
    "agentTeam.browser.autoReturn": ("用完瀏覽器自動交還給 agent", "Give browser pages back to the agent automatically"),
    "channels.share_open_notify": ("分享連結開啟通知", "Share link opened notices"),
    "quota_failover.policy": ("額度耗盡時的帳號切換", "Account switch when quota runs out"),
    "agentTeam.loopFailoverResume": ("迴圈遇到額度耗盡時，切換後立即繼續", "Resume a loop right after switching when quota runs out"),
    "agentTeam.accounts.followSwitch": ("切換 Claude 帳號時，固定帳號的分格一起換", "Move pinned panes along when switching Claude accounts"),
    "agentTeam.autoResumeOnReconnect": ("Navide 背景服務重啟後自動接回工作階段", "Resume sessions after Navide's background service restarts"),
    "agentTeam.resources.liveCliCap": ("同時執行的 CLI 上限", "Most CLIs running at once"),
    "telemetry.usage_enabled": ("匿名使用統計", "Anonymous usage statistics"),
    "telemetry.crash_enabled": ("當機回報", "Crash reports"),
    "marketplace.trustRefresh": ("Navide 市集信任狀態刷新", "Navide Marketplace trust refresh"),
}
#: An enum setting's values in the window's words (zh-TW, en).
_ENUM_WORDS: dict[str, dict[str, tuple[str, str]]] = {
    "agentTeam.idleReclaimMinutes": {"never": ("永不回收", "Never")},
    "quota_failover.policy": {"off": ("關閉", "Off"), "notify": ("通知我", "Notify me"),
                              "auto": ("自動切換", "Switch automatically")},
    "agentTeam.resumeBehavior": {"always": ("總是恢復", "Always resume"), "never": ("一律開新對話", "Always start fresh"),
                                 "ask": ("每次詢問", "Ask each time")},
    "agentTeam.resumeMenuAuto": {"ask": ("每次都問我", "Ask me each time"), "summary": ("自動從摘要接續", "Resume from the summary"),
                                 "full": ("自動完整接續", "Resume the full session")},
    "agentTeam.restoreScope": {"single": ("單一 CLI", "One CLI"), "page": ("目前 Grid 頁面", "Current Grid page"),
                               "tab": ("目前分頁", "Active tab"), "all": ("全部 CLI", "All CLIs"), "auto": ("自動", "Auto")},
}
#: Settings where 0 turns the feature off ("0 is never").
_ZERO_IS_OFF = ("agentTeam.limits.evolveTimeoutReclaimMinutes", "agentTeam.limits.focusedReclaimHours")
_WORDS = {
    "zh-TW": {True: "開啟", False: "關閉", None: "不限", "unlimited": "不限", "auto": "自動", "manual": "手動",
              "inherit": "跟隨全域", "force-on": "一律略過", "force-off": "一律不略過"},
    "en": {True: "On", False: "Off", None: "No limit", "unlimited": "No limit", "auto": "Automatic", "manual": "Manual",
           "inherit": "Follow global", "force-on": "Always bypass", "force-off": "Never bypass"},
}
_UNITS = {
    "zh-TW": {"minutes": "{n} 分鐘", "hours": "{n} 小時", "seconds": "{n} 秒", "days": "{n} 天", "MB": "{n} MB",
              "ms": "{n} 毫秒"},
    "en": {"minutes": "{n} min", "hours": "{n} h", "seconds": "{n} s", "days": "{n} days", "MB": "{n} MB", "ms": "{n} ms"},
}
#: What goes around a setting's name and its values.
_GRAMMAR = {
    "zh-TW": {"cli_pair": "{base}（{cli}）", "list_sep": "、", "none": "（無）"},
    "en": {"cli_pair": "{base} ({cli})", "list_sep": ", ", "none": "(none)"},
}


def locale_reference() -> dict[str, Any]:
    """The "settings_registry" section of a change_gate_locales file, in
    English: NAMES {key: name}, ENUM_WORDS {key: {value: word}}, WORDS
    {value: word} (True/False/None written "true"/"false"/"null"), UNITS
    {unit: "{n} …"} and GRAMMAR."""
    from .change_gate_text import _export

    return _export(_text("en"))


def _text(lang: str) -> dict[str, Any]:
    """How a card words settings in ``lang`` (a change_gate_text card
    language): zh-TW and en from here, the others from their locale file,
    English where it has nothing."""
    side = 0 if lang == "zh-TW" else 1
    text = {"NAMES": {key: names[side] for key, names in NAMES.items()},
            "ENUM_WORDS": {key: {value: words[side] for value, words in values.items()}
                           for key, values in _ENUM_WORDS.items()},
            "WORDS": _WORDS["zh-TW" if side == 0 else "en"], "UNITS": _UNITS["zh-TW" if side == 0 else "en"],
            "GRAMMAR": _GRAMMAR["zh-TW" if side == 0 else "en"]}
    if lang in ("zh-TW", "en"):
        return text
    from .change_gate_text import LOCALE_FILES, _merge

    return _merge(text, LOCALE_FILES.get(lang, {}).get("settings_registry"))


def display_name(key: str, lang: str) -> str:
    text = _text(lang)
    if key.startswith("agentTeam.cliPermission."):
        cli = key.removeprefix("agentTeam.cliPermission.")
        base = display_name("agentTeam.cliPermission", lang)
        return text["GRAMMAR"]["cli_pair"].format(base=base, cli=cli)
    if key not in NAMES:
        spec = lookup(key)
        return spec.title if spec else key
    return text["NAMES"][key]


def display_value(key: str, value: Any, lang: str) -> str:
    """A setting's value as a person reads it: On/Off, No limit, with its unit."""
    text = _text(lang)
    words = text["WORDS"]
    spec = lookup(key)
    if isinstance(value, bool) or value is None:
        return words[value]
    if isinstance(value, list):
        return text["GRAMMAR"]["list_sep"].join(str(v) for v in value) or text["GRAMMAR"]["none"]
    enum_word = text["ENUM_WORDS"].get(key, {}).get(value) if isinstance(value, str) else None
    if enum_word:
        return enum_word
    if isinstance(value, str) and value.isdigit() and spec is not None and spec.type == "enum" and spec.unit:
        value = int(value)
    elif isinstance(value, str):
        return words.get(value, value)
    if spec is not None and value in spec.unlimited:
        return words["unlimited"]
    if key in _ZERO_IS_OFF and value == 0:
        return words[False]
    if not isinstance(value, int) or spec is None or not spec.unit:
        return str(value)
    unit, n = spec.unit, value
    if unit == "ms":
        for size, name in ((86_400_000, "days"), (3_600_000, "hours"), (60_000, "minutes"), (1000, "seconds")):
            if n and n % size == 0:
                unit, n = name, n // size
                break
    units = text["UNITS"]
    return units.get(unit, "{n} " + unit).format(n=n)
