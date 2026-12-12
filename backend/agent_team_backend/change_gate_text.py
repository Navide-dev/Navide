"""Chat wording for the change gate: the summary after an instruction was
carried out and the confirmation card. Only what the user needs to read."""

from __future__ import annotations

import json
from typing import Any

#: How many item names a summary lists before it says "and N more".
LIST_MAX = 30

_VERBS = {
    "zh-TW": {
        "scheduler.remove": "已刪除排程", "scheduler.update": "已修改排程",
        "scheduler.enable": "已啟用排程", "scheduler.disable": "已暫停排程",
        "scheduler.run_now": "已立即執行排程", "plan.approve": "已核准計畫",
    },
    "en": {
        "scheduler.remove": "Deleted schedules", "scheduler.update": "Changed schedules",
        "scheduler.enable": "Resumed schedules", "scheduler.disable": "Paused schedules",
        "scheduler.run_now": "Ran schedules now", "plan.approve": "Approved plan",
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
    pane = payload.get("pane_name") or ""
    count = s("count", code, n=len(items)) if len(items) > 1 else ""
    lines = [head + count + (s("by", code, pane=pane) if pane else "")]
    for item in items[:LIST_MAX]:
        lines.append(f"• {item.get('label') or item.get('id')}")
    if len(items) > LIST_MAX:
        lines.append("• " + s("more", code, n=len(items) - LIST_MAX))
    if kind == "scheduler.remove":
        lines.append(s("restore", code))
    return "\n".join(lines)


def card_text(request: dict[str, Any], lang: str = "") -> str:
    pane = (request.get("requester") or {}).get("pane_name") or ""
    lines = [s("card_title", lang, pane=pane or "Agent"), str(request.get("summary") or "")]
    items = request.get("items") or []
    for item in items[:LIST_MAX]:
        lines.append(f"• {item.get('label') or item.get('id')}")
        if item.get("detail"):
            lines.append("  " + _detail(item["detail"]))
    if len(items) > LIST_MAX:
        lines.append("• " + s("more", lang, n=len(items) - LIST_MAX))
    return "\n".join(line for line in lines if line)


DETAIL_MAX = 300


def _detail(detail: Any) -> str:
    text = json.dumps(detail, ensure_ascii=False, separators=(", ", ": "), default=str)
    return text if len(text) <= DETAIL_MAX else text[: DETAIL_MAX - 1] + "…"
