"""The list rows a paired phone sees and changes (mobile_settings, protocol.md
"What the phone can change"): CLI accounts, the CLI menu, agents, task
routing, webhooks, chat bots and bindings, status badges and share links.

Each list reads and writes through the same functions the window's own
handlers call, so a change from the phone is the change the window would have
made, announced to every open window the same way. Nothing here reaches a
trust, key or Guard setting.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

log = logging.getLogger(__name__)

#: Words the window has no key for, in the desktop's languages.
_TEXT: dict[str, dict[str, str]] = {
    "projects-own-cli-menu": {
        "zh-TW": "{count} 個專案有自己的設定", "zh-CN": "{count} 个项目有自己的设置",
        "en-US": "{count} project has its own setting | {count} projects have their own setting",
        "ja-JP": "{count} 件のプロジェクトに独自の設定があります", "ko-KR": "{count}개 프로젝트에 자체 설정이 있음",
        "es-ES": "{count} proyecto tiene su propio ajuste | {count} proyectos tienen su propio ajuste",
        "fr-FR": "{count} projet a son propre réglage | {count} projets ont leur propre réglage",
        "de-DE": "{count} Projekt hat eine eigene Einstellung | {count} Projekte haben eine eigene Einstellung",
        "pt-BR": "{count} projeto tem configuração própria | {count} projetos têm configuração própria",
        "ru-RU": "Собственная настройка у проектов: {count}", "vi-VN": "{count} dự án có thiết lập riêng",
    },
    "projects-own-cli-menu-label": {
        "zh-TW": "專案自己的 CLI 選單", "zh-CN": "项目自己的 CLI 菜单", "en-US": "Projects' own CLI menu",
        "ja-JP": "プロジェクト独自の CLI メニュー", "ko-KR": "프로젝트별 CLI 메뉴", "es-ES": "Menú de CLI propio de proyectos",
        "fr-FR": "Menu CLI propre aux projets", "de-DE": "Eigenes CLI-Menü von Projekten",
        "pt-BR": "Menu de CLI próprio dos projetos", "ru-RU": "Собственное меню CLI проектов",
        "vi-VN": "Menu CLI riêng của dự án",
    },
    "share-can": {
        "zh-TW": "對方只能檢視，不能修改；到期時間：{expires}", "zh-CN": "对方只能查看，不能修改；到期时间：{expires}",
        "en-US": "They can view it, not change it. Expires {expires}.",
        "ja-JP": "相手は閲覧のみで変更できません。期限：{expires}", "ko-KR": "상대는 보기만 할 수 있고 바꿀 수 없습니다. 만료: {expires}",
        "es-ES": "Solo podrá verlo, no cambiarlo. Caduca el {expires}.",
        "fr-FR": "La personne pourra le consulter, pas le modifier. Expire le {expires}.",
        "de-DE": "Nur ansehen, nicht ändern. Läuft ab am {expires}.",
        "pt-BR": "A pessoa só pode ver, não alterar. Expira em {expires}.",
        "ru-RU": "Только просмотр, без изменений. Истекает {expires}.",
        "vi-VN": "Người nhận chỉ xem được, không sửa được. Hết hạn {expires}.",
    },
    "share-create": {
        "zh-TW": "建立分享連結", "zh-CN": "创建分享链接", "en-US": "Create share link", "ja-JP": "共有リンクを作成",
        "ko-KR": "공유 링크 만들기", "es-ES": "Crear enlace para compartir", "fr-FR": "Créer un lien de partage",
        "de-DE": "Freigabelink erstellen", "pt-BR": "Criar link de compartilhamento",
        "ru-RU": "Создать ссылку для доступа", "vi-VN": "Tạo liên kết chia sẻ",
    },
    "bot-remove-ask": {
        "zh-TW": "要移除這個機器人嗎？透過它連線的分格會中斷連線。", "zh-CN": "要移除这个机器人吗？通过它连接的窗格会断开连接。",
        "en-US": "Remove this bot? Panes connected through it will be disconnected.",
        "ja-JP": "このボットを削除しますか？このボット経由で接続中のペインは切断されます。",
        "ko-KR": "이 봇을 제거할까요? 이 봇으로 연결된 창은 연결이 끊깁니다.",
        "es-ES": "¿Quitar este bot? Los paneles conectados a través de él se desconectarán.",
        "fr-FR": "Supprimer ce bot ? Les volets connectés par son intermédiaire seront déconnectés.",
        "de-DE": "Diesen Bot entfernen? Darüber verbundene Bereiche werden getrennt.",
        "pt-BR": "Remover este bot? Os painéis conectados por ele serão desconectados.",
        "ru-RU": "Удалить этого бота? Панели, подключённые через него, будут отключены.",
        "vi-VN": "Gỡ bot này? Các ô kết nối qua bot sẽ bị ngắt kết nối.",
    },
    "reclaimed": {
        "zh-TW": "已回收 {count} 個分格", "zh-CN": "已回收 {count} 个窗格",
        "en-US": "Reclaimed {count} pane | Reclaimed {count} panes",
        "ja-JP": "{count} 個のペインを回収しました", "ko-KR": "창 {count}개를 회수했습니다",
        "es-ES": "{count} panel recuperado | {count} paneles recuperados",
        "fr-FR": "{count} volet récupéré | {count} volets récupérés",
        "de-DE": "{count} Bereich freigegeben | {count} Bereiche freigegeben",
        "pt-BR": "{count} painel recuperado | {count} painéis recuperados",
        "ru-RU": "Освобождено панелей: {count}", "vi-VN": "Đã thu hồi {count} ô",
    },
    "share-from": {
        "zh-TW": "{file}（工作區 {workspace}）", "zh-CN": "{file}（工作区 {workspace}）", "en-US": "{file} (workspace {workspace})",
        "ja-JP": "{file}（ワークスペース {workspace}）", "ko-KR": "{file} (작업 공간 {workspace})",
        "es-ES": "{file} (espacio {workspace})", "fr-FR": "{file} (espace {workspace})", "de-DE": "{file} (Arbeitsbereich {workspace})",
        "pt-BR": "{file} (espaço {workspace})", "ru-RU": "{file} (рабочая область {workspace})", "vi-VN": "{file} (không gian {workspace})",
    },
}

#: Window keys the rows word themselves (added to the labels file).
LABEL_KEYS = [
    "settings.accounts.cli.is-default", "paneStatus.starting", "paneStatus.running", "paneStatus.idle",
    "paneStatus.awaiting", "paneStatus.stopped", "paneStatus.exited", "paneStatus.error", "paneStatus.waiting",
    "paneStatus.disconnected", "settings.cloud.share.title", "taskRouting.rank",
    "commander.create.account-default", "spawn.model.effort-default",
    *(f"statusBadges.color.{key}" for key in ("green", "yellow", "orange", "red", "blue", "purple", "pink", "cyan",
                                              "gray", "ink")),
    *(f"channels.pane.verbosity-{v}" for v in ("replies", "minimal", "standard", "full")),
]


def has_own_text(key: str) -> bool:
    return key in _TEXT


def always(_row: dict[str, Any], _value: Any) -> bool:
    return True


def turning_on(_row: dict[str, Any], value: Any) -> bool:
    """Turning something on is asked on a card; turning it off is not."""
    return value is True


def own_text(key: str, lang: str, **params: Any) -> str:
    from .mobile_settings import FALLBACK_LANGUAGE, _plural, desktop_language

    table = _TEXT[key]
    found = table.get(lang) or table.get(desktop_language()) or table[FALLBACK_LANGUAGE]
    found = _plural(found, params.get("count"))
    for name, value in params.items():
        found = found.replace("{" + name + "}", str(value))
    return found


# ── settings document helpers ─────────────────────────────────────────────


async def _ui() -> dict[str, Any]:
    from . import app
    from .db_executor import run_in_db_thread

    return await run_in_db_thread(app.ui_settings_store.get)


async def _ui_put(updates: dict[str, Any]) -> dict[str, Any]:
    """Write keys of the settings document the way ui.settings.set does, so
    every open window repaints."""
    from . import app
    from .db_executor import run_in_db_thread
    from .ipc import make_event

    delta = await run_in_db_thread(app.ui_settings_store.set, updates)
    if delta:
        await app.broadcast(make_event("ui.settings_changed", {"settings": delta}))
    return delta


def _json_list(raw: Any) -> list[str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    return [x for x in raw if isinstance(x, str)] if isinstance(raw, list) else []


def _vendor_label(key: str) -> str:
    from .cli_vendors import registry

    spec = registry.vendor(key)
    return spec.label if spec else key


# ── accounts ──────────────────────────────────────────────────────────────


def _account_rows_sync() -> list[dict[str, Any]]:
    from . import app
    from .profiles_store import DEFAULT_SLOT_ID

    doc = app.cli_profiles_store.list()
    profiles = [p for p in doc.get("profiles") or [] if isinstance(p, dict)]
    by_agent: dict[str, list[str]] = {}
    names: dict[tuple[str, str], str] = {}
    for p in profiles:
        agent = str(p.get("agentKey") or "")
        by_agent.setdefault(agent, []).append(str(p["id"]))
        names[(agent, str(p["id"]))] = str(p.get("name") or p.get("email") or "")
    rows = []
    for agent, ids in by_agent.items():
        slots = [DEFAULT_SLOT_ID, *ids]
        order = [s for s in (doc.get("slotOrder") or {}).get(agent, []) if s in slots]
        slots = order + [s for s in slots if s not in order]
        active = (doc.get("defaults") or {}).get(agent) or DEFAULT_SLOT_ID
        for slot in slots:
            name = (doc.get("defaultNames") or {}).get(agent, "") if slot == DEFAULT_SLOT_ID else names[(agent, slot)]
            actions = ["cli_profiles.refreshQuota"]
            if slot != active:
                actions.insert(0, "cli_profiles.switch")
            if slot != DEFAULT_SLOT_ID:
                actions.append("cli_profiles.delete")
            rows.append({"rowId": f"{agent}/{slot}", "label": name or _vendor_label(agent),
                         "detail": _vendor_label(agent), "values": {"label": name}, "actions": actions,
                         "_agent": agent, "_slot": slot, "_active": slot == active})
    return rows


async def account_rows(lang: str) -> list[dict[str, Any]]:
    from .mobile_settings import text

    rows = await asyncio.to_thread(_account_rows_sync)
    for row in rows:
        if row["_active"]:
            row["detail"] = f"{row['detail']} · {text('settings.accounts.cli.is-default', lang)}"
    return rows


async def _profiles_changed(reason: str) -> None:
    from . import ws_handlers

    await ws_handlers._broadcast_profiles_changed(reason)  # noqa: SLF001 - the window's own announcement


async def rename_account(ctx: Any, value: Any) -> str:
    from . import app
    from .profiles_store import DEFAULT_SLOT_ID

    agent, slot = ctx.row["_agent"], ctx.row["_slot"]
    try:
        if slot == DEFAULT_SLOT_ID:
            await asyncio.to_thread(app.cli_profiles_store.set_default_name, agent, value)
        else:
            await asyncio.to_thread(app.cli_profiles_store.rename, slot, value)
    except (KeyError, ValueError):
        return "invalid_value"
    await _profiles_changed("rename")
    return ""


async def reorder_accounts(ctx: Any, row_ids: list[str]) -> str:
    from . import app

    per_agent: dict[str, list[str]] = {}
    for row_id in row_ids:
        agent, _, slot = row_id.partition("/")
        per_agent.setdefault(agent, []).append(slot)
    for agent, slots in per_agent.items():
        await asyncio.to_thread(app.cli_profiles_store.set_slot_order, agent, slots)
    await _profiles_changed("reorder")
    return ""


async def _switch_account(ctx: Any) -> tuple[str, str, str]:
    from . import channels
    from .mcp_server import server as mcp

    phone = await _phone_name(ctx.phone_id)
    # The switch runs in a window, as the user's own click does: open one first.
    if not await channels.open_window(""):
        return "refused", "no_window", ""
    out = await mcp.request_account_switch(ctx.row["_agent"], ctx.row["_slot"], source="phone", who=phone)
    status = str(out.get("status") or "")
    if status.startswith("switched"):
        return "done", "", ""
    if status == "queued":
        return "started", "", ""
    if status in ("needs-window", "no-window"):
        return "refused", "no_window", ""
    return "refused", "failed", ""


async def _refresh_quota(ctx: Any) -> tuple[str, str, str]:
    from . import usage_service

    usage_service.service.request_refresh(provider=ctx.row["_agent"], slot_id=ctx.row["_slot"])
    return "started", "", ""


async def _delete_account(ctx: Any) -> tuple[str, str, str]:
    from . import ws_handlers

    try:
        await ws_handlers.delete_cli_profile(ctx.row["_slot"], ctx.row["_agent"])
    except ws_handlers.ProfileDeleteRefused:
        return "refused", "blocked", ""
    return "done", "", ""


async def _phone_name(phone_id: str) -> str:
    from . import mobile_pairing

    phone = await asyncio.to_thread(mobile_pairing.trusted_phone, phone_id) or {}
    return f"mobile:{phone.get('deviceName') or phone_id}"


# ── CLI menu (all-projects defaults) ──────────────────────────────────────

_ORDER_KEY = "agentTeam.cliAgents.order"
_DISABLED_KEY = "agentTeam.cliAgents.disabled"
_MODEL_KEY = "agentTeam.cliModel."


async def cli_rows(lang: str) -> list[dict[str, Any]]:
    from . import push_delivery
    from .cli_vendors import registry

    doc = await _ui()
    keys = list(registry.VENDORS)
    order = [k for k in _json_list(doc.get(_ORDER_KEY)) if k in keys]
    keys = order + [k for k in keys if k not in order]
    disabled = set(_json_list(doc.get(_DISABLED_KEY)))
    push_off = set(_json_list(doc.get(push_delivery.DISABLED_SETTING_KEY)))
    rows = []
    for key in keys:
        model = doc.get(_MODEL_KEY + key) if isinstance(doc.get(_MODEL_KEY + key), dict) else {}
        rows.append({"rowId": key, "label": _vendor_label(key), "values": {
            "shown": key not in disabled, "model": str(model.get("model") or ""),
            "effort": str(model.get("effort") or ""), "push": key not in push_off,
        }, "actions": []})
    return rows


async def set_shown(ctx: Any, value: Any) -> str:
    disabled = [k for k in _json_list((await _ui()).get(_DISABLED_KEY)) if k != ctx.row_id]
    if not value:
        disabled.append(ctx.row_id)
    await _ui_put({_DISABLED_KEY: json.dumps(disabled)})
    return ""


def set_model_part(part: str) -> Any:
    async def write(ctx: Any, value: Any) -> str:
        current = (await _ui()).get(_MODEL_KEY + ctx.row_id)
        doc = dict(current) if isinstance(current, dict) else {}
        doc[part] = value
        doc = {k: v for k, v in doc.items() if v}
        await _ui_put({_MODEL_KEY + ctx.row_id: doc or None})
        return ""

    return write


async def set_push(ctx: Any, value: Any) -> str:
    from . import app, push_delivery, ws_handlers
    from .ipc import make_event

    claude_was_off = "claude" in push_delivery.disabled_agents()
    off = [k for k in _json_list((await _ui()).get(push_delivery.DISABLED_SETTING_KEY)) if k != ctx.row_id]
    if not value:
        off.append(ctx.row_id)
    await _ui_put({push_delivery.DISABLED_SETTING_KEY: off})
    # As ui.settings.set does for this key.
    for pane_id, kind, ready in push_delivery.apply_switches():
        await app.broadcast(make_event("agent_msg.push_state", {"pane_id": pane_id, "kind": kind, "ready": ready}))
    if ("claude" in push_delivery.disabled_agents()) != claude_was_off:
        await ws_handlers._reinstall_claude_hooks()  # noqa: SLF001
    return ""


async def reorder_clis(ctx: Any, row_ids: list[str]) -> str:
    await _ui_put({_ORDER_KEY: json.dumps(row_ids)})
    return ""


def _projects_with_own_menu() -> int:
    from . import app

    count = 0
    for entry in app.recent_workspaces_store.list():
        path = entry.get("path")
        if not entry.get("exists") or not isinstance(path, str):
            continue
        try:
            project = app.project_store.peek(path)
        except Exception:  # noqa: BLE001 - an unreadable project is not counted
            continue
        if project is not None and (project.cli_agent_order is not None or project.cli_agent_disabled is not None):
            count += 1
    return count


async def projects_own_state(lang: str) -> str | None:
    count = await asyncio.to_thread(_projects_with_own_menu)
    return own_text("projects-own-cli-menu", lang, count=count) if count else None


# ── agents ────────────────────────────────────────────────────────────────

_IDENTITIES = "agent-team:agent-identities"
AGENT_COLORS = (("violet", "#7650dc"), ("teal", "#0b8a9c"), ("blue", "#3a66d6"), ("orange", "#c45a1c"),
                ("green", "#2f8a43"), ("pink", "#b8367d"))


async def agent_rows(lang: str) -> list[dict[str, Any]]:
    raw = (await _ui()).get(_IDENTITIES)
    rows = []
    for entry in raw if isinstance(raw, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            color = entry.get("color") if entry.get("color") in dict(AGENT_COLORS) else "violet"
            rows.append({"rowId": entry["id"], "label": str(entry.get("name") or ""),
                         "detail": _vendor_label(str(entry.get("agentKey") or "")),
                         "values": {"name": str(entry.get("name") or ""), "color": color}, "actions": []})
    return rows


async def agent_colors(lang: str) -> list[dict[str, Any]]:
    return [{"value": key, "label": key, "hex": hex_} for key, hex_ in AGENT_COLORS]


def set_identity(part: str) -> Any:
    async def write(ctx: Any, value: Any) -> str:
        if part == "name" and not value:
            return "invalid_value"
        raw = (await _ui()).get(_IDENTITIES)
        entries = [dict(e) for e in raw] if isinstance(raw, list) else []
        for entry in entries:
            if entry.get("id") == ctx.row_id:
                entry[part] = value
        await _ui_put({_IDENTITIES: entries})
        return ""

    return write


# ── task routing (all-projects layer) ─────────────────────────────────────

#: A pick's model, effort and account, as long as the table takes them.
PICK_FIELD_MAX = 200
#: Account words that mean the CLI's live account (shown as the default, "").
_LIVE_ACCOUNT = ("active", "inherit")


def _pick_row_id(ci: int, pi: int) -> str:
    return f"{ci}:{pi}"


async def routing_rows(lang: str) -> list[dict[str, Any]]:
    """One row per pick of every category, in table order: "<category> ·
    Choice n", the category's description under its first pick."""
    from . import cli_routing
    from .mobile_settings import text

    table = await asyncio.to_thread(cli_routing.read_global)
    rows = []
    for ci, category in enumerate(table["categories"]):
        name, picks = category["name"], category["picks"]
        for pi, pick in enumerate(picks):
            account = pick.get("account", "")
            actions = []
            if len(picks) < cli_routing.MAX_PICKS:
                actions.append("taskRouting.addPick")
            if len(picks) > 1:
                actions.append("taskRouting.removePick")
            row = {"rowId": _pick_row_id(ci, pi), "label": f"{name} · {text('taskRouting.rank', lang, rank=pi + 1)}",
                   "values": {"cli": pick["cli"], "account": "" if account in _LIVE_ACCOUNT else account,
                              "model": pick.get("model", ""), "effort": pick.get("effort", "")},
                   "actions": actions, "_ci": ci, "_pi": pi, "_name": name, "_cli": pick["cli"]}
            if pi == 0 and category["hint"]:
                row["detail"] = category["hint"]
            rows.append(row)
    return rows


