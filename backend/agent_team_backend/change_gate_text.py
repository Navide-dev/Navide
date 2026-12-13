"""Chat wording for the change gate: the summary after an instruction was
carried out and the confirmation card. Only what the user needs to read."""

from __future__ import annotations

import json
import unicodedata
from typing import Any

#: How many item names a summary lists before it says "and N more".
LIST_MAX = 30

_VERBS = {
    "zh-TW": {
        "scheduler.remove": "已刪除排程", "scheduler.update": "已修改排程",
        "scheduler.enable": "已啟用排程", "scheduler.disable": "已暫停排程",
        "scheduler.run_now": "已立即執行排程", "plan.approve": "已核准計畫",
        "share.extend": "已延長分享連結", "share.purge": "已撤銷分享連結",
        "account.rename": "已重新命名帳號", "account.reorder": "已調整帳號順序",
        "workspace.rename": "已修改工作區名稱", "pane.reorder": "已移動分格",
        "plugin.setting": "已修改外掛設定", "plan.pin": "已變更計畫釘選",
        "plan.delete": "已刪除計畫", "plan.archive": "已變更計畫封存",
        "plan.rename": "已重新命名計畫", "plan_note.edit": "已修改審查留言",
        "plan_note.delete": "已刪除審查留言", "plan_todo.edit": "已修改待辦",
        "plan_todo.delete": "已刪除待辦",
    },
    "en": {
        "scheduler.remove": "Deleted schedules", "scheduler.update": "Changed schedules",
        "scheduler.enable": "Resumed schedules", "scheduler.disable": "Paused schedules",
        "scheduler.run_now": "Ran schedules now", "plan.approve": "Approved plan",
        "share.extend": "Extended share links", "share.purge": "Revoked share links",
        "account.rename": "Renamed accounts", "account.reorder": "Reordered accounts",
        "workspace.rename": "Renamed workspace", "pane.reorder": "Moved pane",
        "plugin.setting": "Changed plugin settings", "plan.pin": "Changed plan pins",
        "plan.delete": "Deleted plans", "plan.archive": "Changed plan archiving",
        "plan.rename": "Renamed plans", "plan_note.edit": "Edited review notes",
        "plan_note.delete": "Deleted review notes", "plan_todo.edit": "Edited todos",
        "plan_todo.delete": "Deleted todos",
    },
}
_STRINGS = {
    "zh-TW": {
        "fallback": "已完成變更", "count": "（{n} 項）", "more": "另外 {n} 項", "by": " · {pane}",
        "restore": "刪除的排程 24 小時內可以在排程面板復原。",
        "card_title": "{pane} 想做這項變更，要執行嗎？", "approve": "執行", "reject": "不要",
        "decided_ok": "已執行。", "decided_no": "已取消。", "spent": "這個按鈕已經用過或已過期。",
    },
    "en": {
        "fallback": "Done", "count": " ({n})", "more": "and {n} more", "by": " · {pane}",
        "restore": "Deleted schedules can be restored from the Schedule panel for 24 hours.",
        "card_title": "{pane} wants to make this change. Go ahead?", "approve": "Go ahead",
        "reject": "Don't", "decided_ok": "Done.", "decided_no": "Cancelled.",
        "spent": "This button was already used or has expired.",
    },
}


def _lang(lang: str) -> str:
    return "zh-TW" if str(lang or "").lower().startswith("zh") else "en"


def s(key: str, lang: str = "", **kw: Any) -> str:
    return _STRINGS[_lang(lang)][key].format(**kw)


def summary_text(payload: dict[str, Any], lang: str = "") -> str:
    code = _lang(lang)
    kind = str(payload.get("kind") or "")
    head = _VERBS[code].get(kind) or _STRINGS[code]["fallback"]
    items = payload.get("items") or []
    pane = clean(payload.get("pane_name") or "")
    count = s("count", code, n=len(items)) if len(items) > 1 else ""
    lines = [head + count + (s("by", code, pane=pane) if pane else "")]
    for item in items[:LIST_MAX]:
        lines.append(f"• {_name(item, code)}")
    if len(items) > LIST_MAX:
        lines.append("• " + s("more", code, n=len(items) - LIST_MAX))
    if kind == "scheduler.remove":
        lines.append(s("restore", code))
    return "\n".join(lines)


def card_text(request: dict[str, Any], lang: str = "") -> str:
    code = _lang(lang)
    kind = str(request.get("kind") or "")
    pane = clean((request.get("requester") or {}).get("pane_name") or "")
    lines = [s("card_title", code, pane=pane or _NAMES[code]["outside"]),
             _ASK[code].get(kind) or clean(request.get("summary") or "")]
    items = request.get("items") or []
    for item in items[:LIST_MAX]:
        lines.append(f"• {_name(item, code)}")
        detail = item.get("detail")
        if isinstance(detail, dict):
            lines.extend("  " + line for line in _detail_lines(detail, code))
    if len(items) > LIST_MAX:
        lines.append("• " + s("more", code, n=len(items) - LIST_MAX))
    return "\n".join(line for line in lines if line)


