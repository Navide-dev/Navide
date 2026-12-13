"""Chat wording for the change gate: the summary after an instruction was
carried out and the confirmation card. Only what the user needs to read."""

from __future__ import annotations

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
    items = payload.get("items") or []
    pane = clean(payload.get("pane_name") or "")
    lines: list[str] = []
    groups = _groups(items[:LIST_MAX], lambda item: _verb(kind, item, code))
    for n, (head, group) in enumerate(groups):
        count = s("count", code, n=len(group)) if len(group) > 1 else ""
        lines.append(head + count + (s("by", code, pane=pane) if pane and n == 0 else ""))
        if kind in _NO_ITEM_NAME:
            continue
        for item in group:
            lines.append(f"\u2022 {_name(item, code)}")
    if not lines:
        lines.append((_VERBS[code].get(kind) or _STRINGS[code]["fallback"])
                     + (s("by", code, pane=pane) if pane else ""))
    if len(items) > LIST_MAX:
        lines.append("\u2022 " + s("more", code, n=len(items) - LIST_MAX))
    if kind == "scheduler.remove":
        lines.append(s("restore", code))
    return "\n".join(lines)


def card_text(request: dict[str, Any], lang: str = "") -> str:
    code = _lang(lang)
    kind = str(request.get("kind") or "")
    pane = clean((request.get("requester") or {}).get("pane_name") or "")
    lines = [s("card_title", code, pane=pane or _NAMES[code]["outside"])]
    items = request.get("items") or []
    summary = clean(request.get("summary") or "")
    groups = _groups(items[:LIST_MAX], lambda item: _heading(kind, item, code) or summary)
    if not groups:
        lines.append(_ASK[code].get(kind) or summary)
    for heading, group in groups:
        lines.append(heading)
        for item in group:
            detail = item.get("detail")
            details = _detail_lines(detail, code, kind) if isinstance(detail, dict) else []
            if kind in _NO_ITEM_NAME:
                # The heading already says what the item is; the new value
                # stands in the item's place.
                lines.extend(f"\u2022 {line}" for line in details)
                continue
            lines.append(f"\u2022 {_name(item, code)}")
            lines.extend("  " + line for line in details)
    if len(items) > LIST_MAX:
        lines.append("\u2022 " + s("more", code, n=len(items) - LIST_MAX))
    return "\n".join(line for line in lines if line)


#: Kinds whose single item is named by the heading itself (an account order).
_NO_ITEM_NAME = frozenset({"account.reorder"})


def _groups(items: list[dict[str, Any]], key: Any) -> list[tuple[str, list[dict[str, Any]]]]:
    """Items under their heading, in the order the headings first appear."""
    out: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        out.setdefault(key(item), []).append(item)
    return list(out.items())


def _direction(kind: str, item: dict[str, Any]) -> bool | None:
    """For a pin or archive change: which way this item goes."""
    field = {"plan.pin": "pinned", "plan.archive": "archived"}.get(kind)
    detail = item.get("detail")
    value = detail.get(field) if field and isinstance(detail, dict) else None
    return value if isinstance(value, bool) else None


def _heading(kind: str, item: dict[str, Any], code: str) -> str:
    way = _direction(kind, item)
    if way is not None:
        return _ASK_WAY[code][(kind, way)]
    return _ASK[code].get(kind, "")