def _cli_label(key: str) -> str:
    """"Claude Code (Anthropic)" -> "Claude Code", as the window's table shows it."""
    label = _vendor_label(key)
    return label[:label.rindex(" (")] if label.endswith(")") and " (" in label else label


async def routing_clis(lang: str) -> list[dict[str, Any]]:
    from .cli_vendors import registry

    return [{"value": k, "label": _cli_label(k)} for k in registry.VENDORS]


def _routing_profiles() -> list[dict[str, Any]]:
    from . import app

    doc = app.cli_profiles_store.list()
    return [p for p in doc.get("profiles") or [] if isinstance(p, dict) and isinstance(p.get("id"), str)]


async def routing_accounts(lang: str) -> list[dict[str, Any]]:
    """The CLI's default account, then every account by name and CLI; a row
    takes only its own CLI's (``routing_fits``)."""
    from .mobile_settings import text

    profiles = await asyncio.to_thread(_routing_profiles)
    return [{"value": "", "label": text("commander.create.account-default", lang)},
            *({"value": p["id"], "label": f"{p.get('name') or p['id']} · {_cli_label(str(p.get('agentKey') or ''))}"}
              for p in profiles)]


async def routing_efforts(lang: str) -> list[dict[str, Any]]:
    """The vendor default, then every effort any CLI knows, once each."""
    from .cli_vendors import registry
    from .mobile_settings import text

    efforts = dict.fromkeys(e for v in registry.VENDORS.values() if v.supports_effort for e in v.known_efforts)
    return [{"value": "", "label": text("spawn.model.effort-default", lang)},
            *({"value": e, "label": e} for e in efforts)]