#: What the card asks, per kind: the change in the user's words.
_ASK = {
    "zh-TW": {
        "share.extend": "延長分享連結的期限", "share.purge": "撤銷分享連結",
        "account.rename": "重新命名帳號", "account.reorder": "調整帳號順序",
        "workspace.rename": "修改工作區名稱", "pane.reorder": "移動分格",
        "plugin.setting": "修改外掛設定", "plan.pin": "變更計畫釘選",
        "plan.delete": "刪除計畫", "plan.archive": "變更計畫封存",
        "plan.rename": "重新命名計畫", "plan_note.edit": "修改審查留言",
        "plan_note.delete": "刪除審查留言", "plan_todo.edit": "修改待辦",
        "plan_todo.delete": "刪除待辦",
    },
    "en": {
        "share.extend": "Extend share links", "share.purge": "Revoke share links",
        "account.rename": "Rename an account", "account.reorder": "Reorder accounts",
        "workspace.rename": "Rename the workspace", "pane.reorder": "Move a pane",
        "plugin.setting": "Change a plugin setting", "plan.pin": "Pin or unpin a plan",
        "plan.delete": "Delete plans", "plan.archive": "Archive or unarchive a plan",
        "plan.rename": "Rename a plan", "plan_note.edit": "Edit a review note",
        "plan_note.delete": "Delete a review note", "plan_todo.edit": "Edit a todo",
        "plan_todo.delete": "Delete a todo",
    },
}
#: Names Navide gives what has none of its own (an item's ``label_key``).
_NAMES = {
    "zh-TW": {"default_account": "預設帳號", "untitled_link": "未命名的分享連結",
              "account_order": "帳號順序", "outside": "外部工具", "unnamed": "（未命名）"},
    "en": {"default_account": "Default account", "untitled_link": "Untitled share link",
           "account_order": "Account order", "outside": "An outside tool", "unnamed": "(untitled)"},
}
_DETAIL = {
    "zh-TW": {
        "new_name": "新名稱：{v}", "clear_name": "清除名稱", "new_value": "新的值：{v}", "on": "開啟",
        "off": "關閉", "new_text": "新內容：{v}", "current_text": "內容：{v}", "new_order": "新順序：{v}",
        "by_quota": "依剩餘額度", "days": "延長 {v} 天", "place_of": "移到「{v}」的位置",
        "pin": "釘選", "unpin": "取消釘選", "archive": "封存", "unarchive": "取消封存",
    },
    "en": {
        "new_name": "New name: {v}", "clear_name": "Clear the name", "new_value": "New value: {v}", "on": "On",
        "off": "Off", "new_text": "New text: {v}", "current_text": "Text: {v}", "new_order": "New order: {v}",
        "by_quota": "By quota left", "days": "Extend by {v} days", "place_of": "Move to where \u201c{v}\u201d is",
        "pin": "Pin", "unpin": "Unpin", "archive": "Archive", "unarchive": "Unarchive",
    },
}

DETAIL_MAX = 300
NAME_MAX = 80
#: Bidirectional overrides and isolates: they can reorder what a card shows.
_BIDI = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))


def clean(text: Any, limit: int = NAME_MAX) -> str:
    """A name or value from an agent, a plugin or the user, safe on one card
    line: control characters, line and paragraph breaks and bidi overrides
    become spaces, runs of space collapse, a Markdown link cannot form (chat
    text is rendered as Markdown), and it is cut to ``limit`` characters."""
    out = []
    for ch in str(text if text is not None else ""):
        if unicodedata.category(ch) in ("Cc", "Zl", "Zp") or ord(ch) in _BIDI:
            out.append(" ")
        else:
            out.append(ch)
    flat = " ".join("".join(out).split()).replace("](", "]\u200b(")
    return flat if len(flat) <= limit else flat[: limit - 1] + "\u2026"


def _name(item: dict[str, Any], code: str) -> str:
    key = item.get("label_key")
    if isinstance(key, str) and key in _NAMES[code]:
        return _NAMES[code][key]
    return clean(item.get("label") or "") or _NAMES[code]["unnamed"]


def _value(value: Any, code: str) -> str:
    if isinstance(value, bool):
        return _DETAIL[code]["on" if value else "off"]
    if isinstance(value, dict):
        key = value.get("label_key")
        return _NAMES[code].get(key, "") if isinstance(key, str) else clean(value.get("label") or "")
    return clean(value, DETAIL_MAX)


def _detail_lines(detail: dict[str, Any], code: str) -> list[str]:
    """The new value a change asks for, one localized line per known key.
    Keys without wording of their own (a schedule's new action, prompt,
    target, timing) are still shown, as they were, so nothing a change asks
    for is hidden from whoever approves it."""
    d = _DETAIL[code]
    lines: list[str] = []
    if "new_name" in detail:
        name = clean(detail["new_name"], DETAIL_MAX)
        lines.append(d["new_name"].format(v=name) if name else d["clear_name"])
    if "new_value" in detail:
        lines.append(d["new_value"].format(v=_value(detail["new_value"], code)))
    for key in ("new_text", "current_text"):
        if key in detail:
            lines.append(d[key].format(v=clean(detail[key], DETAIL_MAX)))
    if "new_order" in detail:
        order = [name for name in (_value(v, code) for v in detail["new_order"] or []) if name]
        text = " \u2192 ".join(order)
        lines.append(d["new_order"].format(v=clean(text, DETAIL_MAX)) if order else d["by_quota"])
    if isinstance(detail.get("days"), int) and not isinstance(detail.get("days"), bool):
        lines.append(d["days"].format(v=detail["days"]))
    if "place_of" in detail:
        lines.append(d["place_of"].format(v=clean(detail["place_of"])))
    if isinstance(detail.get("pinned"), bool):
        lines.append(d["pin" if detail["pinned"] else "unpin"])
    if isinstance(detail.get("archived"), bool):
        lines.append(d["archive" if detail["archived"] else "unarchive"])
    rest = {k: v for k, v in detail.items() if k not in _DETAIL_KEYS}
    if rest:
        lines.append(clean(json.dumps(rest, ensure_ascii=False, separators=(", ", ": "), default=str), DETAIL_MAX))
    return lines


_DETAIL_KEYS = frozenset({"new_name", "new_value", "new_text", "current_text", "new_order", "days",
                          "place_of", "pinned", "archived"})
