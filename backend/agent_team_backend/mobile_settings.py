"""A paired phone viewing and changing this computer's settings.

apps/docs/mobile/protocol.md, "Settings (v2)". A phone is the user in person
and is decided like the user's own private chat: every write goes through the
settings registry's tiers (settings_changes.propose with a phone actor), a
tier b change is confirmed on a card the phone can answer, and a tier c
setting is read-only. No phone frame reaches a Guard switch, a raw
``ui.settings.set`` or any other handler: the catalog below is the whole of
what a phone can touch.

Every pending tier b settings request, whoever filed it, is also sent to the
paired phones as a card; the first answer (window or phone) wins and the other
side is cleared. So is every change request an agent files through the change
gate (mobile_gate_cards), its card id starting with ``gate:``.

Cards and settings are sealed end to end for the one phone they go to
(protocol.md "Sealed cards and settings"): what cannot be sealed is not sent,
and what a phone sends unsealed is not carried out.

Labels are the window's own i18n keys, read from ``mobile_settings_labels.json``
(generated from the renderer's locale files; see ``write_labels``) in the
phone's language.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import mobile_e2e, mobile_e2e_state, mobile_pairing, prompt_skills
from . import mobile_settings_lists as L
from . import settings_registry as reg

log = logging.getLogger(__name__)

LABELS_PATH = Path(__file__).with_name("mobile_settings_labels.json")
#: The renderer's locale files, present in a source checkout (the generator
#: and its sync test read them; a packaged backend reads LABELS_PATH only).
LOCALES_DIR = Path(__file__).resolve().parents[2] / "src" / "renderer" / "src" / "i18n" / "locales"
FALLBACK_LANGUAGE = "en-US"

REQ_ID_MAX = 64
GET_IDS_MAX = 50
CATALOG_MAX_BYTES = 256 * 1024
FRAME_MAX_BYTES = 16 * 1024
#: The relay's cap on open cards per desktop.
OPEN_CARDS_MAX = 50
#: A card never outlives a day (the relay's bound).
CARD_TTL_MAX_MS = 24 * 3600 * 1000
#: How long an action card (no settings request behind it) stays open.
ACTION_CARD_TTL_S = 15 * 60
#: Cards and cleared notices go out in the background, a few tries apart, so
#: a slow relay never holds up the window's propose or decide.
PUSH_TRIES = 3
PUSH_BACKOFF_S = (0.5, 2.0)
#: Relay answers worth another try; anything else (NOT_FOUND, too many) is final.
_PUSH_RETRY_CODES = {"LINK_OFFLINE", "UNAVAILABLE", "TIMEOUT", "INTERNAL"}
#: Values are re-read this often even without a change hint, to catch writes
#: that do not pass the settings document (scheduler, quota policy...).
RESCAN_S = 30.0

#: How a card ended (``clear``), sealed: the outcome is filled up with spaces to
#: the longest one ("decided_elsewhere"), so that the length does not tell which.
OUTCOME_CHARS = 17

#: Items a phone sees read-only whatever their registry tier: lowering this
#: machine's protection is the main window's alone.
PHONE_READ_ONLY = frozenset({"guard.enabled"})


# ── locale ────────────────────────────────────────────────────────────────

_SUBTAGS = {"en": "en-US", "ja": "ja-JP", "ko": "ko-KR", "es": "es-ES", "fr": "fr-FR", "de": "de-DE",
            "pt": "pt-BR", "ru": "ru-RU", "vi": "vi-VN"}


def map_locale(tag: Any) -> str:
    """A phone's BCP 47 tag as one of the desktop's languages, or "" when it
    has none of them (the desktop's own language is used then)."""
    if not isinstance(tag, str) or not tag.strip() or len(tag) > 35:
        return ""
    parts = [p.lower() for p in tag.strip().replace("_", "-").split("-")]
    lang = parts[0]
    if lang == "zh":
        rest = set(parts[1:])
        if rest & {"hant", "tw", "hk", "mo"}:
            return "zh-TW"
        return "zh-CN"
    return _SUBTAGS.get(lang, "")


#: phoneId -> its mapped language ("" when unmapped), as the relay last said.
_phone_langs: dict[str, str] = {}


def set_phone_locale(phone_id: str, locale: Any) -> bool:
    """Remember a phone's language; True when it changed."""
    mapped = map_locale(locale)
    changed = _phone_langs.get(phone_id) != mapped
    _phone_langs[phone_id] = mapped
    return changed


def desktop_language() -> str:
    from . import app

    try:
        return prompt_skills.language(app.ui_settings_store.get())
    except Exception:  # noqa: BLE001 - no store in some tests
        return prompt_skills.DEFAULT_LANGUAGE


def phone_language(phone_id: str) -> str:
    return _phone_langs.get(phone_id) or desktop_language()


def prompt_language(trusted_ids: list[str], desktop: str) -> str:
    """The language of what is published once for every phone (prompts, cards
    for all): the phones' own when every trusted phone that reported one
    agrees, otherwise the desktop's."""
    reported = {_phone_langs[p] for p in trusted_ids if _phone_langs.get(p)}
    return reported.pop() if len(reported) == 1 else desktop


def _reset_for_test() -> None:
    global _lock_status, _host_state
    _phone_langs.clear()
    _lock_status = (0.0, {})
    _host_state = (0.0, {})
    _load_labels.cache_clear()


# ── labels ────────────────────────────────────────────────────────────────


@functools.cache
def _load_labels() -> dict[str, dict[str, str]]:
    try:
        return json.loads(LABELS_PATH.read_text("utf-8"))
    except (OSError, ValueError):
        log.warning("mobile settings labels are missing; phones get the keys")
        return {}


def _plural(text: str, count: Any) -> str:
    if "|" not in text or not isinstance(count, int):
        return text
    parts = [p.strip() for p in text.split("|")]
    if len(parts) == 2:
        return parts[0] if count == 1 else parts[1]
    return parts[0] if count == 0 else parts[1] if count == 1 else parts[-1]


def text(key: str, lang: str, **params: Any) -> str:
    """The window's text for ``key`` in ``lang``, then the desktop's language,
    then en-US; ``{name}`` placeholders filled from ``params``."""
    labels = _load_labels()
    found = ""
    for candidate in (lang, desktop_language(), FALLBACK_LANGUAGE):
        found = labels.get(candidate, {}).get(key, "")
        if found:
            break
    if not found:
        from . import mobile_settings_lists

        if mobile_settings_lists.has_own_text(key):
            return mobile_settings_lists.own_text(key, lang, **params)
        return key
    found = _plural(found, params.get("count", params.get("n")))
    return re.sub(r"\{(\w+)\}", lambda m: str(params.get(m.group(1), m.group(0))), found)


def has_text(key: str) -> bool:
    return bool(_load_labels().get(FALLBACK_LANGUAGE, {}).get(key))


# ── the catalog ───────────────────────────────────────────────────────────

Reader = Callable[[str], Awaitable[Any]]


@dataclass(frozen=True)
class Setting:
    """A registry setting, shown with the registry's type and tier."""

    key: str
    label: str = ""
    help: str = ""
    #: (value, label key, params) per enum value or limit word, in order.
    options: tuple[tuple[str, str, dict[str, Any]], ...] = ()


@dataclass(frozen=True)
class State:
    """A read-only state: ``read(lang)`` returns the words shown, or None to
    leave the row out."""

    id: str
    label: str
    read: Reader


@dataclass(frozen=True)
class Action:
    id: str
    label: str
    tier: str
    #: Runs the action: (ctx, row_id, args) -> (state, reason, message).
    run: Callable[["ActionContext"], Awaitable[tuple[str, str, str]]]
    #: Shown before sending (a label key), and when set on a tier b action the
    #: computer also asks on a card.
    confirm: str = ""
    help: str = ""
    #: The card's (title, body, items) for a tier b action; default: its label
    #: and the row it acts on.
    card: Callable[["ActionContext"], Awaitable[tuple[str, str, list[dict[str, str]]]]] | None = None
    #: Rows only: whether this action is offered on a row (default: every row).
    on_row: Callable[[dict[str, Any]], bool] | None = None
    #: lang -> [{value, label, ...}] the phone picks one of (``args.target``).
    choices: Callable[[str], Awaitable[list[dict[str, Any]]]] | None = None
    #: Shown in the warning colour on the phone; sent only when true, so the
    #: catalog of every other row is unchanged.
    destructive: bool = False


@dataclass(frozen=True)
class Field:
    """One editable column of a list's rows, set as ``<listId>.<fieldId>``."""

    id: str
    label: str
    #: bool, enum, text or color.
    type: str
    #: Writes it: (ctx, value) -> "" or a refusal reason; ``ctx.row`` is the row.
    write: Callable[["ActionContext", Any], Awaitable[str]]
    #: enum / color choices: (value, label key, params[, hex]) or lang -> [{value, label, hex?}].
    options: Any = ()
    max_length: int = 0
    tier: str = "a"
    #: ``{name}`` values for the label.
    params: dict[str, Any] = field(default_factory=dict)
    #: (row, new value) -> True when the change is asked on a card (tier b).
    asks: Callable[[dict[str, Any], Any], bool] | None = None
    #: (row, new value) -> False when a listed option does not fit this row.
    valid: Callable[[dict[str, Any], Any], bool] | None = None


@dataclass(frozen=True)
class ListItem:
    id: str
    label: str
    tier: str
    #: lang -> rows: {rowId, label, detail?, values, actions: [actionId]}.
    rows: Callable[[str], Awaitable[list[dict[str, Any]]]]
    fields: tuple[Field, ...] = ()
    #: Writes a new row order: (ctx, row ids) -> "" or a refusal reason.
    reorder: Callable[["ActionContext", list[str]], Awaitable[str]] | None = None
    #: Asks a new order on a card (tier b).
    reorder_asks: bool = False
    #: (rows, new row ids) -> False when the order is not one the list can take.
    reorder_valid: Callable[[list[dict[str, Any]], list[str]], bool] | None = None
    help: str = ""
    #: Re-read for the change push; False for a list read over the network.
    pushed: bool = True


@dataclass(frozen=True)
class Group:
    id: str
    label: str
    items: tuple[Any, ...]


@dataclass(frozen=True)
class Section:
    id: str
    label: str
    groups: tuple[Group, ...]


@dataclass
class ActionContext:
    phone_id: str
    lang: str
    row_id: str
    args: dict[str, Any]
    row: dict[str, Any] = field(default_factory=dict)
    #: The phone's request id, and the device id it was sent to.
    req_id: str = ""
    device_id: str = ""
    #: Fields the action adds to its result frame (e.g. ``sealed``).
    extra: dict[str, Any] = field(default_factory=dict)
    #: What the computer worked out itself (e.g. the file a card names); never from the phone.
    held: dict[str, Any] = field(default_factory=dict)


def _on_off(value: Any, lang: str) -> str:
    return text("settings-agent.on" if value else "settings-agent.off", lang)


async def _guard_state(lang: str) -> str:
    spec = reg.lookup("guard.enabled")
    assert spec is not None
    return _on_off(await reg.read(spec), lang)


async def _yolo_state(lang: str) -> str:
    from . import app
    from .db_executor import run_in_db_thread

    doc = await run_in_db_thread(app.ui_settings_store.get)
    # Stored as "1" / "0" by the Settings page; unset is on (registry _yolo).
    return _on_off(doc.get("agentTeam.yolo") != "0", lang)


def _joined(parts: list[str], lang: str) -> str:
    return ("、" if lang.startswith(("zh", "ja")) else ", ").join(parts)


_CLI_PERMISSION_PREFIX = "agentTeam.cliPermission."


async def _cli_permission_state(lang: str) -> str:
    """Each CLI's own override of the switch above, or "Follow global"."""
    from . import app
    from .db_executor import run_in_db_thread

    doc = await run_in_db_thread(app.ui_settings_store.get)
    parts = [f"{L._vendor_label(key.removeprefix(_CLI_PERMISSION_PREFIX))}: "  # noqa: SLF001
             f"{text('settings.cliPermission.mode-' + value, lang)}"
             for key, value in sorted(doc.items())
             if key.startswith(_CLI_PERMISSION_PREFIX) and value in ("force-on", "force-off")]
    return _joined(parts, lang) or text("settings.cliPermission.mode-inherit", lang)


async def _guard_rules_count(lang: str) -> str:
    from .db_executor import run_in_db_thread
    from .guard import runtime

    return str(len(await run_in_db_thread(lambda: runtime.store().rules_list())))


async def _terminal_protection_state(lang: str) -> str:
    """Categories on, of all of them."""
    from .db_executor import run_in_db_thread
    from .guard import runtime
    from .guard.terminal_policy import CATEGORY_IDS

    settings = await run_in_db_thread(lambda: runtime.store().terminal_settings())
    return f"{len(set(CATEGORY_IDS) - settings.disabled)}/{len(CATEGORY_IDS)}"


async def _webhooks_accept_state(lang: str) -> str:
    from . import app, webhook_triggers

    settings = await asyncio.to_thread(webhook_triggers.listener_settings, app.database)
    return _on_off(settings.get("enabled") is True, lang)


async def _webhooks_unattended_count(lang: str) -> str:
    from . import webhook_ws

    rows = await asyncio.to_thread(webhook_ws._service().store.list)  # noqa: SLF001
    return str(sum(1 for r in rows if r.get("unattended")))


async def _chat_allowed_count(lang: str) -> str | None:
    mgr = L._manager()  # noqa: SLF001
    return None if mgr is None else str(len(mgr.allow_list(None).get("entries") or []))


async def _chat_pairing_count(lang: str) -> str | None:
    mgr = L._manager()  # noqa: SLF001
    return None if mgr is None else str(len(mgr.pairing_list(None).get("requests") or []))


async def _external_mcp_state(lang: str) -> str:
    from .mcp_server import auth

    return _on_off(await asyncio.to_thread(auth.external_enabled), lang)


async def _credentials_count(lang: str) -> str | None:
    """How many credentials and keys the window's scan lists; never which."""
    from . import credentials_scan

    result = await credentials_scan.service().latest()
    return str(len(result.get("items") or [])) if result.get("ok") else None


async def _sync_scope_state(lang: str) -> str:
    from . import sync_scopes
    from .db_executor import run_in_db_thread

    scopes = await run_in_db_thread(sync_scopes.enabled_scopes)
    on = [text(f"settings.sync.scope-{scope}", lang) for scope, enabled in scopes.items() if enabled]
    return _joined(on, lang) or _on_off(False, lang)


async def _trusted_devices_count(lang: str) -> str | None:
    from . import server_link

    snapshot = await server_link.network_snapshot()
    if snapshot is None:
        return None
    return str(sum(1 for d in snapshot.get("devices") or [] if d.get("trustState") == "trusted"))


async def _cloud_state(lang: str) -> str:
    from . import server_link

    status = await server_link.status()
    connected = bool(status.get("connected"))
    return text("settings-agent.on" if connected else "settings-agent.off", lang)


_lock_status: tuple[float, dict[str, Any]] = (0.0, {})


async def _app_lock_status() -> dict[str, Any]:
    """App Lock's state from the Host, read once for all its rows of a catalog."""
    global _lock_status
    from . import app_lock_host

    at, cached = _lock_status
    if time.monotonic() - at < 2.0:
        return cached
    answer = await app_lock_host.request_status()
    status = answer if answer.get("ok") else {}
    _lock_status = (time.monotonic(), status)
    return status


def _lock_flag(name: str) -> Reader:
    async def read(lang: str) -> str | None:
        status = await _app_lock_status()
        return _on_off(status.get(name) is True, lang) if status else None

    return read


async def _lock_idle(lang: str) -> str | None:
    status = await _app_lock_status()
    if not status:
        return None
    minutes = status.get("idleMinutes")
    if not isinstance(minutes, int) or minutes <= 0:
        return _on_off(False, lang)
    return text("usage.settings-refresh-minutes", lang, n=minutes)


_host_state: tuple[float, dict[str, Any]] = (0.0, {})
_UNAVAILABLE = "settings.extensions.state.unavailable"


async def _host_settings_state() -> dict[str, Any]:
    """Browser control and plugin permission counts from the Host, read once
    for all their rows of a catalog; {} when the Host did not answer."""
    global _host_state
    from . import host_settings_state

    at, cached = _host_state
    if time.monotonic() - at < 2.0:
        return cached
    answer = await host_settings_state.request_state()
    state = answer if answer.get("ok") else {}
    _host_state = (time.monotonic(), state)
    return state


def _host_part(state: dict[str, Any], name: str) -> dict[str, Any]:
    part = state.get(name)
    return part if isinstance(part, dict) else {}


async def _browser_control_state(lang: str) -> str:
    """On while agents may call first-party tools and Navide Browser is
    installed and not disabled; "Unavailable" (never Off) when unread."""
    browser = _host_part(await _host_settings_state(), "browser")
    if not browser:
        return text(_UNAVAILABLE, lang)
    on = browser.get("firstPartyTools") is True and browser.get("installed") is True \
        and browser.get("disabled") is not True
    return _on_off(on, lang)


async def _plugin_permissions_state(lang: str) -> str:
    plugins = _host_part(await _host_settings_state(), "plugins")
    counts = [plugins.get(k) for k in ("installed", "withGrants", "shellFull")]
    if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in counts):
        return text(_UNAVAILABLE, lang)
    installed, granted, shell_full = counts
    return text("settings.extensions.permissionCounts", lang,
                installed=installed, granted=granted, shellFull=shell_full)