def _fits(part: str, cli: str, value: Any) -> bool:
    """Whether ``value`` is a ``part`` the pick's CLI takes ("" always is)."""
    from .cli_vendors import registry

    if value == "":
        return True
    spec = registry.vendor(cli)
    if spec is None:
        return False
    if part == "model":
        return spec.supports_model
    if part == "effort":
        return spec.supports_effort and value in spec.known_efforts
    if part == "account":
        return any(p["id"] == value and p.get("agentKey") == cli for p in _routing_profiles())
    return True


def routing_fits(part: str) -> Any:
    def valid(row: dict[str, Any], value: Any) -> bool:
        return _fits(part, row["_cli"], value)

    return valid


def _same_order(row_ids: list[str]) -> bool:
    """Each category's picks still next to each other."""
    seen: list[str] = []
    for row_id in row_ids:
        ci = row_id.partition(":")[0]
        if ci in seen and seen[-1] != ci:
            return False
        if ci not in seen:
            seen.append(ci)
    return True


def routing_order_fits(rows: list[dict[str, Any]], row_ids: list[str]) -> bool:
    return _same_order(row_ids)


async def _save_routing(ctx: Any, change: Any) -> str:
    """Re-read the all-projects table, check the row the phone saw is still
    there, apply ``change(categories, index)`` and save it as the window's
    Save does (cli_routing.save_global). Never a project's own table."""
    from . import cli_routing

    table = await asyncio.to_thread(cli_routing.read_global)
    categories = [{**c, "picks": [dict(p) for p in c["picks"]]} for c in table["categories"]]
    ci, pi = ctx.row["_ci"], ctx.row["_pi"]
    if ci >= len(categories) or categories[ci]["name"] != ctx.row["_name"] or pi >= len(categories[ci]["picks"]):
        return "stale"
    reason = change(categories[ci]["picks"], pi)
    if reason:
        return reason
    try:
        await asyncio.to_thread(cli_routing.save_global, {"categories": categories})
    except cli_routing.RoutingTableError:
        return "invalid_value"
    return ""