def _verb(kind: str, item: dict[str, Any], code: str) -> str:
    way = _direction(kind, item)
    if way is not None:
        return _VERBS_WAY[code][(kind, way)]
    return _VERBS[code].get(kind) or _STRINGS[code]["fallback"]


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
        "plan_todo.delete": "刪除待辦", "scheduler.update": "修改排程",
    },
    "en": {
        "share.extend": "Extend share links", "share.purge": "Revoke share links",
        "account.rename": "Rename an account", "account.reorder": "Reorder accounts",
        "workspace.rename": "Rename the workspace", "pane.reorder": "Move a pane",
        "plugin.setting": "Change a plugin setting", "plan.pin": "Pin or unpin a plan",
        "plan.delete": "Delete plans", "plan.archive": "Archive or unarchive a plan",
        "plan.rename": "Rename a plan", "plan_note.edit": "Edit a review note",
        "plan_note.delete": "Delete a review note", "plan_todo.edit": "Edit a todo",
        "plan_todo.delete": "Delete a todo", "scheduler.update": "Change a schedule",
    },
}
#: Pin and archive name the way they go.
_ASK_WAY = {
    "zh-TW": {("plan.pin", True): "釘選計畫", ("plan.pin", False): "取消釘選計畫",
              ("plan.archive", True): "封存計畫", ("plan.archive", False): "取消封存計畫"},
    "en": {("plan.pin", True): "Pin a plan", ("plan.pin", False): "Unpin a plan",
           ("plan.archive", True): "Archive a plan", ("plan.archive", False): "Unarchive a plan"},
}
_VERBS_WAY = {
    "zh-TW": {("plan.pin", True): "已釘選計畫", ("plan.pin", False): "已取消釘選計畫",
              ("plan.archive", True): "已封存計畫", ("plan.archive", False): "已取消封存計畫"},
    "en": {("plan.pin", True): "Pinned plans", ("plan.pin", False): "Unpinned plans",
           ("plan.archive", True): "Archived plans", ("plan.archive", False): "Unarchived plans"},
}
#: Names Navide gives what has none of its own (an item's ``label_key``).
_NAMES = {
    "zh-TW": {"default_account": "預設帳號", "untitled_link": "未命名的分享連結",
              "account_order": "帳號順序", "outside": "外部工具", "unnamed": "（未命名）",
              "note_pos": "第 {n} 則留言", "todo_pos": "第 {n} 項待辦"},
    "en": {"default_account": "Default account", "untitled_link": "Untitled share link",
           "account_order": "Account order", "outside": "An outside tool", "unnamed": "(untitled)",
           "note_pos": "note {n}", "todo_pos": "todo {n}"},
}
_DETAIL = {
    "zh-TW": {
        "new_name": "新名稱：{v}", "clear_name": "清除名稱", "new_value": "新的值：{v}", "on": "開啟",
        "off": "關閉", "new_text": "新內容：{v}", "current_text": "內容：{v}", "new_order": "新順序：{v}",
        "by_quota": "依剩餘額度", "days": "延長 {v} 天", "place_of": "移到「{v}」的位置",
        "with_hint": "{v}（{h}）",
        # A schedule, in the Schedule panel's words.
        "action_message": "新的動作：傳送指令給分格「{v}」", "action_message_any": "新的動作：傳送指令給分格",
        "action_pipeline": "新的動作：啟動 Pipeline「{v}」", "action_pipeline_any": "新的動作：啟動 Pipeline",
        "action_text": "新的指令內容：{v}", "when": "新的時間：{v}", "until": "結束時間：{v}",
        "enable": "啟用", "disable": "停用", "max_runs": "每日上限：{v} 次",
        "every_minutes": "每 {n} 分鐘", "every_hours": "每 {n} 小時", "daily_at": "每天 {time}",
        "weekly_at": "每{days} {time}", "day_separator": "、", "once_at": "一次：{time}",
        "days_of_week": ("週一", "週二", "週三", "週四", "週五", "週六", "週日"),
    },
    "en": {
        "new_name": "New name: {v}", "clear_name": "Clear the name", "new_value": "New value: {v}", "on": "On",
        "off": "Off", "new_text": "New text: {v}", "current_text": "Text: {v}", "new_order": "New order: {v}",
        "by_quota": "By quota left", "days": "Extend by {v} days", "place_of": "Move to where \u201c{v}\u201d is",
        "with_hint": "{v} ({h})",
        "action_message": "New action: Send an instruction to pane \u201c{v}\u201d",
        "action_message_any": "New action: Send an instruction to a pane",
        "action_pipeline": "New action: Start pipeline \u201c{v}\u201d", "action_pipeline_any": "New action: Start a pipeline",
        "action_text": "New instruction: {v}", "when": "New time: {v}", "until": "End time: {v}",
        "enable": "Enable", "disable": "Disable", "max_runs": "Daily limit: {v} runs",
        "every_minutes": "Every {n} min", "every_hours": "Every {n} h", "daily_at": "Daily at {time}",
        "weekly_at": "Every {days} at {time}", "day_separator": ", ", "once_at": "Once: {time}",
        "days_of_week": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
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
        name = _NAMES[code][key]
    else:
        name = clean(item.get("label") or "") or _NAMES[code]["unnamed"]
    return _with_hint(name, item.get("hint"), code)


def _with_hint(text: str, hint: Any, code: str) -> str:
    """``text`` followed by what tells it apart from a same-named one, when
    there is one: something the user sees in the list it comes from."""
    shown = _hint(hint, code)
    return _DETAIL[code]["with_hint"].format(v=text, h=shown) if shown else text


def _hint(hint: Any, code: str) -> str:
    if isinstance(hint, dict):
        n, of = hint.get("pos"), hint.get("of")
        if isinstance(n, int) and not isinstance(n, bool) and f"{of}_pos" in _NAMES[code]:
            return _NAMES[code][f"{of}_pos"].format(n=n)
        return ""
    return clean(hint or "")


def _value(value: Any, code: str) -> str:
    if isinstance(value, bool):
        return _DETAIL[code]["on" if value else "off"]
    if isinstance(value, dict):
        key = value.get("label_key")
        return _NAMES[code].get(key, "") if isinstance(key, str) else clean(value.get("label") or "")
    return clean(value, DETAIL_MAX)


def _leaves(value: Any, code: str) -> list[str]:
    """The values in ``value``, without the names they are filed under."""
    if isinstance(value, dict):
        return [leaf for v in value.values() for leaf in _leaves(v, code)]
    if isinstance(value, (list, tuple)):
        return [leaf for v in value for leaf in _leaves(v, code)]
    if value is None or value == "":
        return []
    if isinstance(value, bool):
        return [_DETAIL[code]["on" if value else "off"]]
    return [clean(value, DETAIL_MAX)]


def _detail_lines(detail: dict[str, Any], code: str, kind: str = "") -> list[str]:
    """The new value a change asks for, one localized line per known key.
    Anything without wording of its own still shows, as its values only, so
    nothing a change asks for is hidden from whoever approves it."""
    d = _DETAIL[code]
    lines: list[str] = []
    rest = dict(detail)
    if kind == "scheduler.update":
        lines.extend(_schedule_lines(rest, code))
    if "new_name" in rest:
        name = clean(rest.pop("new_name"), DETAIL_MAX)
        lines.append(d["new_name"].format(v=name) if name else d["clear_name"])
    if "new_value" in rest:
        lines.append(d["new_value"].format(v=_value(rest.pop("new_value"), code)))
    if "new_text" in rest:
        lines.append(d["new_text"].format(v=clean(rest.pop("new_text"), DETAIL_MAX)))
    if "current_text" in rest:
        text = clean(rest.pop("current_text"), DETAIL_MAX)
        lines.append(d["current_text"].format(v=_with_hint(text, rest.pop("current_hint", None), code)))
    if "new_order" in rest:
        order = [name for name in (_value(v, code) for v in rest.pop("new_order") or []) if name]
        text = " \u2192 ".join(order)
        lines.append(d["new_order"].format(v=clean(text, DETAIL_MAX)) if order else d["by_quota"])
    days = rest.pop("days", None)
    if isinstance(days, int) and not isinstance(days, bool):
        lines.append(d["days"].format(v=days))
    if "place_of" in rest:
        lines.append(d["place_of"].format(v=clean(rest.pop("place_of"))))
    # The heading says which way a pin or archive goes.
    rest.pop("pinned", None)
    rest.pop("archived", None)
    rest.pop("current_hint", None)
    leaves = _leaves(rest, code)
    if leaves:
        lines.append(clean(" \u00b7 ".join(leaves), DETAIL_MAX))
    return lines


def _schedule_lines(rest: dict[str, Any], code: str) -> list[str]:
    """A schedule change in the Schedule panel's words; what it reads is
    taken out of ``rest``. Workspaces and pane ids are never shown."""
    d = _DETAIL[code]
    lines: list[str] = []
    if "name" in rest:
        name = clean(rest.pop("name"), DETAIL_MAX)
        lines.append(d["new_name"].format(v=name) if name else d["clear_name"])
    action = rest.pop("action", None)
    if isinstance(action, dict):
        action = dict(action)
        for hidden in ("workspace", "pane_id", "commander_id", "pipeline_id"):
            action.pop(hidden, None)
        what = action.pop("kind", None)
        if what == "message":
            pane = clean(action.pop("pane_name", "") or "")
            lines.append(d["action_message"].format(v=pane) if pane else d["action_message_any"])
            if "text" in action:
                lines.append(d["action_text"].format(v=clean(action.pop("text"), DETAIL_MAX)))
        elif what == "pipeline_start":
            pipeline = clean(action.pop("pipeline_name", "") or "")
            lines.append(d["action_pipeline"].format(v=pipeline) if pipeline else d["action_pipeline_any"])
            if "task" in action:
                lines.append(d["action_text"].format(v=clean(action.pop("task"), DETAIL_MAX)))
        elif what is not None:
            action["kind"] = what
        if action:
            rest["action"] = action
    elif action is not None:
        rest["action"] = action
    schedule = rest.pop("schedule", None)
    if isinstance(schedule, dict):
        schedule = dict(schedule)
        until = schedule.pop("until_ms", None)
        when = _when(schedule, code)
        if when:
            lines.append(d["when"].format(v=when))
        elif schedule:
            rest["schedule"] = schedule
        if _is_ms(until):
            lines.append(d["until"].format(v=_time(until)))
    elif schedule is not None:
        rest["schedule"] = schedule
    enabled = rest.pop("enabled", None)
    if isinstance(enabled, bool):
        lines.append(d["enable" if enabled else "disable"])
    policy = rest.pop("policy", None)
    if isinstance(policy, dict):
        policy = dict(policy)
        runs = policy.pop("max_runs_per_day", None)
        if isinstance(runs, int) and not isinstance(runs, bool):
            lines.append(d["max_runs"].format(v=runs))
        if policy:
            rest["policy"] = policy
    elif policy is not None:
        rest["policy"] = policy
    return lines


def _is_ms(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _time(ms: Any) -> str:
    import datetime

    try:
        return datetime.datetime.fromtimestamp(float(ms) / 1000).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


def _when(schedule: dict[str, Any], code: str) -> str:
    """A schedule's timing as the Schedule panel lists it, or "" for one it
    does not know (left for the values-only line)."""
    import time

    d = _DETAIL[code]
    kind = schedule.get("kind")
    at = clean(schedule.get("at") or "")
    if kind == "every" and _is_ms(schedule.get("every_ms")):
        every = int(schedule["every_ms"])
        if every % 3_600_000 == 0:
            return d["every_hours"].format(n=every // 3_600_000)
        return d["every_minutes"].format(n=max(1, every // 60_000))
    if kind == "daily" and at:
        return d["daily_at"].format(time=at)
    if kind == "weekly" and at and isinstance(schedule.get("days"), list):
        names = d["days_of_week"]
        days = [names[n - 1] for n in sorted({n for n in schedule["days"]
                                              if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 7})]
        if days:
            return d["weekly_at"].format(days=d["day_separator"].join(days), time=at)
    if kind == "once":
        if _is_ms(schedule.get("at_ms")):
            return d["once_at"].format(time=_time(schedule["at_ms"]))
        if _is_ms(schedule.get("in_ms")):
            return d["once_at"].format(time=_time(time.time() * 1000 + float(schedule["in_ms"])))
    return ""