async def _native_backends_state(lang: str) -> str:
    enabled = _host_part(await _host_settings_state(), "plugins").get("nativeBackendsEnabled")
    return _on_off(enabled, lang) if isinstance(enabled, bool) else text(_UNAVAILABLE, lang)


def _updater_message(answer: dict[str, Any], lang: str) -> str:
    state = answer.get("state") if isinstance(answer.get("state"), dict) else {}
    status = state.get("status")
    if status == "available":
        return text("updater.available", lang, version=state.get("availableVersion", ""))
    if status == "downloading":
        return text("updater.downloading", lang, percent=state.get("percent", 0))
    if status == "downloaded":
        return text("updater.downloaded", lang)
    if status == "error":
        return text("updater.error", lang, message="")
    return text("updater.up-to-date", lang)


async def _update_check(ctx: ActionContext) -> tuple[str, str, str]:
    from .channels import app_update

    answer = await app_update.request_updater("check")
    if answer.get("error") == "no-host":
        return "refused", "no_window", ""
    if not answer.get("ok") and not isinstance(answer.get("state"), dict):
        return "refused", "failed", ""
    return "done", "", _updater_message(answer, ctx.lang)


async def _update_download(ctx: ActionContext) -> tuple[str, str, str]:
    from .channels import app_update

    answer = await app_update.request_updater("download")
    if answer.get("error") == "no-host":
        return "refused", "no_window", ""
    if not answer.get("ok"):
        return "refused", "failed", _updater_message(answer, ctx.lang)
    return "started", "", _updater_message(answer, ctx.lang)


async def _update_install(ctx: ActionContext) -> tuple[str, str, str]:
    from .channels import app_update

    answer = await app_update.request_install()
    if answer.get("error") == "no-host":
        return "refused", "no_window", ""
    return ("done", "", "") if answer.get("ok") else ("refused", "failed", "")


async def _sync_now(ctx: ActionContext) -> tuple[str, str, str]:
    from . import server_link

    results = await server_link.sync_now("")
    if any(r.get("skipped") or r.get("error") for r in results):
        return "refused", "failed", ""
    return "done", "", ""


async def _lock_now(ctx: ActionContext) -> tuple[str, str, str]:
    """Lock only: no frame can unlock App Lock."""
    from . import app_lock_host

    answer = await app_lock_host.request_lock()
    if answer.get("error") == "no-host":
        return "refused", "no_window", ""
    return ("done", "", "") if answer.get("ok") else ("refused", "failed", "")