def set_pick_part(part: str) -> Any:
    async def write(ctx: Any, value: Any) -> str:
        def change(picks: list[dict[str, str]], pi: int) -> str:
            pick = picks[pi]
            if part == "cli":
                # A model, effort and account belong to one CLI.
                picks[pi] = {"cli": value} if value != pick["cli"] else pick
                return ""
            if not _fits(part, pick["cli"], value):
                return "invalid_value"
            if value:
                pick[part] = value
            else:
                pick.pop(part, None)
            return ""

        return await _save_routing(ctx, change)

    return write


async def _add_pick(ctx: Any) -> tuple[str, str, str]:
    """A new choice right after this one, on Claude Code, as the window's
    "Add choice" starts one (the first of its CLI list)."""
    from . import cli_routing

    def change(picks: list[dict[str, str]], pi: int) -> str:
        if len(picks) >= cli_routing.MAX_PICKS:
            return "invalid_value"
        picks.insert(pi + 1, {"cli": "claude"})
        return ""

    reason = await _save_routing(ctx, change)
    return ("refused", reason, "") if reason else ("done", "", "")


async def _remove_pick(ctx: Any) -> tuple[str, str, str]:
    def change(picks: list[dict[str, str]], pi: int) -> str:
        if len(picks) <= 1:
            return "invalid_value"
        del picks[pi]
        return ""

    reason = await _save_routing(ctx, change)
    return ("refused", reason, "") if reason else ("done", "", "")


