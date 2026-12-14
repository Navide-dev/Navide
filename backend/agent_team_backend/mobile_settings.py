"""A paired phone viewing and changing this computer's settings.

apps/mobile/docs/protocol.md, "Settings (v2)". A phone is the user in person
and is decided like the user's own private chat: every write goes through the
settings registry's tiers (settings_changes.propose with a phone actor), a
tier b change is confirmed on a card the phone can answer, and a tier c
setting is read-only. No phone frame reaches a Guard switch, a raw
``ui.settings.set`` or any other handler: the catalog below is the whole of
what a phone can touch.

Every pending tier b settings request, whoever filed it, is also sent to the
paired phones as a card; the first answer (window or phone) wins and the other
side is cleared.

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

from . import mobile_pairing, prompt_skills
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
#: Values are re-read this often even without a change hint, to catch writes
#: that do not pass the settings document (scheduler, quota policy...).
RESCAN_S = 30.0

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
    global _lock_status
    _phone_langs.clear()
    _lock_status = (0.0, {})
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
    return _on_off(doc.get("agentTeam.yolo") is True, lang)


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
    Section("cliAgents", "settings.nav.cliAgents", (
        Group("cli-agents-permissions", "settings.nav.cliAgents", (
            State("agentTeam.yolo", "settings.cliPermission.global-label", _yolo_state),
        )),
    )),
    Section("security", "guard.nav", (
        Group("guard", "guard.nav", (State("guard.enabled", "guard.enabled.title", _guard_state),)),
    )),
    Section("cross-device", "settings.nav.crossDevice", (
        Group("sync", "settings.nav.crossDevice", (
            Action("sync.now", "settings.sync.now", "a", _sync_now),
            State("sync.connection", "settings.nav.crossDevice", _cloud_state),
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


def action_by_id(action_id: str) -> Action | None:
    return next((i for i in _all_items() if isinstance(i, Action) and i.id == action_id), None)


def _item_id(item: Any) -> str:
    return item.key if isinstance(item, Setting) else item.id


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
        "updater.restart-confirm-body", "settings-agent.decide-failed",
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
    keys.extend(spec.label_key for spec in reg.specs() if spec.label_key)
    return list(dict.fromkeys(keys))


def _phone_tier(spec: reg.Spec) -> str:
    return "c" if spec.key in PHONE_READ_ONLY else spec.tier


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
    if isinstance(item, Action):
        out: dict[str, Any] = {"id": item.id, "label": text(item.label, lang), "type": "action", "value": None,
                               "writable": True, "tier": item.tier, "actionId": item.id}
        if item.confirm:
            out["confirmText"] = text(item.confirm, lang)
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
    #: An action card's work, run on approval.
    action: Action | None = None
    context: ActionContext | None = None
    #: The phone it went to alone, or "" for every phone.
    phone_id: str = ""
    #: Set once a phone decided it: the outcome the other phones are told.
    outcome: str = ""
    #: Why the relay did not take it, when it did not.
    error: str = ""
    timer: asyncio.Task | None = field(default=None, repr=False)

    def digest(self) -> str:
        return mobile_pairing.confirm_digest(self.title, self.body, self.items, self.expires_at)

    def payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {"confirmId": self.confirm_id, "title": self.title, "body": self.body,
                               "items": self.items, "expiresAt": self.expires_at}
        if self.phone_id:
            out["phoneId"] = self.phone_id
        return out


# ── the per-link service ──────────────────────────────────────────────────

Carry = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


def _bad_req_id(value: Any) -> bool:
    return not isinstance(value, str) or not 1 <= len(value) <= REQ_ID_MAX


class MobileSettings:
    """What one navide-server link does for phones' settings frames."""

    def __init__(self, carry: Carry, device_id: Callable[[], str],
                 connected: Callable[[], bool] = lambda: True) -> None:
        self._carry = carry
        self._device_id = device_id
        self._connected = connected
        self.rev = int(time.time() * 1000)
        self.cards: dict[str, Card] = {}
        self._last_values: dict[str, dict[str, Any]] | None = None
        # approval id -> why the relay refused the card of a phone's own request.
        self._card_failures: dict[str, str] = {}
        self._dirty = asyncio.Event()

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

    def _lang(self, data: dict[str, Any]) -> str:
        phone_id = str(data.get("phoneId") or "")
        if "locale" in data:
            set_phone_locale(phone_id, data.get("locale"))
        return phone_language(phone_id)

    async def on_list(self, data: dict[str, Any]) -> None:
        phone_id, req_id = str(data.get("phoneId") or ""), data.get("reqId")
        if _bad_req_id(req_id) or not await self._trusted(phone_id):
            return
        lang = self._lang(data)
        sections = await build_catalog(lang)
        await self._send("mobile.settings.catalog", {"phoneId": phone_id, "reqId": req_id,
                                                     "deviceId": self._device_id(), "rev": self.rev,
                                                     "sections": sections})

    async def on_get(self, data: dict[str, Any]) -> None:
        phone_id, req_id = str(data.get("phoneId") or ""), data.get("reqId")
        ids = data.get("ids")
        if _bad_req_id(req_id) or not await self._trusted(phone_id):
            return
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            ids = []
        # Unknown ids are left out; the relay holds a phone to GET_IDS_MAX.
        items = await read_values(self._lang(data), ids[:GET_IDS_MAX])
        await self._send("mobile.settings.values", {"phoneId": phone_id, "reqId": req_id,
                                                    "deviceId": self._device_id(), "rev": self.rev,
                                                    "items": items})

    async def _trusted(self, phone_id: str) -> bool:
        return bool(phone_id) and await asyncio.to_thread(mobile_pairing.trusted_phone, phone_id) is not None

    async def _check(self, data: dict[str, Any], message: bytes, replay_key: str) -> str:
        return await asyncio.to_thread(
            mobile_pairing.check_signed, str(data.get("phoneId") or ""), str(data.get("deviceId") or ""),
            self._device_id(), data.get("sentAt"), data.get("sig"), message, replay_key,
        )

    # -- set -----------------------------------------------------------------

    async def on_set(self, data: dict[str, Any]) -> None:
        phone_id, req_id = str(data.get("phoneId") or ""), data.get("reqId")
        if _bad_req_id(req_id):
            return
        result = await self._set(data, phone_id, str(req_id))
        await self._send("mobile.settings.set.result", {"phoneId": phone_id, "reqId": req_id, **result})

    async def _set(self, data: dict[str, Any], phone_id: str, req_id: str) -> dict[str, Any]:
        item_id, row_id, value_json = data.get("id"), data.get("rowId", ""), data.get("valueJson")
        if not all(isinstance(v, str) for v in (item_id, row_id, value_json)):
            return {"state": "refused", "reason": "invalid_value"}
        message = mobile_pairing.settings_set_message(
            req_id, phone_id, str(data.get("deviceId") or ""), item_id, row_id, data.get("sentAt"), value_json
        )
        verdict = await self._check(data, message, f"settings:{phone_id}:{req_id}")
        if verdict:
            log.warning("refusing a phone's settings change %s: %s", item_id, verdict)
            return {"state": "refused", "reason": verdict}
        lang = self._lang(data)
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
        result = self._propose_result(out, lang)
        withdrawn = result.pop("withdraw", "")
        if withdrawn:
            await settings_changes.withdraw(withdrawn, "the confirmation card could not reach the phone")
        return result

    def _propose_result(self, out: dict[str, Any], lang: str) -> dict[str, Any]:
        if out.get("ok"):
            status = out.get("status")
            if status == "applied":
                return {"state": "applied", "value": out.get("value")}
            if status == "unchanged":
                return {"state": "unchanged", "value": out.get("value")}
            approval_id = str(out.get("approval_id") or "")
            card = next((c for c in self.cards.values() if c.approval_id == approval_id), None)
            if card is not None:
                return {"state": "needs_confirm", "confirmId": card.confirm_id}
            # The phone's own request without its card: withdrawn, not left
            # waiting in the window for an answer the phone can never give.
            why = self._card_failures.pop(approval_id, "refused")
            return {"state": "refused", "reason": "failed", "withdraw": approval_id,
                    "message": text("settings-agent.decide-failed", lang, error=why)}
        code = out.get("error_code")
        reason = {"unknown-setting": "unknown", "invalid-value": "invalid_value",
                  "settings_human_only": "read_only", "no-main-window": "no_window"}.get(code, "failed")
        return {"state": "refused", "reason": reason}

    # -- actions -------------------------------------------------------------

    async def on_action(self, data: dict[str, Any]) -> None:
        phone_id, req_id = str(data.get("phoneId") or ""), data.get("reqId")
        if _bad_req_id(req_id):
            return
        result = await self._action(data, phone_id, str(req_id))
        await self._send("mobile.settings.action.result",
                         {"phoneId": phone_id, "reqId": req_id, **{k: v for k, v in result.items() if v}})

    async def _action(self, data: dict[str, Any], phone_id: str, req_id: str) -> dict[str, Any]:
        action_id, row_id, args_json = data.get("actionId"), data.get("rowId", ""), data.get("argsJson", "{}")
        if not all(isinstance(v, str) for v in (action_id, row_id, args_json)):
            return {"state": "refused", "reason": "invalid_value"}
        message = mobile_pairing.settings_action_message(
            req_id, phone_id, str(data.get("deviceId") or ""), action_id, row_id, data.get("sentAt"), args_json
        )
        verdict = await self._check(data, message, f"settings:{phone_id}:{req_id}")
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
        ctx = ActionContext(phone_id=phone_id, lang=self._lang(data), row_id=row_id, args=args)
        if action.tier == "b":
            card = await self._action_card(action, ctx)
            if card is None:
                return {"state": "refused", "reason": "failed"}
            return {"state": "needs_confirm", "confirmId": card.confirm_id}
        state, reason, msg = await self._run(action, ctx)
        return {"state": state, "reason": reason, "message": msg}

    async def _run(self, action: Action, ctx: ActionContext) -> tuple[str, str, str]:
        try:
            return await action.run(ctx)
        except Exception:  # noqa: BLE001
            log.exception("phone action %s failed", action.id)
            return "refused", "failed", ""

    async def _action_card(self, action: Action, ctx: ActionContext) -> Card | None:
        lang = ctx.lang
        title = text(action.confirm or action.label, lang)
        body = ""
        if action.id == "updates.install":
            from .channels import app_update

            state = app_update.current_state() or {}
            body = text("updater.restart-confirm-body", lang, version=state.get("availableVersion", ""))
        card = Card(confirm_id=secrets.token_urlsafe(16), title=title, body=body, items=[],
                    expires_at=int((time.time() + ACTION_CARD_TTL_S) * 1000), action=action, context=ctx,
                    phone_id=ctx.phone_id)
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
        reply = await self._send("mobile.confirm", card.payload())
        if not reply.get("ok"):
            # NOT_FOUND (no phone) included: never retried.
            error = reply.get("error") if isinstance(reply.get("error"), dict) else {}
            card.error = str(error.get("code") or "refused").lower()[:32]
            return False
        self.cards[card.confirm_id] = card
        card.timer = asyncio.ensure_future(self._expire_later(card))
        return True

    async def _expire_later(self, card: Card) -> None:
        await asyncio.sleep(max(0.0, card.expires_at / 1000 - time.time()))
        if self.cards.get(card.confirm_id) is card:
            if card.approval_id:
                from . import settings_changes

                record = settings_changes.requests.get(card.approval_id)
                if record is not None and record["status"] not in ("pending", "expired"):
                    return  # decided: the announcement clears it
            await self.clear(card, "expired")

    async def clear(self, card: Card, outcome: str) -> None:
        if self.cards.pop(card.confirm_id, None) is None:
            return
        if card.timer is not None and card.timer is not asyncio.current_task():
            card.timer.cancel()
        await self._send("mobile.confirm.cleared", {"confirmId": card.confirm_id, "outcome": outcome})

    async def on_settings_event(self, event: str, record: dict[str, Any]) -> None:
        """settings_changes listener: a request filed or settled, a change applied."""
        from . import settings_changes

        if event == settings_changes.CHANGED_EVENT:
            self.mark_dirty()
            return
        approval_id = record.get("approval_id")
        card = next((c for c in self.cards.values() if c.approval_id == approval_id), None)
        if record.get("status") == "pending":
            # Only what a phone may decide becomes a card: a request for a
            # setting the main window alone decides stays in the window.
            if card is None and phone_decidable(str(record.get("key") or "")):
                await self._request_card(record)
            return
        if card is not None:
            outcome = card.outcome or ("expired" if record.get("status") == "expired" else "decided_elsewhere")
            await self.clear(card, outcome)

    async def _request_card(self, record: dict[str, Any]) -> None:
        from . import settings_changes

        requester = record.get("requester") or {}
        trusted = [p["phoneId"] for p in await asyncio.to_thread(mobile_pairing.load_trusted)]
        if not trusted:
            return
        if requester.get("kind") == settings_changes.PHONE_ACTOR:
            phone_id = str(requester.get("phoneId") or "")
            lang = str(requester.get("lang") or "") or phone_language(phone_id)
            caller = str(requester.get("name") or "") or text("settings-agent.an-agent", lang)
        else:
            phone_id = ""
            lang = prompt_language(trusted, desktop_language())
            caller = str(requester.get("pane") or requester.get("name") or "") or text("settings-agent.an-agent", lang)
        key = str(record.get("key") or "")
        item = item_by_id(key)
        item = item if isinstance(item, Setting) else None
        line = (f"{setting_label(key, lang)}: {value_words(item, key, record.get('previous'), lang)}"
                f" → {value_words(item, key, record.get('value'), lang)}")
        card = Card(confirm_id=secrets.token_urlsafe(16), title=text("settings-agent.title", lang),
                    body=text("settings-agent.body", lang, caller=caller), items=[{"id": key, "label": line}],
                    expires_at=int(float(record.get("expires_at") or time.time()) * 1000),
                    approval_id=str(record.get("approval_id") or ""), phone_id=phone_id)
        if not await self._publish(card) and phone_id:
            self._card_failures[card.approval_id] = card.error or "refused"

    async def on_confirm_answer(self, data: dict[str, Any]) -> None:
        phone_id, req_id = str(data.get("phoneId") or ""), data.get("reqId")
        confirm_id = data.get("confirmId")
        if _bad_req_id(req_id) or not isinstance(confirm_id, str) or not confirm_id:
            return
        state, reason = await self._answer(data, phone_id, confirm_id)
        out: dict[str, Any] = {"phoneId": phone_id, "reqId": req_id, "confirmId": confirm_id, "state": state}
        if reason:
            out["reason"] = reason
        await self._send("mobile.confirm.answer.result", out)

    async def _answer(self, data: dict[str, Any], phone_id: str, confirm_id: str) -> tuple[str, str]:
        decision = data.get("decision")
        if decision not in ("approve", "reject"):
            return "refused", "bad_request"
        card = self.cards.get(confirm_id)
        if card is None:
            # Still checked, so a forged answer to a card that is gone tells nothing.
            return "gone", ""
        if card.phone_id and card.phone_id != phone_id:
            return "refused", "bad_signature"
        message = mobile_pairing.confirm_message(
            confirm_id, phone_id, str(data.get("deviceId") or ""), decision, data.get("sentAt"), card.digest()
        )
        verdict = await self._check(data, message, f"confirm:{phone_id}:{confirm_id}")
        if verdict:
            return "refused", verdict
        approve = decision == "approve"
        if card.approval_id:
            from . import settings_changes

            record = settings_changes.requests.get(card.approval_id)
            if record is not None and not phone_decidable(str(record.get("key") or "")):
                return "refused", "changed"
            card.outcome = "approved" if approve else "rejected"
            out = await settings_changes.decide(card.approval_id, approve, decider=settings_changes.DECIDER_PHONE)
            if not out.get("ok"):
                card.outcome = ""
                if out.get("error_code") in ("unknown-request", "not-pending"):
                    await self.clear(card, "decided_elsewhere")
                    return "gone", ""
                await self.clear(card, "rejected")
                return "gone", ""
            await self.clear(card, card.outcome)  # no-op when the announcement already did
            return ("approved", "") if approve else ("rejected", "")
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
        re-read and nothing is pushed for what changed while away."""
        self._last_values = None
        self.mark_dirty()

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
        self.rev += 1
        await self._send("mobile.settings.changed", {"deviceId": self._device_id(), "rev": self.rev,
                                                     "items": changed})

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