_REFRESH = tuple((str(n), "usage.settings-refresh-minutes", {"n": n // 60}) for n in (60, 300, 900, 1800))
_IDLE_AFTER = (
    ("15", "settings.general.idle-reclaim-15m", {}), ("30", "settings.general.idle-reclaim-30m", {}),
    ("60", "settings.general.idle-reclaim-1h", {}), ("180", "settings.general.idle-reclaim-3h", {}),
    ("480", "settings.general.idle-reclaim-8h", {}), ("never", "settings.general.idle-reclaim-never", {}),
)
_FAILOVER = tuple((m, f"usage.failover-mode-{m}", {}) for m in ("off", "notify", "auto"))
_CAP_WORDS = (("auto", "settings-agent.auto", {}), ("unlimited", "settings-agent.no-limit", {}))


def _scheduler_items() -> tuple[Setting, ...]:
    return (
        Setting("scheduler.settings.max_runs_per_day"),
        Setting("scheduler.settings.agent_max_runs_per_day"),
        Setting("scheduler.settings.agent_min_every_ms"),
        Setting("scheduler.settings.max_every_ms"),
    )


CATALOG: tuple[Section, ...] = (
    Section("general", "settings.nav.general", (
        Group("general-behavior", "settings.section.general-behavior", (
            Setting("quota_failover.policy", help="usage.failover-hint", options=_FAILOVER),
            Setting("agentTeam.loopFailoverResume", help="usage.failover-loop-hint"),
            Setting("agentTeam.quotaResetResume", help="usage.quota-reset-resume-hint"),
            Setting("agentTeam.accounts.followSwitch", help="usage.follow-switch-hint"),
            Setting("agentTeam.paneRescue.auto", help="rescue.setting.auto-hint"),
            Setting("agentTeam.autoResumeOnReconnect"),
            Setting("agentTeam.resumeInterruptedOnLaunch"),
            Setting("agentTeam.usageBadge.enabled", help="usage.settings-hint"),
            Setting("agentTeam.usageBadge.refreshSec", options=_REFRESH),
        )),
        Group("resource-limits", "settings.section.resource-limits", (
            Setting("agentTeam.resources.autoReclaimIdlePanes"),
            Setting("agentTeam.idleReclaim", help="settings.general.idle-reclaim-hint"),
            Setting("agentTeam.idleReclaimMinutes", options=_IDLE_AFTER),
            Setting("agentTeam.resources.autoReclaim"),
            Setting("agentTeam.resources.idleMinutes"),
            Setting("agentTeam.resources.liveCliCap", options=_CAP_WORDS),
            Setting("agentTeam.resources.alerts"),
            Action("resources.reclaimNow", "settings.general.idle-reclaim-now", "a", L.reclaim_now,
                   confirm="resource.reclaim-confirm-title"),
        )),
        Group("scheduler", "settings.section.scheduler", _scheduler_items()),
        Group("message-log", "settings.section.message-log", (Setting("agent_message_log.retention_days"),)),
        Group("pipelines", "settings.section.pipelines", (
            Setting("pipeline.limits.max_loops"),
            Setting("pipeline.limits.max_tries"),
            Setting("pipeline.limits.max_retry_wait_ms"),
            Setting("pipeline.limits.max_subpipeline_depth"),
        )),
    )),
    Section("statusBadges", "settings.nav.statusBadges", (
        Group("statusBadges", "settings.nav.statusBadges", (
            ListItem("statusBadges", "settings.nav.statusBadges", "a", L.badge_rows, fields=(
                Field("name", "settings.accounts.cli.rename", "text", L.set_badge("name"), max_length=32),
                Field("color", "agentPane.settings.color", "color", L.set_badge("color"), options=L.badge_colors),
            )),
            Action("statusBadges.resetAll", "statusBadges.reset-all", "a", L.reset_all_badges),
        )),
    )),
    Section("appLock", "settings.nav.appLock", (
        Group("appLock", "settings.app-lock.section-lock", (
            State("appLock.enabled", "settings.app-lock.enabled", _lock_flag("enabled")),
            Action("appLock.lockNow", "settings.app-lock.lock-now", "a", _lock_now),
        )),
        Group("appLock-auto", "settings.app-lock.section-auto", (
            State("appLock.idle", "settings.app-lock.idle", _lock_idle),
            State("appLock.onScreenLock", "settings.app-lock.on-screen-lock", _lock_flag("lockOnScreenLock")),
            State("appLock.onSuspend", "settings.app-lock.on-suspend", _lock_flag("lockOnSuspend")),
            State("appLock.onStart", "settings.app-lock.on-start", _lock_flag("lockOnStart")),
        )),
    )),
    Section("accounts", "settings.nav.accounts", (
        Group("cli-accounts", "settings.accounts.cli.title", (
            ListItem("cli_profiles", "settings.accounts.cli.title", "a", L.account_rows,
                     fields=(Field("label", "settings.accounts.cli.rename", "text", L.rename_account, max_length=64),),
                     reorder=L.reorder_accounts),
        )),
    )),
    Section("cliAgents", "settings.nav.cliAgents", (
        Group("cli-agents-permissions", "settings.nav.cliAgents", (
            State("agentTeam.yolo", "settings.cliPermission.global-label", _yolo_state),
            State("agentTeam.cliPermission", "settings.cliPermission.title", _cli_permission_state),
        )),
        Group("cli-menu", "settings.cliAgents.title", (
            ListItem("cliAgents", "settings.cliAgents.title", "a", L.cli_rows, fields=(
                Field("shown", "settings.cliAgents.enabled", "bool", L.set_shown),
                Field("model", "settings.cliLaunch.model-label", "text", L.set_model_part("model"), max_length=128),
                Field("effort", "settings.cliLaunch.effort-label", "text", L.set_model_part("effort"), max_length=32),
                Field("push", "settings.pushChannels.title", "bool", L.set_push),
            ), reorder=L.reorder_clis),
            State("cliAgents.projectsOwn", "projects-own-cli-menu-label", L.projects_own_state),
        )),
    )),
    Section("agents", "settings.nav.agents", (
        Group("agents", "settings.nav.agents", (
            ListItem("agents", "settings.nav.agents", "a", L.agent_rows, fields=(
                Field("name", "agentPane.settings.name", "text", L.set_identity("name"), max_length=64),
                Field("color", "agentPane.settings.color", "color", L.set_identity("color"), options=L.agent_colors),
            )),
        )),
    )),
    Section("taskRouting", "taskRouting.nav", (
        Group("taskRouting", "taskRouting.scope.global", (
            # One row per candidate, "<category> · Choice n", in table order.
            ListItem("taskRouting", "taskRouting.nav", "b", L.routing_rows, fields=(
                Field("cli", "commander.create.cli", "enum", L.set_pick_part("cli"), options=L.routing_clis,
                      tier="b", asks=L.always),
                Field("account", "commander.create.account", "enum", L.set_pick_part("account"),
                      options=L.routing_accounts, tier="b", asks=L.always, valid=L.routing_fits("account")),
                Field("model", "spawn.model.label", "text", L.set_pick_part("model"), max_length=L.PICK_FIELD_MAX,
                      tier="b", asks=L.always, valid=L.routing_fits("model")),
                Field("effort", "spawn.model.effort-label", "enum", L.set_pick_part("effort"),
                      options=L.routing_efforts, tier="b", asks=L.always, valid=L.routing_fits("effort")),
            ), reorder=L.reorder_routing, reorder_asks=True, reorder_valid=L.routing_order_fits),
        )),
    )),
    Section("security", "guard.nav", (
        Group("guard", "guard.nav", (
            State("guard.enabled", "guard.master.title", _guard_state),
            State("guard.rules", "guard.rules.title", _guard_rules_count),
        )),
        Group("guard-terminal", "guard.terminal.title", (
            State("guard.terminal", "guard.terminal.title", _terminal_protection_state),
        )),
    )),
    Section("webhooks", "webhooks.triggers", (
        Group("webhooks", "webhooks.triggers", (
            State("webhooks.accept", "webhooks.enabled.title", _webhooks_accept_state),
            ListItem("webhooks", "webhooks.triggers", "b", L.webhook_rows, fields=(
                Field("enabled", "settings.cliAgents.filter-enabled", "bool", L.set_webhook,
                      tier="b", asks=L.turning_on),
            )),
            State("webhooks.unattended", "webhooks.unattended.title", _webhooks_unattended_count),
        )),
    )),
    Section("channels", "channels.global.title", (
        Group("channels", "channels.global.title", (
            ListItem("channelsGlobal", "channels.global.title", "b", L.channels_global, fields=(
                Field("enabled", "settings.cliAgents.filter-enabled", "bool", L.set_channels_global,
                      tier="b", asks=L.turning_on),
            )),
            ListItem("chatBots", "channels.bot.list", "b", L.bot_rows, fields=(
                Field("enabled", "settings.cliAgents.filter-enabled", "bool", L.set_bot_enabled,
                      tier="b", asks=L.turning_on),
                Field("name", "channels.bot.name", "text", L.rename_bot, max_length=64),
            )),
            ListItem("chatBindings", "channels.bot.section-chats", "a", L.binding_rows, fields=(
                Field("verbosity", "channels.pane.verbosity-label", "enum", L.set_verbosity, options=L.VERBOSITY),
            )),
            State("channels.allowed", "channels.allow.title", _chat_allowed_count),
            State("channels.pairing", "channels.pairing.title", _chat_pairing_count),
        )),
    )),
    Section("mcp", "settings.nav.mcp", (
        Group("mcp-external", "settings.mcp.external-access-title", (
            State("mcp.external", "settings.mcp.allow-external", _external_mcp_state),
        )),
    )),
    Section("credentials", "settings.nav.credentials", (
        Group("credentials", "settings.nav.credentials", (
            State("credentials.count", "settings.nav.credentials", _credentials_count),
        )),
    )),
    Section("sharing", "settings.nav.sharing", (
        Group("share-links", "settings.cloud.share.title", (
            ListItem("share.links", "settings.cloud.share.title", "a", L.share_rows, pushed=False),
            Action("share.create", "share-create", "b", L.create_share, card=L.share_card,
                   choices=L.share_choices),
            Action("share.revoke_all", "settings.cloud.share.revoke-all", "b", L.revoke_all_shares,
                   card=L.revoke_all_card, destructive=True),
        )),
    )),
    Section("cross-device", "settings.nav.crossDevice", (
        Group("sync", "settings.nav.crossDevice", (
            Action("sync.now", "settings.sync.now", "a", _sync_now),
            State("sync.connection", "settings.nav.crossDevice", _cloud_state),
            State("sync.scope", "settings.sync.title", _sync_scope_state),
            State("devices.trusted", "settings.p2p.trust.state-trusted", _trusted_devices_count),
        )),
    )),
    Section("extensions", "settings.nav.extensions", (
        Group("extensions-plugins", "settings.extensions.installedTitle", (
            State("extensions.browserControl", "settings.extensions.bundledBrowser", _browser_control_state),
            State("extensions.permissions", "settings.extensions.permissionDetails", _plugin_permissions_state),
        )),
        Group("extensions-native", "settings.extensions.developerNative", (
            State("extensions.nativeBackends", "settings.extensions.nativeBackends.enable", _native_backends_state),
        )),
    )),
    Section("updates", "settings.nav.updates", (
        Group("updates", "settings.nav.updates", (
            Action("updates.check", "updater.check", "a", _update_check),
            Action("updates.download", "updater.download", "a", _update_download),
            Action("updates.install", "updater.install", "b", _update_install,
                   confirm="updater.restart-confirm-title"),
        )),
    )),
)


def _all_items() -> list[Any]:
    return [item for section in CATALOG for group in section.groups for item in group.items]


def item_by_id(item_id: str) -> Any:
    return next((i for i in _all_items() if isinstance(i, (Setting, State)) and _item_id(i) == item_id), None)


def list_by_id(item_id: str) -> tuple[ListItem, Field | None] | None:
    """The list ``item_id`` names, with the field when it is ``<listId>.<fieldId>``."""
    for item in _all_items():
        if not isinstance(item, ListItem):
            continue
        if item_id == item.id:
            return item, None
        if item_id.startswith(item.id + "."):
            name = item_id[len(item.id) + 1:]
            found = next((f for f in item.fields if f.id == name), None)
            if found:
                return item, found
    return None


def action_by_id(action_id: str) -> Action | None:
    from . import mobile_settings_lists

    return next((i for i in [*_all_items(), *mobile_settings_lists.row_actions()]
                 if isinstance(i, Action) and i.id == action_id), None)


def _item_id(item: Any) -> str:
    return item.key if isinstance(item, Setting) else item.id


async def _options_of(options: Any, lang: str) -> list[dict[str, Any]]:
    if callable(options):
        return await options(lang)
    out = []
    for option in options:
        value, key, params = option[0], option[1], option[2]
        entry = {"value": value, "label": text(key, lang, **params)}
        if len(option) > 3:
            entry["hex"] = option[3]
        out.append(entry)
    return out


def _masked(words: str) -> str:
    """``words`` with credentials masked and share links cut, as on a prompt
    while Guard is on, whatever its switch says.
    Read whole: a long name must not come back cut, as if it were masked."""
    from . import mobile_words

    return mobile_words.shown(words, len(words), always=True)


#: Fields shown as they are: a model's own name can look like a key.
_SHOWN_AS_IS = ("model", "effort")


def _shown(words: Any) -> Any:
    """Words someone wrote, as a phone shows them: masked while Guard is on,
    as a chat's are, and Navide's own bot credentials always. Never for what a phone sends back to say which one it
    means (row ids, option values)."""
    from . import mobile_words

    return mobile_words.shown(words, len(words)) if isinstance(words, str) else words


def _writes_a_mask(old: Any, value: Any) -> bool:
    """Whether ``value`` is a masked name on its way back: a phone that shows
    ``old`` masked would save the mask over it. Not by Guard's switch: the
    phone may have loaded the name before Guard was turned off."""
    from .channels import redact
    from .mobile_mask import ELLIPSIS, MASK

    if not isinstance(old, str) or not isinstance(value, str) or value == old:
        return False
    masked = _masked(old)
    return masked != old and (value == masked or MASK in value or redact.REDACTED in value
                              or (ELLIPSIS in value and ELLIPSIS not in old))  # a share link, cut


async def _describe_list(item: ListItem, lang: str) -> dict[str, Any]:
    from . import mobile_settings_lists

    rows = await item.rows(lang)
    names = {f.id for f in item.fields if f.type == "text" and f.id not in _SHOWN_AS_IS}
    actions = {a.id: a for a in mobile_settings_lists.row_actions()}
    shown = []
    for row in rows:
        entry = {k: v for k, v in row.items() if k != "actions" and not k.startswith("_")}
        entry.update({k: _shown(entry[k]) for k in ("label", "detail") if k in entry})
        entry["values"] = {k: _shown(v) if k in names else v for k, v in row["values"].items()}
        entry["actions"] = []
        for action_id in row.get("actions", []):
            action = actions[action_id]
            described = {"actionId": action_id, "label": text(action.label, lang)}
            if action.confirm:
                described["confirmText"] = text(action.confirm, lang)
            if action.destructive:
                described["destructive"] = True
            entry["actions"].append(described)
        shown.append(entry)
    fields = []
    for f in item.fields:
        out: dict[str, Any] = {"id": f.id, "label": text(f.label, lang, **f.params), "type": f.type, "value": None,
                               "writable": True, "tier": f.tier}
        if f.type in ("enum", "color"):
            out["options"] = [{**o, "label": _shown(o["label"])} for o in await _options_of(f.options, lang)]
        if f.type == "text":
            out["maxLength"] = f.max_length
        fields.append(out)
    described = {"id": item.id, "label": text(item.label, lang), "type": "list", "value": None,
                 "writable": bool(item.fields or item.reorder), "tier": item.tier, "rows": shown,
                 "reorder": item.reorder is not None, "fields": fields}
    if item.help:
        described["help"] = text(item.help, lang)
    return described


def _label_key(item: Setting) -> str:
    spec = reg.lookup(item.key)
    return item.label or (spec.label_key if spec else "") or item.key


def _help_key(item: Setting) -> str:
    if item.help:
        return item.help
    hint = _label_key(item) + "-hint"
    return hint if has_text(hint) else ""


def label_keys() -> list[str]:
    """Every key the catalog and its cards word, for the labels generator."""
    keys: list[str] = [
        "settings-agent.title", "settings-agent.body", "settings-agent.an-agent", "settings-agent.on",
        "settings-agent.off", "settings-agent.no-limit", "settings-agent.auto", "updater.available",
        "updater.downloading", "updater.downloaded", "updater.error", "updater.up-to-date",
        "updater.restart-confirm-body", "settings-agent.decide-failed", "settings.privacy.not-sent-yet",
        "settings.extensions.state.unavailable", "settings.extensions.permissionCounts",
        *(f"settings.cliPermission.mode-{m}" for m in ("inherit", "force-on", "force-off")),
        *(f"settings.sync.scope-{s}" for s in ("prompts", "mcp", "skills", "memory")),
    ]
    for section in CATALOG:
        keys.append(section.label)
        for group in section.groups:
            keys.append(group.label)
            for item in group.items:
                if isinstance(item, Setting):
                    keys.append(_label_key(item))
                    keys.append(item.help or _label_key(item) + "-hint")
                    keys.extend(o[1] for o in item.options)
                else:
                    keys.append(item.label)
                    if isinstance(item, Action) and item.confirm:
                        keys.append(item.confirm)
                    if isinstance(item, ListItem):
                        if item.help:
                            keys.append(item.help)
                        for f in item.fields:
                            keys.append(f.label)
                            if not callable(f.options):
                                keys.extend(o[1] for o in f.options)
    from . import mobile_settings_lists

    for action in mobile_settings_lists.row_actions():
        keys.append(action.label)
        if action.confirm:
            keys.append(action.confirm)
    keys.extend(mobile_settings_lists.LABEL_KEYS)
    keys.extend(spec.label_key for spec in reg.specs() if spec.label_key)
    # Words the window has no key for are kept beside the lists, not in the labels file.
    return [k for k in dict.fromkeys(keys) if not mobile_settings_lists.has_own_text(k)]


def _phone_tier(spec: reg.Spec) -> str:
    return "c" if spec.key in PHONE_READ_ONLY else spec.tier


#: Statuses a request ends in; anything else (pending, being applied) is not yet.
_SETTLED = ("completed", "rejected", "failed", "expired")


def _outcome(record: dict[str, Any], card: "Card") -> str:
    """What a settled request's card tells the phones: approved / rejected when
    the decision that won is one a phone was answering, expired, otherwise
    decided elsewhere. Set from the record, after the decision, never before."""
    status = record.get("status")
    if status == "expired":
        return "expired"
    if status == "completed" and True in card.answering:
        card.outcome = "approved"
    elif status == "rejected" and False in card.answering:
        card.outcome = "rejected"
    else:
        card.outcome = "decided_elsewhere"
    return card.outcome


def phone_decidable(key: str) -> bool:
    """Whether a phone may decide a settings request for ``key``: a tier b
    setting the phone's catalog shows as writable, never one only the main
    window decides."""
    from . import settings_changes

    item = item_by_id(key)
    spec = reg.lookup(key)
    return (
        isinstance(item, Setting)
        and spec is not None
        and spec.key == key
        and spec.store is not None
        and spec.tier == "b"
        and _phone_tier(spec) == "b"
        and key not in settings_changes.MAIN_WINDOW_ONLY
    )


def _options(item: Setting, lang: str) -> list[dict[str, Any]]:
    return [{"value": v, "label": text(k, lang, **p)} for v, k, p in item.options]


async def _describe(item: Any, lang: str) -> dict[str, Any] | None:
    if isinstance(item, ListItem):
        return await _describe_list(item, lang)
    if isinstance(item, Action):
        out: dict[str, Any] = {"id": item.id, "label": text(item.label, lang), "type": "action", "value": None,
                               "writable": True, "tier": item.tier, "actionId": item.id}
        if item.confirm:
            out["confirmText"] = text(item.confirm, lang)
        if item.choices is not None:
            out["choices"] = [{**c, "label": _shown(c["label"])} for c in await item.choices(lang)]
        if item.destructive:
            out["destructive"] = True
        return out
    if isinstance(item, State):
        value = await item.read(lang)
        if value is None:
            return None
        return {"id": item.id, "label": text(item.label, lang), "type": "state", "value": value,
                "writable": False, "tier": "c"}
    spec = reg.lookup(item.key)
    if spec is None or spec.store is None:
        return None
    tier = _phone_tier(spec)
    out = {"id": spec.key, "label": text(_label_key(item), lang), "value": await reg.read(spec),
           "writable": tier != "c", "tier": tier}
    help_key = _help_key(item)
    if help_key:
        out["help"] = text(help_key, lang)
    if spec.type == "bool":
        out["type"] = "bool"
    elif spec.type == "enum":
        out["type"] = "enum"
        out["options"] = _options(item, lang) or [{"value": v, "label": v} for v in spec.enum]
    elif spec.type == "limit":
        out.update(type="limit", min=spec.low, max=spec.high,
                   words=_options(item, lang) or [{"value": w, "label": w} for w in spec.words])
    else:
        out.update(type="int", min=spec.low, max=spec.high)
        if spec.nullable:
            out["nullable"] = True
    if spec.unit and out["type"] in ("int", "limit"):
        out["unit"] = spec.unit
    return out


def _value_entry(described: dict[str, Any]) -> dict[str, Any]:
    entry = {"id": described["id"], "value": described["value"], "writable": described["writable"]}
    if "rows" in described:
        entry["rows"] = described["rows"]
    return entry


async def build_catalog(lang: str) -> list[dict[str, Any]]:
    sections = []
    for section in CATALOG:
        groups = []
        for group in section.groups:
            items = [d for d in [await _describe_safe(i, lang) for i in group.items] if d is not None]
            if items:
                groups.append({"id": group.id, "label": text(group.label, lang), "items": items})
        if groups:
            sections.append({"id": section.id, "label": text(section.label, lang), "groups": groups})
    return sections


async def _describe_safe(item: Any, lang: str) -> dict[str, Any] | None:
    try:
        return await _describe(item, lang)
    except Exception:  # noqa: BLE001 - one unreadable row never hides the rest
        log.exception("could not read %s for a phone", _item_id(item) if not isinstance(item, Action) else item.id)
        return None


async def read_values(lang: str, ids: list[str] | None = None) -> list[dict[str, Any]]:
    out = []
    for item in _all_items():
        if isinstance(item, Action):
            continue
        if ids is not None and _item_id(item) not in ids:
            continue
        if ids is None and isinstance(item, ListItem) and not item.pushed:
            continue
        described = await _describe_safe(item, lang)
        if described is not None:
            out.append(_value_entry(described))
    return out


def value_words(item: Setting | None, key: str, value: Any, lang: str) -> str:
    """A value as a card words it: On/Off, No limit, an option's label, a number with its unit."""
    if isinstance(value, bool):
        return _on_off(value, lang)
    spec = reg.lookup(key)
    if value is None or (spec is not None and value in spec.unlimited):
        return text("settings-agent.no-limit", lang)
    if item is not None:
        for v, k, p in item.options:
            if v == value:
                return text(k, lang, **p)
    if value == "auto":
        return text("settings-agent.auto", lang)
    if spec is not None and spec.unit and isinstance(value, int):
        return f"{value} {spec.unit}"
    return str(value)


def setting_label(key: str, lang: str) -> str:
    item = item_by_id(key)
    if isinstance(item, Setting):
        return text(_label_key(item), lang)
    spec = reg.lookup(key)
    if spec is not None and spec.label_key and has_text(spec.label_key):
        return text(spec.label_key, lang)
    return reg.display_name(key, lang)


# ── confirmation cards ────────────────────────────────────────────────────


@dataclass
class Card:
    confirm_id: str
    title: str
    body: str
    items: list[dict[str, str]]
    expires_at: int
    #: The settings request behind it (decided through settings_changes), or "".
    approval_id: str = ""
    #: An agent's change request behind it (decided through change_gate), or "";
    #: ``gate_items`` maps the card's item ids to the request's.
    gate_id: str = ""
    gate_items: dict[str, str] = field(default_factory=dict)
    #: An action card's work, run on approval.
    action: Action | None = None
    context: ActionContext | None = None
    #: The phone it is for. Each phone has a card of its own.
    phone_id: str = ""
    #: Set once a phone decided it: the outcome the other phones are told.
    outcome: str = ""
    #: The answers from phones still being decided (approve True / reject False).
    answering: list[bool] = field(default_factory=list)
    #: Why it was not sent, or the relay did not take it.
    error: str = ""
    #: What it runs is a destructive catalog action: the phone shows Approve in
    #: the warning colour. Display only, never in digest() unless ``wording``
    #: is sent; sent only when true.
    destructive: bool = False
    #: An agent's change request of a kind the computer alone answers
    #: (change_gate NOTICE_ONLY_KINDS): the phone shows it as a notice with no
    #: buttons, and an answer to it is refused. Display only, never in
    #: digest(); sent only when true.
    notice_only: bool = False
    #: A change card's wording as sent to its phone(s), wire names
    #: (mobile_pairing.CONFIRM_WORDING_KEYS); kept as sent, never worded again.
    wording: dict[str, Any] = field(default_factory=dict)
    timer: asyncio.Task | None = field(default=None, repr=False)

    def digest(self) -> str:
        return mobile_pairing.confirm_digest(self.title, self.body, self.items, self.expires_at,
                                             self.wording, self.destructive)

    def content(self) -> dict[str, Any]:
        """What is sealed for the phone."""
        out: dict[str, Any] = {"title": self.title, "body": self.body, "items": self.items}
        if self.gate_id and len(self.items) > 1 and not self.notice_only:
            # Items can be ticked: an approval may name the ones to carry out.
            out["selectable"] = True
        if self.destructive:
            out["destructive"] = True
        if self.notice_only:
            out["noticeOnly"] = True
        out.update(self.wording)
        return out


# ── the per-link service ──────────────────────────────────────────────────

Carry = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]
#: A trusted phone's entry -> its E2E key to seal for, or None.
PhoneKey = Callable[[dict[str, Any]], bytes | None]
#: (kind, frame, trusted entry, header) -> (reason, inner, signed digest). Blocking.
OpenFrame = Callable[[str, dict[str, Any], dict[str, Any] | None, mobile_e2e.Header],
                     tuple[str, dict[str, Any] | None, str]]

#: A phone's frame -> the kind that answers it.
_ANSWER_KIND = {"settings.get": "settings.values", "settings.set": "settings.set.result",
                "settings.action": "settings.action.result", "confirm.answer": "confirm.answer.result"}
#: Kinds that say what went wrong in ``error``; the others in ``state`` and ``reason``.
_VIEW_KINDS = ("settings.catalog", "settings.values")


def _error_code(reply: dict[str, Any]) -> str:
    error = reply.get("error") if isinstance(reply.get("error"), dict) else {}
    return str(error.get("code") or "")


def _went_wrong(kind: str, reason: str) -> dict[str, Any]:
    return {"error": reason} if kind in _VIEW_KINDS else {"state": "refused", "reason": reason}


REV_FILENAME = "mobile-settings-rev.json"
#: A changed frame's items, leaving room for rev in what a kind may seal (mobile_e2e.INNER_MAX).
CHANGED_BODY_MAX_BYTES = 10 * 1024


def _chunks(items: list[dict[str, Any]], cap: int) -> list[list[dict[str, Any]]]:
    out: list[list[dict[str, Any]]] = [[]]
    size = 0
    for item in items:
        n = len(json.dumps(item, ensure_ascii=False).encode("utf-8"))
        if out[-1] and size + n > cap:
            out.append([])
            size = 0
        out[-1].append(item)
        size += n
    return out


def _rev_path() -> Any:
    return mobile_pairing.trusted_path().parent / REV_FILENAME


def _stored_rev() -> int:
    """The newest rev this computer sent, across restarts (0 when none)."""
    try:
        rev = json.loads(_rev_path().read_text("utf-8")).get("rev")
    except (OSError, ValueError, AttributeError):
        return 0
    return rev if isinstance(rev, int) and not isinstance(rev, bool) else 0


def _store_rev(rev: int) -> None:
    path = _rev_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"rev": rev}), "utf-8")
        tmp.replace(path)
    except OSError:
        log.warning("the settings rev could not be saved")