async def reorder_routing(ctx: Any, row_ids: list[str]) -> str:
    """A new order of the picks: categories in the order their picks now come,
    each category's picks in their new order."""
    from . import cli_routing

    table = await asyncio.to_thread(cli_routing.read_global)
    current = [_pick_row_id(ci, pi) for ci, c in enumerate(table["categories"]) for pi in range(len(c["picks"]))]
    if sorted(row_ids) != sorted(current) or not _same_order(row_ids):
        return "stale"
    order: dict[int, list[int]] = {}
    for row_id in row_ids:
        ci, _, pi = row_id.partition(":")
        order.setdefault(int(ci), []).append(int(pi))
    categories = [{**table["categories"][ci], "picks": [table["categories"][ci]["picks"][pi] for pi in picks]}
                  for ci, picks in order.items()]
    try:
        await asyncio.to_thread(cli_routing.save_global, {"categories": categories})
    except cli_routing.RoutingTableError:
        return "invalid_value"
    return ""


# ── webhooks ──────────────────────────────────────────────────────────────


async def webhook_rows(lang: str) -> list[dict[str, Any]]:
    from . import webhook_ws

    rows = await asyncio.to_thread(webhook_ws._service().store.list)  # noqa: SLF001
    return [{"rowId": str(r["id"]), "label": str(r.get("name") or r["id"]), "detail": str(r.get("kind") or ""),
             "values": {"enabled": bool(r.get("enabled"))}, "actions": []} for r in rows]


async def set_webhook(ctx: Any, value: Any) -> str:
    from . import webhook_ws

    refused = await webhook_ws.set_trigger_enabled(ctx.row_id, bool(value))
    if refused is None:
        return ""
    return "stale" if refused[0] == "NOT_FOUND" else "blocked"


# ── chat bots and bindings ────────────────────────────────────────────────


def _manager() -> Any:
    from . import channels

    return channels.get_manager()


async def channels_global(lang: str) -> list[dict[str, Any]]:
    mgr = _manager()
    if mgr is None:
        return []
    return [{"rowId": "all", "label": "", "values": {"enabled": bool(mgr.list().get("enabled"))}, "actions": []}]


async def set_channels_global(ctx: Any, value: Any) -> str:
    mgr = _manager()
    if mgr is None:
        return "failed"
    await mgr.set_global_enabled(bool(value))
    return ""


async def bot_rows(lang: str) -> list[dict[str, Any]]:
    mgr = _manager()
    if mgr is None:
        return []
    rows = []
    for platform in mgr.list().get("platforms") or []:
        for bot in platform.get("accounts") or []:
            rows.append({"rowId": f"{platform['platform']}/{bot['account']}",
                         "label": str(bot.get("name") or bot["account"]), "detail": str(platform["platform"]),
                         "values": {"enabled": bool(bot.get("enabled")), "name": str(bot.get("name") or "")},
                         "actions": ["channels.bot.remove"], "_platform": platform["platform"],
                         "_account": bot["account"]})
    return rows


async def set_bot_enabled(ctx: Any, value: Any) -> str:
    mgr = _manager()
    if mgr is None:
        return "failed"
    await mgr.set_enabled(ctx.row["_platform"], bool(value), ctx.row["_account"])
    return ""


async def rename_bot(ctx: Any, value: Any) -> str:
    mgr = _manager()
    if mgr is None:
        return "failed"
    await mgr.rename_account(ctx.row["_platform"], ctx.row["_account"], value)
    return ""


async def _remove_bot(ctx: Any) -> tuple[str, str, str]:
    mgr = _manager()
    if mgr is None:
        return "refused", "failed", ""
    await mgr.remove(ctx.row["_platform"], ctx.row["_account"])
    return "done", "", ""


VERBOSITY = tuple((v, f"channels.pane.verbosity-{v}", {}) for v in ("replies", "minimal", "standard", "full"))


async def binding_rows(lang: str) -> list[dict[str, Any]]:
    from . import agent_messaging

    mgr = _manager()
    if mgr is None:
        return []
    rows = []
    for b in (mgr.bindings() or {}).get("bindings") or []:
        if b.get("state") == "closed":
            continue
        pane = agent_messaging.current(str(b.get("pane_id") or ""))
        rows.append({"rowId": str(b["pane_id"]), "label": str(b.get("title") or b.get("chat_id") or ""),
                     "detail": " · ".join(x for x in (getattr(pane, "name", ""), str(b.get("platform") or "")) if x),
                     "values": {"verbosity": str(b.get("verbosity") or "replies")},
                     "actions": ["channels.binding.unbind"]})
    return rows


async def set_verbosity(ctx: Any, value: Any) -> str:
    mgr = _manager()
    if mgr is None:
        return "failed"
    out = await mgr.set_binding_options(ctx.row_id, value)
    return "" if out.get("ok", True) else "failed"


async def _unbind(ctx: Any) -> tuple[str, str, str]:
    mgr = _manager()
    if mgr is None:
        return "refused", "failed", ""
    await mgr.unbind(ctx.row_id, reason="phone")
    return "done", "", ""


# ── status badges ─────────────────────────────────────────────────────────

_BADGES = "agentTeam.statusBadges"
BADGE_IDS = ("starting", "running", "idle", "awaiting", "stopped", "exited", "error", "waiting", "disconnected")
BADGE_DEFAULTS = {"starting": "yellow", "running": "green", "idle": "blue", "awaiting": "orange", "stopped": "ink",
                  "exited": "gray", "error": "red", "waiting": "gray", "disconnected": "ink"}
#: The palette's keys; the window draws them from its theme, these are their light-theme hues.
BADGE_COLORS = (("green", "#2f8a43"), ("yellow", "#c99a06"), ("orange", "#c45a1c"), ("red", "#c8352f"),
                ("blue", "#3a66d6"), ("purple", "#7650dc"), ("pink", "#b8367d"), ("cyan", "#0b8a9c"),
                ("gray", "#808080"), ("ink", "#333333"))
_LEGACY_LABEL = {"zh-TW": "labelZh", "en-US": "labelEn", "ja-JP": "labelJa"}


def _badge_prefs(doc: dict[str, Any]) -> dict[str, Any]:
    raw = doc.get(_BADGES)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {}
    return raw if isinstance(raw, dict) else {}


async def badge_rows(lang: str) -> list[dict[str, Any]]:
    from .mobile_settings import text

    prefs = _badge_prefs(await _ui())
    rows = []
    for status in BADGE_IDS:
        pref = prefs.get(status) if isinstance(prefs.get(status), dict) else {}
        labels = pref.get("labels") if isinstance(pref.get("labels"), dict) else {}
        name = labels.get(lang) or pref.get(_LEGACY_LABEL.get(lang, ""), "") or ""
        rows.append({"rowId": status, "label": name or text(f"paneStatus.{status}", lang),
                     "values": {"name": name, "color": pref.get("color") or BADGE_DEFAULTS[status]},
                     "actions": ["statusBadges.reset"] if pref else []})
    return rows


def set_badge(part: str) -> Any:
    async def write(ctx: Any, value: Any) -> str:
        prefs = _badge_prefs(await _ui())
        pref = dict(prefs.get(ctx.row_id) or {})
        if part == "color":
            pref["color"] = value
        else:
            labels = dict(pref.get("labels") or {})
            labels[ctx.lang] = value
            labels = {k: v for k, v in labels.items() if v}
            pref["labels"] = labels
            legacy = _LEGACY_LABEL.get(ctx.lang)
            if legacy:
                pref.pop(legacy, None)
        prefs[ctx.row_id] = pref
        await _ui_put({_BADGES: json.dumps(prefs)})
        return ""

    return write