def _next_rev(last: int) -> int:
    """A rev never goes back, a restart or a clock set back included."""
    return max(last + 1, int(time.time() * 1000))


def _bad_req_id(value: Any) -> bool:
    return not isinstance(value, str) or not 1 <= len(value) <= REQ_ID_MAX


class MobileSettings:
    """What one navide-server link does for phones' settings frames."""

    def __init__(self, carry: Carry, device_id: Callable[[], str],
                 connected: Callable[[], bool] = lambda: True,
                 phone_key: PhoneKey = lambda phone: None,
                 open_frame: OpenFrame = lambda *a: (mobile_e2e.BAD_SIGNATURE, None, "")) -> None:
        self._carry = carry
        self._phone_key = phone_key
        self._open_frame = open_frame
        self._device_id = device_id
        self._connected = connected
        # A catalog sent with it counts as shown, even if nothing changes
        # before the next restart: kept on disk at once while a phone is
        # trusted, else before it first goes out (_keep_rev). No phone, no file.
        self.rev = _next_rev(_stored_rev())
        self._rev_kept = False
        if mobile_pairing.load_trusted():
            self._keep_rev_now()
        self.cards: dict[str, Card] = {}
        self._last_values: dict[str, dict[str, Any]] | None = None
        # approval id -> why the relay refused the card of a phone's own request.
        self._dirty = asyncio.Event()
        # Background pushes, kept so they are not collected mid-flight.
        self._tasks: set[asyncio.Task] = set()
        # Requests whose card is on its way out.
        self._carding: set[str] = set()

    # -- relay frames --------------------------------------------------------

    async def _send(self, verb: str, payload: dict[str, Any]) -> dict[str, Any]:
        size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        cap = CATALOG_MAX_BYTES if verb == "mobile.settings.catalog" else FRAME_MAX_BYTES
        if size > cap:
            log.warning("%s is %d bytes, over the relay's %d; sending anyway", verb, size, cap)
        reply = await self._carry(verb, payload)
        if not reply.get("ok"):
            log.debug("navide-server refused %s: %s", verb, reply.get("error"))
        return reply

    def _spawn(self, coro: Awaitable[Any]) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _seal(self, kind: str, outer: dict[str, Any], inner: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """``outer`` with ``inner`` sealed for its phone, or ({}, why not)."""
        phone = await asyncio.to_thread(mobile_pairing.trusted_phone, str(outer["phoneId"]))
        key = self._phone_key(phone) if phone else None
        if key is None:
            return {}, "NO_KEY"
        at = int(time.time() * 1000)
        header = mobile_e2e.settings_header(
            kind, self._device_id(), str(outer["phoneId"]), str(outer.get("confirmId") or outer.get("reqId") or ""), at,
            str(outer["expiresAt"]) if kind == "confirm" else "")
        text_ = json.dumps(inner, ensure_ascii=False, separators=(",", ":"))
        try:
            sealed = await asyncio.to_thread(mobile_e2e.seal, header, text_, key, mobile_e2e_state.sign)
        except mobile_e2e.TooLarge:
            return {}, "TOO_LARGE"
        except Exception:  # noqa: BLE001 - the reason is never logged
            return {}, "NOT_SEALED"
        return {**outer, "at": at, "e2e": sealed.e2e}, ""

    async def _send_sealed(self, kind: str, outer: dict[str, Any], inner: dict[str, Any], *, retry: bool = False,
                           still_current: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Never sent any other way: without a key, or over the size, nothing goes."""
        frame, why = await self._seal(kind, outer, inner)
        if why:
            log.warning("mobile.%s not sent to a phone: %s", kind, why)
            return {"ok": False, "error": {"code": why, "message": "it could not be sealed for the phone"}}
        if retry:
            return await self._send_retrying(f"mobile.{kind}", frame, still_current)
        return await self._send(f"mobile.{kind}", frame)

    def _envelope(self, kind: str, phone_id: str, req_id: Any) -> dict[str, Any]:
        out = {"phoneId": phone_id, "reqId": req_id}
        return {**out, "deviceId": self._device_id()} if kind in _VIEW_KINDS else out

    async def _answer_sealed(self, kind: str, phone_id: str, req_id: Any, inner: dict[str, Any]) -> None:
        """The answer a phone waits on. One that does not fit still comes: a
        view says so, and a result keeps its state, since the change may be
        made, and leaves out its longest fields."""
        envelope = self._envelope(kind, phone_id, req_id)
        reply = await self._send_sealed(kind, envelope, inner)
        if _error_code(reply) == "TOO_LARGE":
            short = ({"error": mobile_e2e.TOO_LARGE} if kind in _VIEW_KINDS
                     else {k: v for k, v in inner.items() if k not in ("value", "message")})
            await self._send_sealed(kind, envelope, short)

    async def _refuse_unsealed(self, kind: str, phone_id: str, req_id: Any, reason: str) -> None:
        """The one answer that goes unsealed: a reason code and nothing else,
        for a phone there may be no key to seal for."""
        await self._send(f"mobile.{kind}", {**self._envelope(kind, phone_id, req_id), **_went_wrong(kind, reason)})

    async def _open(self, kind: str, data: dict[str, Any]) -> dict[str, Any] | None:
        """What a phone sealed, or None once it was told why it was not taken."""
        phone_id, req_id, answer = str(data.get("phoneId") or ""), data.get("reqId"), _ANSWER_KIND[kind]
        try:
            phone = await asyncio.to_thread(mobile_pairing.trusted_phone, phone_id, True)
        except mobile_pairing.TrustStoreUnreadable:
            # Never taken as "no pin": nothing is accepted until it reads again.
            log.warning("dropping a phone's %s: the trusted phone list is unreadable", kind)
            return None
        reason = mobile_e2e.downgrade_reason(kind, data, mobile_e2e_state.is_pinned(phone))
        if not reason and ("e2e" not in data or phone is None or self._phone_key(phone) is None):
            reason = mobile_e2e.E2E_REQUIRED
        if reason:
            log.warning("refusing a phone's %s: %s", kind, reason)
            await self._refuse_unsealed(answer, phone_id, req_id, reason)
            return None
        sent_at = data.get("sentAt")
        header = mobile_e2e.settings_header(kind, str(data.get("deviceId") or ""), phone_id, str(req_id),
                                            sent_at if mobile_e2e.is_epoch_ms(sent_at) else 0)
        reason, inner, _digest = await asyncio.to_thread(self._open_frame, kind, data, phone, header)
        if reason != mobile_e2e.OK or inner is None:
            log.warning("refusing a phone's %s: %s", kind, reason)
            await self._answer_sealed(answer, phone_id, req_id, _went_wrong(answer, reason))
            return None
        return inner

    async def _send_retrying(self, verb: str, payload: dict[str, Any],
                             still_current: Callable[[], bool] | None = None) -> dict[str, Any]:
        """``still_current``, when given, is asked before every try: once it
        says no, nothing more goes out (a card cleared during a backoff)."""
        reply: dict[str, Any] = {}
        for attempt in range(PUSH_TRIES):
            if still_current is not None and not still_current():
                return {"ok": False, "error": {"code": "GONE", "message": "no longer current"}}
            try:
                reply = await self._send(verb, payload)
            except Exception as err:  # noqa: BLE001 - only the kind is logged
                reply = {"ok": False, "error": {"code": "INTERNAL", "message": type(err).__name__}}
            if reply.get("ok"):
                return reply
            error = reply.get("error") if isinstance(reply.get("error"), dict) else {}
            if str(error.get("code") or "") not in _PUSH_RETRY_CODES or attempt == PUSH_TRIES - 1:
                break
            await asyncio.sleep(PUSH_BACKOFF_S[min(attempt, len(PUSH_BACKOFF_S) - 1)])
        error = reply.get("error") if isinstance(reply.get("error"), dict) else {}
        log.warning("%s did not reach the phones: %s", verb, error.get("code") or "refused")
        return reply

    async def drain(self) -> None:
        """Wait for the background pushes in flight (tests, shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def _lang(self, data: dict[str, Any]) -> str:
        phone_id = str(data.get("phoneId") or "")
        if "locale" in data:
            set_phone_locale(phone_id, data.get("locale"))
        return phone_language(phone_id)

    async def on_list(self, data: dict[str, Any]) -> None:
        phone_id, req_id = str(data.get("phoneId") or ""), data.get("reqId")
        if _bad_req_id(req_id):
            return
        phone = await asyncio.to_thread(mobile_pairing.trusted_phone, phone_id)
        if phone is None:
            return
        lang = self._lang(data)
        if self._phone_key(phone) is None:
            await self._refuse_unsealed("settings.catalog", phone_id, req_id, mobile_e2e.E2E_REQUIRED)
            return
        sections = await build_catalog(lang)
        await self._keep_rev()
        await self._answer_sealed("settings.catalog", phone_id, req_id, {"rev": self.rev, "sections": sections})

    async def on_get(self, data: dict[str, Any]) -> None:
        phone_id, req_id = str(data.get("phoneId") or ""), data.get("reqId")
        if _bad_req_id(req_id):
            return
        inner = await self._open("settings.get", data)
        if inner is None:
            return
        # Reading changes nothing, so the clock is checked and a repeat is not.
        stale = mobile_pairing.check_clock(data.get("sentAt"))
        if stale:
            await self._answer_sealed("settings.values", phone_id, req_id, {"error": stale})
            return
        ids = inner.get("ids")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            ids = []
        # Unknown ids are left out; the relay holds a phone to GET_IDS_MAX.
        items = await read_values(self._lang(data), ids[:GET_IDS_MAX])
        await self._keep_rev()
        await self._answer_sealed("settings.values", phone_id, req_id, {"rev": self.rev, "items": items})

    def _keep_rev_now(self) -> None:
        _store_rev(self.rev)
        self._rev_kept = True

    async def _keep_rev(self) -> None:
        if not self._rev_kept:
            await asyncio.to_thread(self._keep_rev_now)

    # -- set -----------------------------------------------------------------

    async def on_set(self, data: dict[str, Any]) -> None:
        phone_id, req_id = str(data.get("phoneId") or ""), data.get("reqId")
        if _bad_req_id(req_id):
            return
        inner = await self._open("settings.set", data)
        if inner is not None:
            await self._answer_sealed("settings.set.result", phone_id, req_id,
                                      await self._set(data, inner, phone_id, str(req_id)))

    async def _set(self, data: dict[str, Any], inner: dict[str, Any], phone_id: str, req_id: str) -> dict[str, Any]:
        item_id, row_id, value_json = inner.get("id"), inner.get("rowId", ""), inner.get("valueJson")
        if not all(isinstance(v, str) for v in (item_id, row_id, value_json)):
            return {"state": "refused", "reason": "invalid_value"}
        verdict = mobile_pairing.check_fresh(data.get("sentAt"), f"settings:{phone_id}:{req_id}")
        if verdict:
            log.warning("refusing a phone's settings change %s: %s", item_id, verdict)
            return {"state": "refused", "reason": verdict}
        lang = self._lang(data)
        target = list_by_id(item_id)
        if target is not None:
            return await self._set_list(target, phone_id, lang, row_id, value_json)
        item = item_by_id(item_id)
        if item is None:
            return {"state": "refused", "reason": "unknown"}
        if isinstance(item, State):
            return {"state": "refused", "reason": "read_only"}
        spec = reg.lookup(item.key)
        if spec is None or spec.store is None:
            return {"state": "refused", "reason": "unknown"}
        if _phone_tier(spec) == "c":
            return {"state": "refused", "reason": "read_only"}
        if row_id:
            return {"state": "refused", "reason": "invalid_value"}
        try:
            value = json.loads(value_json)
        except ValueError:
            return {"state": "refused", "reason": "invalid_value"}
        from . import settings_changes

        phone = await asyncio.to_thread(mobile_pairing.trusted_phone, phone_id) or {}
        actor = {"kind": settings_changes.PHONE_ACTOR, "phoneId": phone_id,
                 "name": str(phone.get("deviceName") or ""), "lang": lang}
        out = await settings_changes.propose(spec.key, value, actor=actor, reason="phone")
        if out.get("ok") and out.get("approval_id"):
            # The phone's own request: its card goes out here, after propose
            # returned, so the window never waits on the relay for it.
            return await self._own_request_card(str(out["approval_id"]), lang)
        return self._propose_result(out, lang)

    async def _own_request_card(self, approval_id: str, lang: str) -> dict[str, Any]:
        from . import settings_changes

        record = settings_changes.requests.get(approval_id)
        if record is None or record.get("status") != "pending":
            return {"state": "refused", "reason": "failed"}
        card = await self._request_card(record)
        if card is not None and card.error == "":
            return {"state": "needs_confirm", "confirmId": card.confirm_id}
        # Without its card the request is withdrawn, not left waiting in the
        # window for an answer the phone can never give.
        why = card.error if card is not None else "refused"
        await settings_changes.withdraw(approval_id, "the confirmation card could not reach the phone")
        return {"state": "refused", "reason": "failed",
                "message": text("settings-agent.decide-failed", lang, error=why)}

    async def _set_list(self, target: tuple[ListItem, Field | None], phone_id: str, lang: str, row_id: str,
                        value_json: str) -> dict[str, Any]:
        lst, fld = target
        try:
            value = json.loads(value_json)
        except ValueError:
            return {"state": "refused", "reason": "invalid_value"}
        rows = await lst.rows(lang)
        ctx = ActionContext(phone_id=phone_id, lang=lang, row_id=row_id, args={})
        if fld is None:
            # The list's own id with no row sets the row order.
            ids = [r["rowId"] for r in rows]
            if (lst.reorder is None or row_id or not isinstance(value, list)
                    or sorted(map(str, value)) != sorted(ids) or len(value) != len(ids)):
                return {"state": "refused", "reason": "invalid_value" if lst.reorder else "read_only"}
            if value == ids:
                return {"state": "unchanged", "value": value}
            if lst.reorder_valid is not None and not lst.reorder_valid(rows, value):
                return {"state": "refused", "reason": "invalid_value"}
            write = lst.reorder
            if lst.reorder_asks:
                label = text(lst.label, lang)
                card = await self._run_card(ctx, text("settings-agent.title", lang), label, [],
                                            lambda c: write(c, value))
                return self._card_result(card)
            reason = await write(ctx, value)
            if reason:
                return {"state": "refused", "reason": reason}
            self.mark_dirty()
            return {"state": "applied", "value": value}
        row = next((r for r in rows if r["rowId"] == row_id), None)
        if row is None:
            return {"state": "refused", "reason": "stale"}
        ctx.row = row
        if not await self._valid_field(fld, value, lang) or (fld.valid is not None and not fld.valid(row, value)):
            return {"state": "refused", "reason": "invalid_value"}
        old = row.get("values", {}).get(fld.id)
        if old == value and type(old) is type(value):
            return {"state": "unchanged", "value": value}
        if _writes_a_mask(old, value):
            return {"state": "refused", "reason": "invalid_value"}
        if fld.asks is not None and fld.asks(row, value):
            line = (f"{_shown(row.get('label', ''))} · {text(fld.label, lang)}: "
                    f"{await self._field_words(fld, old, lang)} → {await self._field_words(fld, value, lang)}")
            card = await self._run_card(ctx, text("settings-agent.title", lang), text(lst.label, lang),
                                        [{"id": f"{lst.id}.{fld.id}", "label": line}],
                                        lambda c: fld.write(c, value))
            return self._card_result(card)
        reason = await fld.write(ctx, value)
        if reason:
            return {"state": "refused", "reason": reason}
        self.mark_dirty()
        return {"state": "applied", "value": value}

    async def _valid_field(self, fld: Field, value: Any, lang: str) -> bool:
        if fld.type == "bool":
            return isinstance(value, bool)
        if fld.type == "text":
            return isinstance(value, str) and len(value) <= fld.max_length and value == value.strip()
        if fld.type in ("enum", "color"):
            return isinstance(value, str) and value in [o["value"] for o in await _options_of(fld.options, lang)]
        return False

    async def _field_words(self, fld: Field, value: Any, lang: str) -> str:
        if isinstance(value, bool):
            return _on_off(value, lang)
        if fld.type in ("enum", "color"):
            for option in await _options_of(fld.options, lang):
                if option["value"] == value:
                    return _shown(option["label"])
        if value in (None, ""):
            return "—"
        return str(value) if fld.id in _SHOWN_AS_IS else _shown(str(value))

    @staticmethod
    def _card_result(card: "Card | None") -> dict[str, Any]:
        if card is None:
            return {"state": "refused", "reason": "failed"}
        return {"state": "needs_confirm", "confirmId": card.confirm_id}

    async def _run_card(self, ctx: ActionContext, title: str, body: str, items: list[dict[str, str]],
                        run: Callable[[ActionContext], Awaitable[str]]) -> "Card | None":
        """A card for this phone alone that runs ``run`` when approved."""

        async def work(c: ActionContext) -> tuple[str, str, str]:
            reason = await run(c)
            self.mark_dirty()
            return ("refused", reason, "") if reason else ("done", "", "")

        card = Card(confirm_id=secrets.token_urlsafe(16), title=title, body=body, items=items,
                    expires_at=int((time.time() + ACTION_CARD_TTL_S) * 1000),
                    action=Action("list.change", "", "b", work), context=ctx, phone_id=ctx.phone_id)
        return card if await self._publish(card) else None

    def _propose_result(self, out: dict[str, Any], lang: str) -> dict[str, Any]:
        if out.get("ok"):
            status = out.get("status")
            if status == "applied":
                return {"state": "applied", "value": out.get("value")}
            if status == "unchanged":
                return {"state": "unchanged", "value": out.get("value")}
            return {"state": "refused", "reason": "failed"}
        code = out.get("error_code")
        reason = {"unknown-setting": "unknown", "invalid-value": "invalid_value",
                  "settings_human_only": "read_only", "no-main-window": "no_window"}.get(code, "failed")
        return {"state": "refused", "reason": reason}

    # -- actions -------------------------------------------------------------

    async def on_action(self, data: dict[str, Any]) -> None:
        phone_id, req_id = str(data.get("phoneId") or ""), data.get("reqId")
        if _bad_req_id(req_id):
            return
        inner = await self._open("settings.action", data)
        if inner is None:
            return
        result = await self._action(data, inner, phone_id, str(req_id))
        await self._answer_sealed("settings.action.result", phone_id, req_id, {k: v for k, v in result.items() if v})

    async def _action(self, data: dict[str, Any], inner: dict[str, Any], phone_id: str,
                      req_id: str) -> dict[str, Any]:
        action_id, row_id, args_json = inner.get("actionId"), inner.get("rowId", ""), inner.get("argsJson", "{}")
        if not all(isinstance(v, str) for v in (action_id, row_id, args_json)):
            return {"state": "refused", "reason": "invalid_value"}
        verdict = mobile_pairing.check_fresh(data.get("sentAt"), f"settings:{phone_id}:{req_id}")
        if verdict:
            log.warning("refusing a phone's action %s: %s", action_id, verdict)
            return {"state": "refused", "reason": verdict}
        action = action_by_id(action_id)
        if action is None:
            return {"state": "refused", "reason": "unknown"}
        try:
            args = json.loads(args_json)
        except ValueError:
            args = None
        if not isinstance(args, dict):
            return {"state": "refused", "reason": "invalid_value"}
        ctx = ActionContext(phone_id=phone_id, lang=self._lang(data), row_id=row_id, args=args, req_id=req_id,
                            device_id=self._device_id())
        if row_id:
            from . import mobile_settings_lists

            rows = await mobile_settings_lists.rows_for_action(action.id, ctx.lang)
            row = next((r for r in rows if r["rowId"] == row_id), None)
            if row is None or action.id not in row.get("actions", []):
                return {"state": "refused", "reason": "stale"}
            ctx.row = row
        if action.tier == "b":
            try:
                card = await self._action_card(action, ctx)
            except ValueError:
                return {"state": "refused", "reason": "invalid_value"}
            except Exception:  # noqa: BLE001 - e.g. the share list could not be read
                log.warning("the card for phone action %s could not be made", action.id, exc_info=True)
                return {"state": "refused", "reason": "failed"}
            if card is None:
                return {"state": "refused", "reason": "failed"}
            return {"state": "needs_confirm", "confirmId": card.confirm_id}
        state, reason, msg = await self._run(action, ctx)
        self.mark_dirty()
        return {"state": state, "reason": reason, "message": msg, **ctx.extra}

    async def _run(self, action: Action, ctx: ActionContext) -> tuple[str, str, str]:
        try:
            return await action.run(ctx)
        except Exception:  # noqa: BLE001
            log.exception("phone action %s failed", action.id)
            return "refused", "failed", ""

    async def _action_card(self, action: Action, ctx: ActionContext) -> Card | None:
        lang = ctx.lang
        title = text(action.confirm or action.label, lang)
        body = str(ctx.row.get("label") or "")
        items: list[dict[str, str]] = []
        if action.card is not None:
            title, body, items = await action.card(ctx)
        elif action.id == "updates.install":
            from .channels import app_update

            state = app_update.current_state() or {}
            body = text("updater.restart-confirm-body", lang, version=state.get("availableVersion", ""))
        body, items = _shown(body), [{**i, "label": _shown(i["label"])} for i in items]
        card = Card(confirm_id=secrets.token_urlsafe(16), title=title, body=body, items=items,
                    expires_at=int((time.time() + ACTION_CARD_TTL_S) * 1000), action=action, context=ctx,
                    phone_id=ctx.phone_id, destructive=action.destructive)
        return card if await self._publish(card) else None

    # -- cards ---------------------------------------------------------------

    async def _publish(self, card: Card) -> bool:
        now_ms = int(time.time() * 1000)
        card.expires_at = min(card.expires_at, now_ms + CARD_TTL_MAX_MS)
        if len(self.cards) >= OPEN_CARDS_MAX:
            card.error = "too_many_cards"
            return False
        if not self._connected():
            card.error = "offline"
            return False
        reply = await self._send_card(card)
        if not reply.get("ok"):
            # NOT_FOUND (that phone is not paired with this computer any more)
            # included: never retried, and never held, so the other phones'
            # cards are left as they are.
            card.error = (_error_code(reply) or "refused").lower()[:32]
            if card.error == "not_found":
                log.info("a phone's own card was not taken: the relay knows no such phone")
            return False
        self.cards[card.confirm_id] = card
        card.timer = asyncio.ensure_future(self._expire_later(card))
        if card.approval_id:
            from . import settings_changes

            # Decided while the card was on its way: cleared at once.
            record = settings_changes.requests.get(card.approval_id)
            if record is None or record.get("status") in _SETTLED:
                await self.clear(card, _outcome(record or {"status": "expired"}, card))
        if card.gate_id:
            from . import change_gate, mobile_gate_cards

            rec = change_gate.requests.get(card.gate_id)
            if rec is None or rec.status != "pending":
                await self.clear(card, mobile_gate_cards.outcome(rec.status if rec else "expired", card.answering))
        return True

    async def _send_card(self, card: Card, still_current: Callable[[], bool] | None = None) -> dict[str, Any]:
        return await self._send_sealed(
            "confirm", {"confirmId": card.confirm_id, "expiresAt": card.expires_at, "phoneId": card.phone_id},
            card.content(), retry=True, still_current=still_current)

    async def _expire_later(self, card: Card) -> None:
        await asyncio.sleep(max(0.0, card.expires_at / 1000 - time.time()))
        if self.cards.get(card.confirm_id) is card:
            if card.approval_id:
                from . import settings_changes

                record = settings_changes.requests.get(card.approval_id)
                if record is not None and record["status"] not in ("pending", "expired"):
                    return  # decided: the announcement clears it
            if card.gate_id:
                from . import change_gate

                rec = change_gate.requests.get(card.gate_id)
                if rec is not None and rec.status not in ("pending", "expired"):
                    return  # decided: the announcement clears it
            await self.clear(card, "expired")

    async def clear(self, card: Card, outcome: str) -> None:
        """Take a card off its phone: how it ended goes sealed, and only then
        that it ended, which the relay reads. The second goes out even when the
        first could not be sealed or sent; the outcome never goes unsealed. It
        goes in the background: what the phone approved does not wait for it."""
        if self.cards.pop(card.confirm_id, None) is None:
            return
        if card.timer is not None and card.timer is not asyncio.current_task():
            card.timer.cancel()
        await self._send_sealed(
            "confirm.answer.result", {"phoneId": card.phone_id, "reqId": card.confirm_id},
            {"confirmId": card.confirm_id, "state": "cleared", "reason": outcome,
             "pad": " " * (OUTCOME_CHARS - len(outcome))}, retry=True)
        self._spawn(self._send_retrying("mobile.confirm.cleared", {"confirmId": card.confirm_id}))

    def drop_phone(self, phone_id: str) -> None:
        """Forget the cards of a removed phone. The relay no longer reaches it,
        but counts its cards among this computer's until they are cleared."""
        for card in [c for c in self.cards.values() if c.phone_id == phone_id]:
            self._spawn(self.clear(card, "expired"))

    async def on_phone_key(self, phone_id: str) -> None:
        """A phone's E2E key came, or changed: its open cards go to it sealed
        with that key, and it gets a card for every request still waiting."""
        while self._carding:  # one on its way may have passed this phone over
            await asyncio.wait(set(self._tasks), return_when=asyncio.FIRST_COMPLETED)
        await self.resend_open(phone_id)

    async def on_settings_event(self, event: str, record: dict[str, Any]) -> None:
        """settings_changes listener: a request filed or settled, a change applied."""
        from . import settings_changes

        if event == settings_changes.CHANGED_EVENT:
            self.mark_dirty()
            return
        # Nothing here waits on the relay: the window's propose / decide is
        # what called us, and the phones' cards go out in the background.
        approval_id = str(record.get("approval_id") or "")
        cards = [c for c in self.cards.values() if c.approval_id == approval_id]
        status = record.get("status")
        requester = record.get("requester") or {}
        if status == "pending":
            # Only what a phone may decide becomes a card: a request for a
            # setting the main window alone decides stays in the window. A
            # phone's own request gets its card on the phone's own path.
            if (approval_id not in self._carding
                    and requester.get("kind") != settings_changes.PHONE_ACTOR
                    and phone_decidable(str(record.get("key") or ""))):
                self._carding.add(approval_id)
                self._spawn(self._request_card(record))
            return
        if status in _SETTLED:
            for card in cards:
                self._spawn(self.clear(card, _outcome(record, card)))

    async def _request_card(self, record: dict[str, Any]) -> "Card | None":
        try:
            return await self._make_request_card(record)
        finally:
            self._carding.discard(str(record.get("approval_id") or ""))

    def _phones_without(self, phones: list[dict[str, Any]], held: set[str]) -> list[str]:
        """The phones a card can be sealed for that do not hold theirs yet."""
        return [p["phoneId"] for p in phones if p["phoneId"] not in held and self._phone_key(p) is not None]

    async def _make_request_card(self, record: dict[str, Any]) -> "Card | None":
        """The phone's own request: its card. Another's: one for each phone."""
        from . import settings_changes, telemetry

        requester = record.get("requester") or {}
        phones = await asyncio.to_thread(mobile_pairing.load_trusted)
        trusted = [p["phoneId"] for p in phones]
        if not trusted:
            return None
        approval_id = str(record.get("approval_id") or "")
        if requester.get("kind") == settings_changes.PHONE_ACTOR:
            phone_id = str(requester.get("phoneId") or "")
            targets = [phone_id]
            lang = str(requester.get("lang") or "") or phone_language(phone_id)
            caller = str(requester.get("name") or "") or text("settings-agent.an-agent", lang)
        else:
            targets = self._phones_without(
                phones, {c.phone_id for c in self.cards.values() if c.approval_id == approval_id})
            lang = prompt_language(trusted, desktop_language())
            caller = str(requester.get("pane") or requester.get("name") or "") or text("settings-agent.an-agent", lang)
        key = str(record.get("key") or "")
        item = item_by_id(key)
        item = item if isinstance(item, Setting) else None
        line = (f"{setting_label(key, lang)}: {_shown(value_words(item, key, record.get('previous'), lang))}"
                f" → {_shown(value_words(item, key, record.get('value'), lang))}")
        body = text("settings-agent.body", lang, caller=_shown(caller))
        if telemetry.turned_on_unsent(key, record.get("value")):
            body += "\n" + text("settings.privacy.not-sent-yet", lang)
        card = None
        for phone_id in targets:
            if requester.get("kind") != settings_changes.PHONE_ACTOR:
                current = settings_changes.requests.get(approval_id)
                if current is None or current.get("status") != "pending":
                    break  # decided while another phone's card was on its way
            card = Card(confirm_id=secrets.token_urlsafe(16), title=text("settings-agent.title", lang),
                        body=body, items=[{"id": key, "label": line}],
                        expires_at=int(float(record.get("expires_at") or time.time()) * 1000),
                        approval_id=approval_id, phone_id=phone_id)
            if not await self._publish(card) and not card.error:
                card.error = "refused"
        return card

    async def on_gate_event(self, request: dict[str, Any]) -> None:
        """change_gate listener: an agent's change request filed or settled.
        Nothing here waits on the relay: the decide that called us does not."""
        from . import mobile_gate_cards

        request_id = str(request.get("request_id") or "")
        cards = [c for c in self.cards.values() if c.gate_id == request_id]
        status = str(request.get("status") or "")
        if status == "pending":
            if (f"gate:{request_id}" not in self._carding
                    and mobile_gate_cards.phone_may_decide(request)):
                self._carding.add(f"gate:{request_id}")
                self._spawn(self._gate_card(request))
            return
        for card in cards:
            self._spawn(self.clear(card, mobile_gate_cards.outcome(status, card.answering)))

    async def _gate_card(self, request: dict[str, Any]) -> "Card | None":
        """A card for every trusted phone that has a key and no card yet, each
        with its own confirmId: worded in the phones' shared language, or, when
        they reported different ones, in that phone's. Each card keeps the
        words it was sent with: answers and resends use them."""
        from . import change_gate, change_gate_text, mobile_gate_cards

        request_id = str(request.get("request_id") or "")
        try:
            phones = await asyncio.to_thread(mobile_pairing.load_trusted)
            trusted = [p["phoneId"] for p in phones]
            reported = {_phone_langs[p] for p in trusted if _phone_langs.get(p)}
            shared = "" if len(reported) > 1 else prompt_language(trusted, desktop_language())
            held = {c.phone_id for c in self.cards.values() if c.gate_id == request_id}
            targets = [(p, shared or phone_language(p)) for p in self._phones_without(phones, held)]
            # Never fewer red buttons than either says: the phone action's mark
            # or the window card's (deletes or cannot be undone).
            destructive = mobile_gate_cards.destructive(request) or change_gate_text.destructive(
                str(request.get("kind") or ""))
            notice_only = mobile_gate_cards.notice_only(request)
            card = None
            for phone_id, lang in targets:
                rec = change_gate.requests.get(request_id)
                if rec is None or rec.status != "pending":
                    break  # decided while another phone's card was on its way
                title, body, items, ids, wording = mobile_gate_cards.card_words(request, lang)
                card = Card(confirm_id=mobile_gate_cards.new_confirm_id(), title=title, body=body, items=items,
                            expires_at=int(float(request.get("expires_at") or time.time()) * 1000),
                            gate_id=request_id, gate_items=ids, phone_id=phone_id,
                            destructive=destructive, notice_only=notice_only, wording=wording)
                await self._publish(card)
            return card
        finally:
            self._carding.discard(f"gate:{request_id}")

    async def _gate_answer(self, card: Card, approve: bool, selected: list[str] | None,
                           phone_id: str) -> tuple[str, str]:
        """A phone's answer to an agent's change request, decided as the
        window's or a chat's press is: the first decision wins."""
        from . import change_gate

        if card.notice_only:
            # Answered on the computer's card alone, as a chat's press is refused.
            return "refused", "read_only"
        chosen = None if selected is None else [card.gate_items[i] for i in selected]
        card.answering.append(approve)
        try:
            out = await change_gate.decide(card.gate_id, approve, chosen, decided_by=f"mobile:{phone_id}")
        finally:
            card.answering.remove(approve)
        if not out.get("ok"):
            if out.get("error_code") in ("apply-failed", "no-apply"):
                return "refused", "failed"
            return "gone", ""
        if out.get("status") == "waiting":
            # Being carried out; settled from there. The phones' cards go now.
            for other in [c for c in self.cards.values() if c.gate_id == card.gate_id and c is not card]:
                self._spawn(self.clear(other, "decided_elsewhere"))
            await self.clear(card, "approved")
            return "approved", ""
        return ("approved", "") if out.get("status") == "completed" else ("rejected", "")

    async def on_confirm_answer(self, data: dict[str, Any]) -> None:
        phone_id, req_id = str(data.get("phoneId") or ""), data.get("reqId")
        if _bad_req_id(req_id):
            return
        inner = await self._open("confirm.answer", data)
        if inner is None:
            return
        confirm_id = inner.get("confirmId")
        if not isinstance(confirm_id, str) or not confirm_id:
            await self._answer_sealed("confirm.answer.result", phone_id, req_id,
                                      {"state": "refused", "reason": "bad_request"})
            return
        card = self.cards.get(confirm_id)
        state, reason = await self._answer(data, inner, phone_id, confirm_id)
        out: dict[str, Any] = {"confirmId": confirm_id, "state": state}
        if reason:
            out["reason"] = reason
        if state == "approved" and card is not None and card.context is not None:
            out.update(card.context.extra)  # e.g. the sealed share link
        await self._answer_sealed("confirm.answer.result", phone_id, req_id, out)

    async def _answer(self, data: dict[str, Any], inner: dict[str, Any], phone_id: str,
                      confirm_id: str) -> tuple[str, str]:
        decision = inner.get("decision")
        if decision not in ("approve", "reject"):
            return "refused", "bad_request"
        selected = inner.get("selected")
        if selected is not None and (
            decision != "approve" or not isinstance(selected, list) or not selected
            or not all(isinstance(i, str) for i in selected) or len(set(selected)) != len(selected)
        ):
            return "refused", "bad_request"
        card = self.cards.get(confirm_id)
        if card is None:
            return "gone", ""
        if card.phone_id != phone_id:
            return "refused", "bad_signature"
        if selected is not None and ("selectable" not in card.content()
                                     or any(i not in card.gate_items for i in selected)):
            return "refused", "bad_request"
        if inner.get("confirmDigest") != card.digest():
            return "refused", "changed"
        verdict = mobile_pairing.check_fresh(data.get("sentAt"), f"confirm:{phone_id}:{confirm_id}")
        if verdict:
            return "refused", verdict
        approve = decision == "approve"
        if card.gate_id:
            return await self._gate_answer(card, approve, selected, phone_id)
        if card.approval_id:
            from . import settings_changes

            record = settings_changes.requests.get(card.approval_id)
            if record is not None and not phone_decidable(str(record.get("key") or "")):
                return "refused", "changed"
            # The outcome comes from the decision that won (the record), never
            # from this answer: a second answer racing it loses as not-pending.
            card.answering.append(approve)
            try:
                out = await settings_changes.decide(card.approval_id, approve,
                                                    decider=settings_changes.DECIDER_PHONE)
            finally:
                card.answering.remove(approve)
            if not out.get("ok"):
                if out.get("error_code") == "main-window-only":
                    return "refused", "changed"
                return "gone", ""
            return ("approved", "") if out.get("status") == "completed" else ("rejected", "")
        await self.clear(card, "approved" if approve else "rejected")
        if approve and card.action is not None and card.context is not None:
            state, _reason, _msg = await self._run(card.action, card.context)
            if state == "refused":
                return "gone", ""
        return ("approved", "") if approve else ("rejected", "")

    # -- pushing changes -----------------------------------------------------

    def mark_dirty(self) -> None:
        self._dirty.set()

    def mark_dirty_threadsafe(self, loop: asyncio.AbstractEventLoop) -> None:
        try:
            loop.call_soon_threadsafe(self._dirty.set)
        except RuntimeError:
            pass  # the loop is closed

    def on_connected(self) -> None:
        """A new connection: phones re-list on reconnect, so the baseline is
        re-read and nothing is pushed for what changed while away. Open cards
        go out again (resend_open)."""
        self._last_values = None
        self.mark_dirty()
        self._spawn(self.resend_open())

    async def resend_open(self, phone_id: str = "") -> None:
        """The relay keeps cards in memory only, and a request filed while the
        link was down has none: every card still open goes out again under its
        own confirmId (the relay and the phone keep one card per id), and every
        pending request gets one for each phone without it. Decided and expired
        ones are left out. With ``phone_id``, only that phone's cards go again."""
        from . import change_gate, settings_changes

        if not self._connected():
            return
        now_ms = int(time.time() * 1000)
        for card in list(self.cards.values()):
            if card.expires_at <= now_ms or (phone_id and card.phone_id != phone_id):
                continue
            if card.gate_id:
                rec = change_gate.requests.get(card.gate_id)
                if rec is None or rec.status != "pending":
                    continue
            if card.approval_id:
                record = settings_changes.requests.get(card.approval_id)
                if record is None or record.get("status") != "pending":
                    continue
            reply = await self._send_card(card, lambda card=card: self.cards.get(card.confirm_id) is card)
            if _error_code(reply) == "NOT_FOUND" and self.cards.get(card.confirm_id) is card:
                # That phone is no longer paired with this computer: its card
                # goes; the other phones' stay.
                log.info("dropping a phone's own card: the relay knows no such phone")
                await self.clear(card, "expired")
        for rec in change_gate.requests.pending():
            if rec.window:
                await self.on_gate_event(rec.public())
        for record in settings_changes.requests.pending():
            await self.on_settings_event(settings_changes.REQUEST_EVENT, record)

    async def push_changes(self) -> None:
        """Send ``mobile.settings.changed`` for every value that differs from
        what was last seen. Values are worded in the desktop's language for
        states; phones re-read with ``get`` when they want their own."""
        if not self._connected() or not await asyncio.to_thread(mobile_pairing.load_trusted):
            return
        lang = prompt_language([p["phoneId"] for p in await asyncio.to_thread(mobile_pairing.load_trusted)],
                               desktop_language())
        current = {e["id"]: e for e in await read_values(lang)}
        previous, self._last_values = self._last_values, current
        if previous is None:
            return
        changed = [e for i, e in current.items() if previous.get(i) != e]
        if not changed:
            return
        # One per phone, sealed for it; long lists are split so each frame stays
        # under the relay's limit. Each frame has a rev of its own: a phone
        # drops one that is not higher than the last it took.
        for chunk in _chunks(changed, CHANGED_BODY_MAX_BYTES):
            self.rev = _next_rev(self.rev)
            await asyncio.to_thread(self._keep_rev_now)
            for phone in await asyncio.to_thread(mobile_pairing.load_trusted):
                if self._phone_key(phone) is not None:
                    await self._send_sealed(
                        "settings.changed", {"phoneId": phone["phoneId"], "deviceId": self._device_id()},
                        {"rev": self.rev, "items": chunk})

    async def run(self) -> None:
        """Push changes until cancelled: on a hint, and every RESCAN_S."""
        while True:
            try:
                await asyncio.wait_for(self._dirty.wait(), RESCAN_S)
            except asyncio.TimeoutError:
                pass
            self._dirty.clear()
            await asyncio.sleep(0.2)  # a burst of writes is one push
            try:
                await self.push_changes()
            except Exception:  # noqa: BLE001 - the next pass tries again
                log.exception("pushing settings changes to phones failed")


# ── the labels file ───────────────────────────────────────────────────────


def _lookup(doc: dict[str, Any], key: str) -> str:
    node: Any = doc
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return ""
        node = node[part]
    return node if isinstance(node, str) else ""


def build_labels(locales_dir: Path = LOCALES_DIR) -> dict[str, dict[str, str]]:
    keys = label_keys()
    out: dict[str, dict[str, str]] = {}
    for lang in prompt_skills.LANGUAGES:
        doc = json.loads((locales_dir / f"{lang}.json").read_text("utf-8"))
        out[lang] = {k: v for k in keys if (v := _lookup(doc, k))}
    return out


def write_labels() -> None:
    LABELS_PATH.write_text(
        json.dumps(build_labels(), ensure_ascii=False, indent=1, sort_keys=True) + "\n", "utf-8"
    )


if __name__ == "__main__":  # uv --project backend run python -m agent_team_backend.mobile_settings
    write_labels()