async def badge_colors(lang: str) -> list[dict[str, Any]]:
    from .mobile_settings import text

    return [{"value": key, "label": text(f"statusBadges.color.{key}", lang), "hex": hex_} for key, hex_ in BADGE_COLORS]


async def _reset_badge(ctx: Any) -> tuple[str, str, str]:
    prefs = _badge_prefs(await _ui())
    prefs.pop(ctx.row_id, None)
    await _ui_put({_BADGES: json.dumps(prefs) if prefs else None})
    return "done", "", ""


async def reset_all_badges(ctx: Any) -> tuple[str, str, str]:
    await _ui_put({_BADGES: None})
    return "done", "", ""


# ── share links ───────────────────────────────────────────────────────────


async def _share_client() -> Any:
    from . import server_link, share_links

    if server_link.link_state() != server_link.STATE_CONNECTED:
        return None
    return share_links.ServerLinksClient()


async def share_rows(lang: str) -> list[dict[str, Any]]:
    from . import share_links

    client = await _share_client()
    if client is None:
        return []
    try:
        links = await share_links.list_links(client)
    except Exception:  # noqa: BLE001 - shown as no rows; the window says why
        log.warning("listing share links for a phone failed", exc_info=True)
        return []
    rows = []
    for link in links:
        if not link.get("active", True):
            continue
        detail = " · ".join(x for x in (str(link.get("pane") or ""), _when(link.get("expiresAt"))) if x)
        rows.append({"rowId": str(link["linkId"]), "label": str(link.get("title") or link["linkId"]),
                     "detail": detail, "values": {}, "actions": ["share.revoke"]})
    return rows


def _when(ms: Any) -> str:
    if not isinstance(ms, (int, float)) or ms <= 0:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ms / 1000 if ms > 1e11 else ms))


async def _revoke_share(ctx: Any) -> tuple[str, str, str]:
    from . import share_links

    client = await _share_client()
    if client is None:
        return "refused", "failed", ""
    await share_links.revoke(client, ctx.row_id)
    return "done", "", ""


async def revoke_all_card(ctx: Any) -> tuple[str, str, list[dict[str, str]]]:
    """How many links stop opening; asked on a card every time."""
    from . import share_links
    from .channels import quick_menu
    from .mobile_settings import text

    client = await _share_client()
    if client is None:
        raise ValueError("share links are not reachable")
    links = [x for x in await share_links.list_links(client) if x.get("active", True)]
    if not links:
        raise ValueError("no share link to revoke")
    lang = ctx.lang if ctx.lang in quick_menu.STRINGS else quick_menu.DEFAULT_LANGUAGE
    return (text("settings.cloud.share.revoke-all", ctx.lang),
            quick_menu.text(lang, "revoke_all_confirm", count=len(links)), [])


async def revoke_all_shares(ctx: Any) -> tuple[str, str, str]:
    """Every share link of this account, as the window's Revoke All does."""
    from . import share_links

    client = await _share_client()
    if client is None:
        return "refused", "failed", ""
    await share_links.revoke_all(client)
    return "done", "", ""


#: How many recent files the create action offers.
SHARE_CHOICES_MAX = 30
_SHARE_TITLE_READ = 64 * 1024


def _share_candidates() -> list[dict[str, Any]]:
    """The recent files the window's share feature allows: each kind's own
    folders in the recent workspaces, newest first. Never wider than
    share_links.KINDS; ``create`` still runs share_links' own checks."""
    import hashlib
    from pathlib import Path

    from . import app, share_links

    seen: set[str] = set()
    found: list[dict[str, Any]] = []
    plans_off = app.plans_plugin_disabled()
    for entry in app.recent_workspaces_store.list():
        root = entry.get("path")
        if not entry.get("exists") or not isinstance(root, str):
            continue
        for kind, spec in share_links.KINDS.items():
            for folder in spec.folders:
                directory = Path(root, *folder)
                if not directory.is_dir():
                    continue
                if plans_off and (kind == "plan" or folder == (".agent-team", "plans")):
                    continue
                for path in directory.iterdir():
                    name = path.name.lower()
                    if not name.endswith(spec.suffixes) or name.startswith(("_", ".")) or not path.is_file():
                        continue
                    key = str(path)
                    if key in seen:
                        continue
                    seen.add(key)
                    found.append({"path": key, "kind": kind, "workspace": Path(root).name,
                                  "modifiedAt": int(path.stat().st_mtime * 1000),
                                  "value": hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]})
    found.sort(key=lambda c: c["modifiedAt"], reverse=True)
    found = found[:SHARE_CHOICES_MAX]
    for choice in found:
        path = Path(choice["path"])
        try:
            with path.open("rb") as fh:
                head = fh.read(_SHARE_TITLE_READ).decode("utf-8", "replace")
        except OSError:
            head = ""
        choice["label"] = share_links._title(head, path)  # noqa: SLF001 - the window's own title rule
    return found


async def share_choices(lang: str) -> list[dict[str, Any]]:
    """Title, kind and modification time only: no path, no content."""
    rows = await asyncio.to_thread(_share_candidates)
    return [{"value": c["value"], "label": c["label"], "kind": c["kind"], "modifiedAt": c["modifiedAt"]}
            for c in rows]


async def _share_target(ctx: Any) -> dict[str, Any] | None:
    """The chosen file from ``{target, replyKey}``, with a usable reply key."""
    from . import mobile_pairing

    target, reply = ctx.args.get("target"), ctx.args.get("replyKey")
    if not isinstance(target, str) or not isinstance(reply, str):
        return None
    try:
        if len(mobile_pairing.from_b64url(reply)) != 32:
            return None
    except (ValueError, TypeError):
        return None
    rows = await asyncio.to_thread(_share_candidates)
    return next((c for c in rows if c["value"] == target), None)


async def share_card(ctx: Any) -> tuple[str, str, list[dict[str, str]]]:
    """What is shared, what the other person can do, and when it expires."""
    from . import share_links
    from .mobile_settings import text

    lang = ctx.lang
    choice = await _share_target(ctx)
    if choice is None:
        raise ValueError("no such file to share")
    ctx.held["choice"] = choice  # never from args: the phone writes those
    days = share_links.KINDS[choice["kind"]].ttl_days
    expires = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + days * 86400))
    what = own_text("share-from", lang, file=choice["label"], workspace=choice["workspace"])
    return (text("settings.cloud.share.title", lang), own_text("share-can", lang, expires=expires),
            [{"id": "share.create", "label": what}])


async def create_share(ctx: Any) -> tuple[str, str, str]:
    from . import app, mobile_pairing, share_links
    from .ipc import make_event

    choice = ctx.held.get("choice") or await _share_target(ctx)
    if choice is None:
        return "refused", "invalid_value", ""
    client = await _share_client()
    if client is None:
        return "refused", "failed", ""
    try:
        created = await share_links.create_share(client, choice["path"], choice["kind"], created_by="user",
                                                 pane=await _phone_name(ctx.phone_id))
    except Exception as err:  # noqa: BLE001 - refused file, no ring, server error; never the URL
        log.warning("a phone's share link was not created: %s", type(err).__name__)
        return "refused", "failed", ""
    await app.broadcast(make_event("share.created", {"linkId": created.link_id, "expiresAt": created.expires_at,
                                                     "createdBy": "user", "pane": "", "agent": "", "masked": []}))
    # The URL carries the link's only key: it crosses the relay sealed to
    # the phone's one-request key, never in the clear.
    ctx.extra["sealed"] = mobile_pairing.seal_share_url(created.url, ctx.args["replyKey"], ctx.req_id,
                                                        ctx.phone_id, ctx.device_id)
    return "done", "", ""


# ── reclaim now ───────────────────────────────────────────────────────────


async def reclaim_now(ctx: Any) -> tuple[str, str, str]:
    """Reclaim now: the same call as the window's button and the chat
    notice's (resource_monitor.reclaim_idle), judged by the window holding
    each pane; says what was left and why."""
    from . import resource_monitor

    from .channels import manager, quick_menu

    out = await resource_monitor.reclaim_idle("phone")
    if not out.get("ok"):
        return "refused", "failed", ""
    lang = ctx.lang if ctx.lang in quick_menu.STRINGS else quick_menu.DEFAULT_LANGUAGE
    message = own_text("reclaimed", ctx.lang, count=int(out.get("reclaimed") or 0))
    skipped = manager._reclaim_skipped_text(lang, out.get("skipped") or [])  # noqa: SLF001 - the chat's own wording
    return "done", "", f"{message}\n{skipped}" if skipped else message


# ── row actions, and which list each acts on ──────────────────────────────


def _row_actions() -> tuple[Any, ...]:
    from .mobile_settings import Action

    return (
        Action("cli_profiles.switch", "settings.accounts.cli.set-default", "b", _switch_account),
        Action("cli_profiles.refreshQuota", "settings.accounts.cli.refresh-quota", "a", _refresh_quota),
        Action("cli_profiles.delete", "settings.accounts.cli.delete", "b", _delete_account,
               confirm="settings.accounts.cli.delete-confirm", destructive=True),
        Action("channels.bot.remove", "channels.remove", "b", _remove_bot, confirm="bot-remove-ask",
               destructive=True),
        Action("channels.binding.unbind", "channels.bindings.unbind", "b", _unbind,
               confirm="channels.bindings.unbind-confirm", destructive=True),
        Action("statusBadges.reset", "statusBadges.reset-one", "a", _reset_badge),
        Action("share.revoke", "settings.cloud.share.revoke", "a", _revoke_share, destructive=True),
        Action("taskRouting.addPick", "taskRouting.add-pick", "b", _add_pick),
        Action("taskRouting.removePick", "channels.remove", "b", _remove_pick, destructive=True),
    )


_ROW_ACTIONS: tuple[Any, ...] = ()


def row_actions() -> tuple[Any, ...]:
    """The actions a list row offers (built on first use: they are
    mobile_settings.Action, which imports this module)."""
    global _ROW_ACTIONS
    if not _ROW_ACTIONS:
        _ROW_ACTIONS = _row_actions()
    return _ROW_ACTIONS


_ROWS_FOR = {
    "cli_profiles.": account_rows, "channels.bot.": bot_rows, "channels.binding.": binding_rows,
    "statusBadges.": badge_rows, "share.": share_rows, "taskRouting.": routing_rows,
}


async def rows_for_action(action_id: str, lang: str) -> list[dict[str, Any]]:
    for prefix, rows in _ROWS_FOR.items():
        if action_id.startswith(prefix):
            return await rows(lang)
    return []
