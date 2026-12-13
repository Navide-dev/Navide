"""Chat wording for the change gate: the summary after an instruction was
carried out and the confirmation card. Only what the user needs to read."""

from __future__ import annotations

import unicodedata
from typing import Any, Callable

#: How many item names a summary lists before it says "and N more".
LIST_MAX = 30
#: What the user replies, in the chat a card went to, to have it sent again.
RESEND_WORDS = frozenset({"重送", "resend"})
#: What a cut line goes on with: indented as a detail line is.
CONTINUED_INDENT = "  "

#: Kinds from the older request registries (gate_bridge): what the summary
#: says once done, and a line the user must know first.
_AREA_VERBS = {
    "channel_bot.remove": {"zh-TW": "即將刪除機器人", "en": "Removing bot"},
    "channel.bind": {"zh-TW": "已綁定聊天室", "en": "Bound chat"},
    "skill.install": {"zh-TW": "已安裝技能", "en": "Installed skill"},
    "skill.delivery": {"zh-TW": "已把技能提供給更多 CLI", "en": "Gave skill to more CLIs"},
    "plugin.install": {"zh-TW": "已同意安裝外掛", "en": "Approved installing plugin"},
    "plugin.update": {"zh-TW": "已同意更新外掛", "en": "Approved updating plugin"},
    "plugin.rollback": {"zh-TW": "已同意把外掛退回舊版", "en": "Approved rolling plugin back"},
    "plugin.remove": {"zh-TW": "已同意移除外掛，保留資料", "en": "Approved removing plugin, keeping its data"},
    "plugin.purge": {"zh-TW": "已同意移除外掛，並刪除資料", "en": "Approved removing plugin and deleting its data"},
    "plugin.enable": {"zh-TW": "已同意啟用外掛", "en": "Approved turning plugin on"},
    "plugin.install_file": {"zh-TW": "已同意從本機檔案安裝外掛", "en": "Approved installing plugin from a local file"},
    "plugin.workspace_write": {"zh-TW": "已允許外掛修改工作區的檔案", "en": "Allowed plugin to change files in a workspace"},
    "device.approve_access": {"zh-TW": "已允許其他裝置操作分格", "en": "Allowed another device to operate a pane"},
    "device.confirm_pairing": {"zh-TW": "已確認配對", "en": "Confirmed a pairing"},
    "device.block": {"zh-TW": "已封鎖裝置", "en": "Blocked device"},
    "device.unblock": {"zh-TW": "已解除封鎖裝置", "en": "Unblocked device"},
    "device.unpair": {"zh-TW": "已取消配對裝置", "en": "Unpaired device"},
    "device.defer": {"zh-TW": "已暫不處理裝置", "en": "Set device aside"},
    "device.rebuild_trust": {"zh-TW": "已重建信任紀錄", "en": "Rebuilt the trust record"},
    "account.sign_in": {"zh-TW": "已開啟帳號登入", "en": "Opened an account sign-in"},
    "plugin.agent_write": {"zh-TW": "已允許 agent 使用會修改檔案的工具", "en": "Allowed agents to use a tool that changes files"},
    "plugin.backend_run": {"zh-TW": "已允許外掛執行背景程式", "en": "Allowed plugin to run its backend"},
    "plugin.web_port": {"zh-TW": "已允許外掛操作網頁", "en": "Allowed plugin to operate web pages"},
    "plugin.browser_write": {"zh-TW": "已允許 agent 使用會操作網頁的工具", "en": "Allowed agents to use a tool that operates web pages"},
    "plugin.git_account_add": {"zh-TW": "已允許外掛新增 Git 帳號", "en": "Allowed plugin to add a Git account"},
    "plugin.git_account_bind": {"zh-TW": "已允許外掛綁定 Git 帳號", "en": "Allowed plugin to bind a Git account"},
    "plugin.git_account_use": {"zh-TW": "已允許外掛使用 Git 帳號", "en": "Allowed plugin to use a Git account"},
    "plugin.issue_dispatch": {"zh-TW": "已允許外掛把 issue 交給 agent", "en": "Allowed plugin to hand an issue to an agent"},
    "plugin.issue_spawn": {"zh-TW": "已允許外掛為 issue 開新的 agent 分格", "en": "Allowed plugin to open an agent pane for an issue"},
    "plugin.share_publish": {"zh-TW": "已允許外掛發佈文件到 Navide Cloud", "en": "Allowed plugin to publish a document to Navide Cloud"},
    "plugin.share_chat": {"zh-TW": "已允許外掛把連結貼到聊天", "en": "Allowed plugin to post a link to a chat"},
    "plugin.keybindings": {"zh-TW": "已允許外掛新增快捷鍵", "en": "Allowed plugin to add shortcuts"},
    "plugin.send_to_pane": {"zh-TW": "已允許外掛把文字送進分格", "en": "Allowed plugin to send text to a pane"},
    "setting.set": {"zh-TW": "已修改設定", "en": "Changed setting"},
    "pairing.remove": {"zh-TW": "即將從允許名單移除", "en": "Removing from the allowed list"},
    "developer.sign_in": {"zh-TW": "已開始登入 Navide 市集", "en": "Started signing in to the Navide Marketplace"},
    "developer_key.register": {"zh-TW": "已登錄發布外掛用的金鑰", "en": "Registered the key for publishing plugins"},
    "developer_member.add": {"zh-TW": "已新增發行者成員", "en": "Added publisher member"},
    "developer_member.remove": {"zh-TW": "已移除發行者成員", "en": "Removed publisher member"},
    "plugin_version.yank": {"zh-TW": "已下架外掛版本", "en": "Yanked plugin version"},
    "plugin_version.publish": {"zh-TW": "已送出外掛版本審查", "en": "Sent plugin version for review"},
    "plugin_version.publish_changed": {"zh-TW": "已送出外掛版本審查", "en": "Sent plugin version for review"},
}
#: Deletions there is no getting back: every card for one says so.
UNDOABLE_DELETES = frozenset({
    "channel_bot.remove", "pairing.remove", "developer_member.remove", "plugin.remove", "plugin.purge",
    "share.purge", "plan.delete", "plan_note.delete", "plan_todo.delete",
})
_NOTES = {
    "developer.sign_in": {
        "zh-TW": "會用這台電腦上的 Navide Cloud 帳號完成登入。",
        "en": "Navide signs in with the Navide Cloud account on this computer.",
    },
    "developer_key.register": {
        "zh-TW": "這把金鑰能以你的名義發布外掛。",
        "en": "This key can publish plugins in your name.",
    },
    "developer_member.add": {
        "zh-TW": "對方可以用這個發行者身分發布外掛。",
        "en": "They can publish plugins under this publisher.",
    },
    "developer_member.remove": {
        "zh-TW": "移除後，對方的發布權限立即失效。",
        "en": "Once removed, their right to publish ends at once.",
    },
    "plugin_version.publish": {
        "zh-TW": "會在這台電腦簽章後上傳，Navide 市集審查通過才會公開。",
        "en": "Navide signs it on this computer and uploads it; it is listed once the Navide Marketplace approves it.",
    },
    "plugin_version.publish_changed": {
        "zh-TW": "會在這台電腦簽章後上傳，Navide 市集審查通過才會公開。",
        "en": "Navide signs it on this computer and uploads it; it is listed once the Navide Marketplace approves it.",
    },
    "plugin_version.yank": {
        "zh-TW": "下架後，新的安裝都拿不到這個版本。",
        "en": "Once yanked, new installs can no longer get this version.",
    },
    "device.unpair": {
        "zh-TW": "取消後，這台裝置要重新配對才能再連線；封鎖不受影響。這些做了不能復原。",
        "en": "Once unpaired, the device has to be paired again to connect; a block stays. This can't be undone.",
    },
    "device.defer": {
        "zh-TW": "這台裝置能使用的範圍不變，只是它下次連線前不會再問你。",
        "en": "What the device may reach does not change; you are not asked again until it gets in touch.",
    },
    "device.rebuild_trust": {
        "zh-TW": "這台電腦上的配對會全部清除，每台裝置都要重新配對。這些做了不能復原。",
        "en": "Every pairing on this computer is cleared, and each device is paired again. This can't be undone.",
    },
    "account.sign_in": {
        "zh-TW": "允許後會在電腦上開啟登入分格，登入要在電腦的瀏覽器完成。",
        "en": "Allow opens a sign-in pane on the computer; you finish signing in in its browser.",
    },
    "plugin.browser_write": {
        "zh-TW": "這是 agent 自己提出的，不是你下的指令。這個工具會操作網頁（點擊、輸入、送出）。允許後，"
                 "這個版本在這個工作區不會再問；外掛更新或要求新權限時會再問。可以在設定裡收回。",
        "en": "An agent asked for this, not you. This tool operates web pages (clicks, types, submits). Once "
              "allowed, this version is not asked again for this workspace; you are asked again after an update "
              "or a new permission. You can take it back in Settings.",
    },
    "plugin.web_port": {
        "zh-TW": "你的回答會記下來，之後不會再問；可以在設定裡更改。",
        "en": "Your answer is kept and not asked again; you can change it in Settings.",
    },
    "plugin.backend_run": {
        "zh-TW": "按「不要」之後這個版本不會再問；要改可以到設定裡允許。",
        "en": "Once you say no, this version is not asked again; you can allow it in Settings.",
    },
    "plugin.workspace_write": {
        "zh-TW": "允許後，這個外掛在這個工作區改檔案不會再問。可以在設定裡收回。",
        "en": "Once allowed, it is not asked again for this workspace. You can take it back in Settings.",
    },
    "plugin.agent_write": {
        "zh-TW": "這是 agent 自己提出的，不是你下的指令。允許後，這個版本在這個工作區不會再問；"
                 "外掛更新或要求新權限時會再問。可以在設定裡收回。",
        "en": "An agent asked for this, not you. Once allowed, this version is not asked again for this "
              "workspace; you are asked again after an update or a new permission. You can take it back in Settings.",
    },
    "pairing.remove": {
        "zh-TW": "移除後，這個人無法再透過機器人下指令。",
        "en": "Once removed, this person can no longer give commands through the bot.",
    },
    "channel_bot.remove": {
        "zh-TW": "刪除後，這個機器人所在的聊天室都會斷線，之後不會再收到訊息。",
        "en": "Once it is removed, every chat with this bot is disconnected and gets no more messages.",
    },
    "plugin.install": {
        "zh-TW": "要在 Navide 確認簽章和權限後才會裝好。",
        "en": "It is installed once you confirm its signature and permissions in Navide.",
    },
    "plugin.update": {
        "zh-TW": "要在 Navide 確認簽章和權限後才會更新。",
        "en": "It is updated once you confirm its signature and permissions in Navide.",
    },
    "plugin.install_file": {
        "zh-TW": "本機檔案，沒有經過市集審查。要在 Navide 確認權限後才會裝好。",
        "en": "A local file, not reviewed by the Marketplace. It is installed once you confirm its "
              "permissions in Navide.",
    },
}

_VERBS = {
    "zh-TW": {
        "scheduler.remove": "已刪除排程", "scheduler.update": "已修改排程",
        "scheduler.enable": "已啟用排程", "scheduler.disable": "已停用排程",
        "scheduler.run_now": "已立即執行排程", "plan.approve": "已核准計畫",
        "share.extend": "已延長分享連結", "share.purge": "已撤銷分享連結",
        "account.rename": "已重新命名帳號", "account.reorder": "已調整帳號順序",
        "workspace.rename": "已修改工作區名稱", "pane.reorder": "已移動分格",
        "plugin.setting": "已修改外掛設定", "plan.pin": "已變更計畫釘選",
        "plan.delete": "已刪除計畫", "plan.archive": "已變更計畫封存",
        "plan.rename": "已重新命名計畫", "plan_note.edit": "已修改審查留言",
        "plan_note.delete": "已刪除審查留言", "plan_todo.edit": "已修改待辦",
        "plan_todo.delete": "已刪除待辦",
        **{k: v["zh-TW"] for k, v in _AREA_VERBS.items()},
    },
    "en": {
        "scheduler.remove": "Deleted schedules", "scheduler.update": "Changed schedules",
        "scheduler.enable": "Enabled schedules", "scheduler.disable": "Disabled schedules",
        "scheduler.run_now": "Ran schedules now", "plan.approve": "Approved plan",
        "share.extend": "Extended share links", "share.purge": "Revoked share links",
        "account.rename": "Renamed accounts", "account.reorder": "Reordered accounts",
        "workspace.rename": "Renamed workspace", "pane.reorder": "Moved pane",
        "plugin.setting": "Changed plugin settings", "plan.pin": "Changed plan pins",
        "plan.delete": "Deleted plans", "plan.archive": "Changed plan archiving",
        "plan.rename": "Renamed plans", "plan_note.edit": "Edited review notes",
        "plan_note.delete": "Deleted review notes", "plan_todo.edit": "Edited todos",
        "plan_todo.delete": "Deleted todos",
        **{k: v["en"] for k, v in _AREA_VERBS.items()},
    },
}
_STRINGS = {
    "zh-TW": {
        "fallback": "已完成變更", "count": "（{n} 項）", "more": "另外 {n} 項", "by": " · {pane}",
        "restore": "刪除的排程 24 小時內可以在排程面板的「已刪除」分頁復原。",
        "unasked": "這不是你下的指令，是 {pane} 自己提出的。",
        "unasked_outside": "這不是你下的指令，是外部工具自己提出的。",
        "button_only": "這項只能由你親手確認。",
        "undoable": "這些刪了不能復原。",
        "card_title": "{pane} 想做這項變更，要執行嗎？", "approve": "執行", "reject": "不要",
        "decided_ok": "已執行。", "decided_no": "已取消。", "spent": "這個按鈕已經用過或已過期。",
        "press_in_dm": "這張卡片要在和機器人的私訊裡按。",
        "press_not_listed": "只有允許名單上的人可以按這張卡片。",
        "wrong_chat": "這張卡片不在這個聊天。",
        "part": "（{i}/{n}）", "continued": "（接上則）",
        "resend_hint": "卡片沒送完整，回覆「重送」就會重新送一次。",
    },
    "en": {
        "fallback": "Done", "count": " ({n})", "more": "and {n} more", "by": " · {pane}",
        "restore": "Deleted schedules can be restored from the Deleted tab of the Schedule panel for 24 hours.",
        "unasked": "You didn't ask for this \u2014 {pane} did.",
        "unasked_outside": "You didn't ask for this \u2014 an outside tool did.",
        "button_only": "Only you can confirm this, by tapping.",
        "undoable": "These can't be undone once deleted.",
        "card_title": "{pane} wants to make this change. Go ahead?", "approve": "Go ahead",
        "reject": "Don't", "decided_ok": "Done.", "decided_no": "Cancelled.",
        "spent": "This button was already used or has expired.",
        "press_in_dm": "Press this card in your direct messages with the bot.",
        "press_not_listed": "Only people on the allowed list can press this card.",
        "wrong_chat": "This card isn't in this chat.",
        "part": "({i}/{n}) ", "continued": "(continued)",
        "resend_hint": "The card was not sent in full. Reply \"resend\" to have it sent again.",
    },
}


def _lang(lang: str) -> str:
    return "zh-TW" if str(lang or "").lower().startswith("zh") else "en"


_SPEAKER_REFUSAL = {
    "zh-TW": "不能移除你正在用來下指令的這個帳號。",
    "en": "You can't remove the account you're giving commands from.",
}


def speaker_refusal_text(lang: str = "") -> str:
    """Why a chat account may not take itself off the allowed list."""
    return _SPEAKER_REFUSAL[_lang(lang)]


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
    if kind in _NOTES:
        lines.append(_NOTES[kind][code])
    return "\n".join(lines)


def card_text(request: dict[str, Any], lang: str = "") -> str:
    return "\n".join(line for block in _card_blocks(request, _lang(lang)) for line in block)


def card_parts(request: dict[str, Any], lang: str = "", fits: Callable[[str], bool] | None = None,
               shown: Callable[[str], str] | None = None) -> list[str]:
    """The card as the messages it is sent in: one while ``fits`` (whether a
    message goes out as it is) allows, else whole items to a message, numbered,
    and an item cut between its lines only when it alone does not fit.
    ``shown`` makes each line what the chat may see (secrets masked) before
    anything is cut: a cut never splits a secret the mask would have caught.
    However long the card, every part of it is sent."""
    code = _lang(lang)
    blocks = _card_blocks(request, code)
    if shown is not None:
        blocks = [[shown(line) for line in block] for block in blocks]
    whole = "\n".join(line for block in blocks for line in block)
    if fits is None or fits(whole):
        return [whole]
    n = 1
    while True:
        parts = _pack(blocks, code, fits, s("part", code, i=n, n=n))
        if len(str(len(parts))) == len(str(n)):
            break
        n = len(parts)
    return [s("part", code, i=i, n=len(parts)) + "\n".join(lines) for i, lines in enumerate(parts, 1)]


def _pack(blocks: list[list[str]], code: str, fits: Callable[[str], bool], mark: str) -> list[list[str]]:
    """``blocks`` packed into messages that fit with a number as wide as
    ``mark`` in front."""
    cont = s("continued", code)

    def ok(lines: list[str]) -> bool:
        return fits(mark + "\n".join(lines))

    parts: list[list[str]] = []
    cur: list[str] = []
    for block in blocks:
        if ok(cur + block):
            cur += block
            continue
        if ok(block):
            parts.append(cur)
            cur = list(block)
            continue
        # Too long for any one message: it starts here, cut between lines.
        started = False
        for line in block:
            while not ok(cur + [line]):
                if cur and cur != [cont]:
                    parts.append(cur)
                    cur = [cont] if started else []
                    continue
                # The line alone is too long: as much of it as fits. What
                # follows is indented as a detail line is, so no cut can make
                # it read as a new heading or item.
                lo, hi = 1, min(len(line) - 1, CUT_PROBE_MAX)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    lo, hi = (mid, hi) if ok(cur + [line[:mid]]) else (lo, mid - 1)
                # Past the indent, so what is left gets shorter every time.
                lo = max(lo, len(CONTINUED_INDENT) + 1)
                parts.append(cur + [line[:lo]])
                cur, line = [cont], CONTINUED_INDENT + line[lo:]
            cur.append(line)
            started = True
    if cur:
        parts.append(cur)
    return parts


#: A line above a card's question, for a card that takes another's place.
_LEADS = {
    "plugin_version.publish_changed": {
        "zh-TW": "套件在詢問之後改過了，這是新的內容。",
        "en": "The package changed after you were asked; this is the new content.",
    },
}


def _card_blocks(request: dict[str, Any], code: str) -> list[list[str]]:
    """The card's lines: its heading, then one block per item, every item and
    every value in full."""
    kind, head, groups = _card_head(request, code)
    blocks = [[_LEADS[kind][code]] + head] if kind in _LEADS else [head]
    for way, group in groups:
        # Two ways in one card (pin and unpin): each under its own sub-line.
        sub = [_ASKS[way][code][-1]] if len(groups) > 1 else []
        for item in group:
            said = _item_lines(kind, item, code)
            if kind in _NO_ITEM_NAME:
                # The first line already says what the item is; the new value
                # stands in the item's place.
                block = [f"\u2022 {line}" for line in said]
            else:
                block = [f"\u2022 {said[0]}"] + ["  " + line for line in said[1:]]
            blocks.append(sub + block)
            sub = []
    blocks.extend([note] for note in _closing(request, kind, code))
    return [b for b in ([line for line in block if line] for block in blocks) if b]


def window_card(request: dict[str, Any], lang: str = "") -> dict[str, Any]:
    """The confirmation card as a Navide window shows it: the same words as
    card_text, split so each item can be ticked. ``title`` is the card's
    first line, ``lead`` what comes above it, ``lines`` what follows it
    before the items, ``notes`` what
    follows the items, and each item has its lines without the bullet or indent (``group`` is the sub-line
    it sits under when a card holds two ways). Every item is listed."""
    code = _lang(lang)
    kind, head, groups = _card_head(request, code)
    items: list[dict[str, Any]] = []
    for way, group in groups:
        for item in group:
            entry: dict[str, Any] = {"id": str(item.get("id") or ""),
                                     "lines": _item_lines(kind, item, code) or [_name(item, code)]}
            if len(groups) > 1:
                entry["group"] = _ASKS[way][code][-1]
            items.append(entry)
    return {"lead": [_LEADS[kind][code]] if kind in _LEADS else [],
            "title": head[0], "lines": [line for line in head[1:] if line], "items": items,
            "notes": _closing(request, kind, code)}


def _closing(request: dict[str, Any], kind: str, code: str) -> list[str]:
    """The lines after a card's items: its kind's note, that the deletion cannot
    be undone, and that only a press confirms it."""
    return ([_NOTES[kind][code]] if kind in _NOTES else []) + (
        [s("undoable", code)] if kind in UNDOABLE_DELETES else []) + (
        [s("button_only", code)] if request.get("button_only") else [])


def _card_head(request: dict[str, Any], code: str) -> tuple[str, list[str], list[tuple[str, list[dict[str, Any]]]]]:
    """A card's kind, its lines above the items, and its items by way."""
    kind = str(request.get("kind") or "")
    pane = clean((request.get("requester") or {}).get("pane_name") or "")
    items = request.get("items") or []
    groups = _groups(items, lambda item: _way_kind(kind, item))
    if kind not in _ASKS and not any(k in _ASKS for k, _ in groups):
        # A kind with no wording here yet: the generic question and its summary.
        return kind, _unasked([s("card_title", code, pane=pane or _NAMES[code]["outside"]),
                               clean(request.get("summary") or "")], request, pane, code), [("", items)]
    (first, n), *others = [(k, len(g)) for k, g in groups] or [(kind, 0)]
    # An account order names its CLI on the first line (the item's label).
    of = clean(items[0].get("label") or "") if kind in _NO_ITEM_NAME and items else ""
    return kind, _unasked([ask_line(first, n, pane, code, others, of=of)], request, pane, code), groups


def _unasked(head: list[str], request: dict[str, Any], pane: str, code: str) -> list[str]:
    """Under the question: no instruction of the user's is behind it."""
    if request.get("unasked"):
        head.insert(1, clean(s("unasked", code, pane=pane), None) if pane else s("unasked_outside", code))
    return head


def _item_lines(kind: str, item: dict[str, Any], code: str) -> list[str]:
    """One item's lines on a card: its name, then the new value it asks for
    (only the new value for a kind whose first line names the item)."""
    details = _item_detail_lines(item.get("detail"), code, kind)
    return details if kind in _NO_ITEM_NAME else [_name(item, code), *details]


def ask_line(kind: str, count: int, pane: str = "", lang: str = "",
             also: list[tuple[str, int]] | tuple[tuple[str, int], ...] = (), of: str = "") -> str:
    """A confirmation card's first line: who asks to do what, to how many.

    ``kind`` is a change gate kind (pin and archive also have their way back:
    ``plan.unpin``, ``plan.unarchive``) and ``count`` how many items it
    covers: one is named without a count, more are counted ("lead wants to
    delete 8 schedules. Go ahead?"). ``also`` adds more (kind, count) parts
    to the same question, each counted ("pin 2 plans and unpin 1 plan").
    An empty ``pane`` is an outside tool. ``of`` is whose items they are,
    for a kind that says so (an account order names its CLI: "reorder the
    Claude Code accounts"). A kind without wording gets the generic
    question."""
    code = _lang(lang)
    subject = clean(pane) or _NAMES[code]["outside"]
    parts = [(kind, count), *also]
    if any(k not in _ASKS for k, _ in parts):
        return s("card_title", code, pane=subject)
    counted = len(parts) > 1
    phrases = [_ask_phrase(k, n, code, counted, clean(of)) for k, n in parts]
    if code == "zh-TW":
        # A space only after a Latin name ("lead 想"), none after Chinese ("規劃想").
        gap = " " if subject[-1].isascii() and subject[-1].isalnum() else ""
        return f"{subject}{gap}想{'、'.join(phrases)}，要執行嗎？"
    joined = phrases[0] if len(phrases) == 1 else ", ".join(phrases[:-1]) + " and " + phrases[-1]
    return f"{subject} wants to {joined}. Go ahead?"


def _ask_phrase(kind: str, n: int, code: str, counted: bool, of: str = "") -> str:
    zh_verb, measure, zh_noun, zh_tail, _zh_sub = _ASKS[kind]["zh-TW"]
    en_verb, article, one, many, en_tail, _en_sub = _ASKS[kind]["en"]
    if of and of[0].isascii() and of[0].isalnum():
        zh_of = f" {of}" + (" 的" if of[-1].isascii() and of[-1].isalnum() else "的")
    else:
        zh_of = f"{of}的" if of else ""
    zh_noun = zh_noun.format(of=zh_of)
    one = one.format(of=f"{of} " if of else "")
    countable = bool(measure) and (n > 1 or counted)
    if code == "zh-TW":
        return f"{zh_verb} {n} {measure}{zh_noun}{zh_tail}" if countable else f"{zh_verb}{zh_noun}{zh_tail}"
    if countable:
        return f"{en_verb} {n} {one if n == 1 else many}{en_tail}"
    return f"{en_verb} {article} {one}{en_tail}"


#: Kinds whose single item is named by the first line itself (an account order).
_NO_ITEM_NAME = frozenset({"account.reorder"})


def _groups(items: list[dict[str, Any]], key: Any) -> list[tuple[str, list[dict[str, Any]]]]:
    """Items under their key, in the order the keys first appear."""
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


def _way_kind(kind: str, item: dict[str, Any]) -> str:
    """The kind an item asks for, with its way back for an unpin or unarchive."""
    if _direction(kind, item) is False:
        return {"plan.pin": "plan.unpin", "plan.archive": "plan.unarchive"}[kind]
    return kind


def _verb(kind: str, item: dict[str, Any], code: str) -> str:
    way = _direction(kind, item)
    if way is not None:
        return _VERBS_WAY[code][(kind, way)]
    return _VERBS[code].get(kind) or _STRINGS[code]["fallback"]


#: What a card asks, per kind, for ask_line. zh-TW: (verb, measure word,
#: noun, tail, sub-line); en: (verb, article, singular, plural, tail,
#: sub-line). The sub-line heads this kind's items when a card holds two
#: ways (pin and unpin). An empty measure word is a change that is never
#: counted (an account order).
_ASKS: dict[str, dict[str, tuple[str, ...]]] = {
    "share.extend": {"zh-TW": ("延長", "個", "分享連結", "的期限", ""),
                     "en": ("extend", "a", "share link", "share links", "", "")},
    "share.purge": {"zh-TW": ("撤銷", "個", "分享連結", "", ""),
                    "en": ("revoke", "a", "share link", "share links", "", "")},
    "account.rename": {"zh-TW": ("重新命名", "個", "帳號", "", ""),
                       "en": ("rename", "an", "account", "accounts", "", "")},
    "account.reorder": {"zh-TW": ("調整", "", "{of}帳號順序", "", ""),
                        "en": ("reorder", "the", "{of}accounts", "", "", "")},
    "workspace.rename": {"zh-TW": ("修改", "個", "工作區的名稱", "", ""),
                         "en": ("rename", "the", "workspace", "workspaces", "", "")},
    "pane.reorder": {"zh-TW": ("移動", "個", "分格", "", ""), "en": ("move", "a", "pane", "panes", "", "")},
    "plugin.setting": {"zh-TW": ("修改", "個", "外掛設定", "", ""),
                       "en": ("change", "a", "plugin setting", "plugin settings", "", "")},
    "plan.pin": {"zh-TW": ("釘選", "個", "計畫", "", "釘選："), "en": ("pin", "a", "plan", "plans", "", "Pin:")},
    "plan.unpin": {"zh-TW": ("取消釘選", "個", "計畫", "", "取消釘選："),
                   "en": ("unpin", "a", "plan", "plans", "", "Unpin:")},
    "plan.archive": {"zh-TW": ("封存", "個", "計畫", "", "封存："),
                     "en": ("archive", "a", "plan", "plans", "", "Archive:")},
    "plan.unarchive": {"zh-TW": ("取消封存", "個", "計畫", "", "取消封存："),
                       "en": ("unarchive", "a", "plan", "plans", "", "Unarchive:")},
    "plan.delete": {"zh-TW": ("刪除", "個", "計畫", "", ""), "en": ("delete", "a", "plan", "plans", "", "")},
    "plan.rename": {"zh-TW": ("重新命名", "個", "計畫", "", ""), "en": ("rename", "a", "plan", "plans", "", "")},
    "plan.approve": {"zh-TW": ("核准", "個", "計畫", "", ""), "en": ("approve", "a", "plan", "plans", "", "")},
    "plan_note.edit": {"zh-TW": ("修改", "則", "審查留言", "", ""),
                       "en": ("edit", "a", "review note", "review notes", "", "")},
    "plan_note.delete": {"zh-TW": ("刪除", "則", "審查留言", "", ""),
                         "en": ("delete", "a", "review note", "review notes", "", "")},
    "plan_todo.edit": {"zh-TW": ("修改", "個", "待辦", "", ""), "en": ("edit", "a", "todo", "todos", "", "")},
    "plan_todo.delete": {"zh-TW": ("刪除", "個", "待辦", "", ""), "en": ("delete", "a", "todo", "todos", "", "")},
    "scheduler.remove": {"zh-TW": ("刪除", "個", "排程", "", ""),
                         "en": ("delete", "a", "schedule", "schedules", "", "")},
    "scheduler.update": {"zh-TW": ("修改", "個", "排程", "", ""),
                         "en": ("change", "a", "schedule", "schedules", "", "")},
    "scheduler.enable": {"zh-TW": ("啟用", "個", "排程", "", ""),
                         "en": ("enable", "a", "schedule", "schedules", "", "")},
    "scheduler.disable": {"zh-TW": ("停用", "個", "排程", "", ""),
                          "en": ("disable", "a", "schedule", "schedules", "", "")},
    "scheduler.run_now": {"zh-TW": ("立即執行", "個", "排程", "", ""),
                          "en": ("run", "a", "schedule", "schedules", " now", "")},
    "channel_bot.remove": {"zh-TW": ("刪除", "個", "機器人", "", ""),
                           "en": ("remove", "a", "bot", "bots", "", "")},
    "channel.bind": {"zh-TW": ("綁定", "個", "聊天室", "", ""), "en": ("bind", "a", "chat", "chats", "", "")},
    "skill.install": {"zh-TW": ("安裝", "個", "技能", "", ""), "en": ("install", "a", "skill", "skills", "", "")},
    "skill.delivery": {"zh-TW": ("把", "個", "技能", "提供給更多 CLI", ""),
                       "en": ("give", "a", "skill", "skills", " to more CLIs", "")},
    "plugin.install": {"zh-TW": ("安裝", "個", "外掛", "", ""), "en": ("install", "a", "plugin", "plugins", "", "")},
    "plugin.update": {"zh-TW": ("更新", "個", "外掛", "", ""), "en": ("update", "a", "plugin", "plugins", "", "")},
    "plugin.rollback": {"zh-TW": ("把", "個", "外掛", "退回舊版", ""),
                        "en": ("roll back", "a", "plugin", "plugins", "", "")},
    "plugin.remove": {"zh-TW": ("移除", "個", "外掛", "，保留資料", ""),
                      "en": ("remove", "a", "plugin", "plugins", ", keeping the data", "")},
    "plugin.purge": {"zh-TW": ("移除", "個", "外掛", "，並刪除資料", ""),
                     "en": ("remove", "a", "plugin", "plugins", " and delete the data", "")},
    "plugin.enable": {"zh-TW": ("啟用", "個", "外掛", "", ""), "en": ("turn on", "a", "plugin", "plugins", "", "")},
    "plugin.install_file": {"zh-TW": ("從本機檔案安裝", "個", "外掛", "", ""),
                            "en": ("install", "a", "plugin", "plugins", " from a local file", "")},
    "setting.set": {"zh-TW": ("修改", "項", "設定", "", ""), "en": ("change", "a", "setting", "settings", "", "")},
    "plugin.git_account_add": {"zh-TW": ("新增", "個", " Git 帳號", "", ""),
                               "en": ("add", "a", "Git account", "Git accounts", "", "")},
    "plugin.git_account_bind": {"zh-TW": ("綁定", "個", " Git 帳號", "到工作區", ""),
                                "en": ("bind", "a", "Git account", "Git accounts", " to a workspace", "")},
    "plugin.git_account_use": {"zh-TW": ("使用", "個", " Git 帳號", "", ""),
                               "en": ("use", "a", "Git account", "Git accounts", "", "")},
    "plugin.issue_dispatch": {"zh-TW": ("把", "個", " issue ", "交給 agent 分格", ""),
                              "en": ("hand", "an", "issue", "issues", " to an agent pane", "")},
    "plugin.issue_spawn": {"zh-TW": ("為", "個", " issue ", "開新的 agent 分格", ""),
                           "en": ("open an agent pane for", "an", "issue", "issues", "", "")},
    "plugin.send_to_pane": {"zh-TW": ("把文字送進", "個", "分格", "", ""),
                            "en": ("send text to", "a", "pane", "panes", "", "")},
    "plugin.share_publish": {"zh-TW": ("發佈", "份", "文件", "到 Navide Cloud", ""),
                             "en": ("publish", "a", "document", "documents", " to Navide Cloud", "")},
    "plugin.share_chat": {"zh-TW": ("把", "個", "連結", "貼到聊天", ""),
                          "en": ("post", "a", "link", "links", " to a chat", "")},
    "plugin.keybindings": {"zh-TW": ("新增", "組", "快捷鍵", "", ""),
                           "en": ("add", "new", "shortcuts", "shortcuts", "", "")},
    "plugin.browser_write": {"zh-TW": ("讓 agent 使用", "個", "會操作網頁的工具", "", ""),
                             "en": ("let agents use", "a", "tool that operates web pages",
                                    "tools that operate web pages", "", "")},
    "plugin.web_port": {"zh-TW": ("操作", "個", "網頁", "", ""),
                        "en": ("operate", "signed-in", "web pages", "web pages", "", "")},
    "plugin.backend_run": {"zh-TW": ("執行", "個", "外掛背景程式", "", ""),
                           "en": ("run", "its", "backend", "backends", "", "")},
    "device.approve_access": {"zh-TW": ("操作", "個", "分格", "", ""), "en": ("operate", "a", "pane", "panes", "", "")},
    "device.confirm_pairing": {"zh-TW": ("配對", "台", "裝置", "", ""), "en": ("pair with", "a", "device", "devices", "", "")},
    "device.block": {"zh-TW": ("封鎖", "台", "裝置", "", ""), "en": ("block", "a", "device", "devices", "", "")},
    "device.unblock": {"zh-TW": ("解除封鎖", "台", "裝置", "", ""), "en": ("unblock", "a", "device", "devices", "", "")},
    "device.unpair": {"zh-TW": ("取消配對", "台", "裝置", "", ""), "en": ("unpair", "a", "device", "devices", "", "")},
    "device.defer": {"zh-TW": ("暫不處理", "台", "裝置", "", ""), "en": ("set aside", "a", "device", "devices", "", "")},
    "device.rebuild_trust": {"zh-TW": ("重建", "份", "信任紀錄", "", ""),
                             "en": ("rebuild", "the", "trust record", "trust records", "", "")},
    "account.sign_in": {"zh-TW": ("登入", "個", "帳號", "", ""), "en": ("sign in", "an", "account", "accounts", "", "")},
    "plugin.workspace_write": {"zh-TW": ("修改", "個", "工作區裡的檔案", "", ""),
                               "en": ("change files in", "a", "workspace", "workspaces", "", "")},
    "plugin.agent_write": {"zh-TW": ("讓 agent 使用", "個", "會修改檔案的工具", "", ""),
                           "en": ("let agents use", "a", "tool that changes files", "tools that change files", "", "")},
    "pairing.remove": {"zh-TW": ("從允許名單移除", "個", "成員", "", ""),
                       "en": ("remove", "a", "member", "members", " from the allowed list", "")},
    "developer.sign_in": {"zh-TW": ("開始登入", "", " Navide 市集", "", ""),
                          "en": ("start signing in to", "the", "Navide Marketplace", "", "", "")},
    "developer_key.register": {"zh-TW": ("建立並登錄", "", "發布外掛用的金鑰", "", ""),
                               "en": ("create and register", "a", "key for publishing plugins", "", "", "")},
    "developer_member.add": {"zh-TW": ("新增", "位", "發行者成員", "", ""),
                             "en": ("add", "a", "publisher member", "publisher members", "", "")},
    "developer_member.remove": {"zh-TW": ("移除", "位", "發行者成員", "", ""),
                                "en": ("remove", "a", "publisher member", "publisher members", "", "")},
    "plugin_version.publish": {"zh-TW": ("發布", "個", "外掛版本", "", ""),
                               "en": ("publish", "a", "plugin version", "plugin versions", "", "")},
    "plugin_version.publish_changed": {"zh-TW": ("發布", "個", "外掛版本", "", ""),
                               "en": ("publish", "a", "plugin version", "plugin versions", "", "")},
    "plugin_version.yank": {"zh-TW": ("下架", "個", "外掛版本", "", ""),
                            "en": ("yank", "a", "plugin version", "plugin versions", "", "")},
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
              "outside": "外部工具", "unnamed": "（未命名）",
              "note_pos": "第 {n} 則留言", "todo_pos": "第 {n} 個待辦", "same_name": "有同名項目",
              "pane_hint": "分格「{name}」", "next_run_hint": "下次執行：{time}",
              "developer_account": "開發者帳號", "developer_publish": "發布外掛的權限，命名空間 {id}",
              "developer_key_new": "新的金鑰", "developer_key_replace": "取代目前的金鑰，舊金鑰會失效",
              "cloud_account": "Navide Cloud 帳號 {id}"},
    "en": {"default_account": "Default account", "untitled_link": "Untitled share link",
           "outside": "An outside tool", "unnamed": "(untitled)",
           "note_pos": "note {n}", "todo_pos": "todo {n}", "same_name": "another has this name",
           "pane_hint": "pane \u201c{name}\u201d", "next_run_hint": "next run: {time}",
           "developer_account": "Developer account", "developer_publish": "Rights to publish plugins, namespace {id}",
           "developer_key_new": "A new key", "developer_key_replace": "Replaces the current key; the old key stops working",
           "cloud_account": "Navide Cloud account {id}"},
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
        "enable": "啟用這個排程", "disable": "停用這個排程", "max_runs": "每日上限：{v} 次",
        "every_minutes": "每 {n} 分鐘", "every_hours": "每 {n} 小時", "daily_at": "每天 {time}",
        "weekly_at": "每{days} {time}", "day_separator": "、", "once_at": "只跑一次，{time}",
        "days_of_week": ("週一", "週二", "週三", "週四", "週五", "週六", "週日"),
        "action_commander": "新的動作：傳送指令給指揮", "action_evolve": "新的動作：自我優化",
        "action_ship_digest": "新的動作：上線紀錄摘要", "action_task": "新的任務：{v}",
        "catch_up": "錯過時：{v}", "catch_up_once": "補一次", "catch_up_skip": "跳過",
        "max_runs_default": "每日上限：依設定", "timeout": "每次最長執行 {v} 分鐘",
        "heavy_on": "標為重工作", "heavy_off": "不標為重工作", "until_clear": "不設結束時間",
        "anchor": "從 {time} 起算",
        "remote_workspace": "工作區：{v}", "remote_org": "來自其他組織：{v}",
        "block_hint": "要封鎖這台裝置，回覆「封鎖 {v}」。",
        "pair_code": "配對碼：{v}（兩台裝置顯示的數字相同才允許）",
        "fingerprint": "金鑰指紋：{v}", "device_ref": "裝置 ID：{v}",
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
        "enable": "Enable this schedule", "disable": "Disable this schedule", "max_runs": "Daily limit: {v} runs",
        "every_minutes": "Every {n} min", "every_hours": "Every {n} h", "daily_at": "Daily at {time}",
        "weekly_at": "Every {days} at {time}", "day_separator": ", ", "once_at": "Once, at {time}",
        "days_of_week": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
        "action_commander": "New action: Send an instruction to the commander",
        "action_evolve": "New action: Self-evolution", "action_ship_digest": "New action: Shipped Log digest",
        "action_task": "New task: {v}",
        "catch_up": "If missed: {v}", "catch_up_once": "Run once", "catch_up_skip": "Skip",
        "max_runs_default": "Daily limit: as in Settings", "timeout": "Each run may take up to {v} min",
        "heavy_on": "Marked heavy", "heavy_off": "Not marked heavy", "until_clear": "No end time",
        "anchor": "Counting from {time}",
        "remote_workspace": "Workspace: {v}", "remote_org": "From another organization: {v}",
        "block_hint": "To block this device, reply \u201cblock {v}\u201d.",
        "pair_code": "Pairing code: {v} (allow only if both devices show the same digits)",
        "fingerprint": "Key fingerprint: {v}", "device_ref": "Device ID: {v}",
    },
}

NAME_MAX = 80
#: Longer than any chat message: where the search for a line's cut starts.
CUT_PROBE_MAX = 65536
#: Bidirectional overrides and isolates: they can reorder what a card shows.
_BIDI = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))


#: Letters that draw as nothing (Hangul and Braille fillers): spaces on a card.
_FILLERS = frozenset("\u115f\u1160\u2800\u3164\uffa0")


def clean(text: Any, limit: int | None = NAME_MAX) -> str:
    """A name or value from an agent, a plugin or the user, safe on one card
    line: control and format characters (zero-width ones and bidi overrides
    among them), line and paragraph breaks and blank-looking fillers become
    spaces, runs of space collapse, a Markdown link cannot form (chat
    text is rendered as Markdown), and it is cut to ``limit`` characters (None: kept whole)."""
    out = []
    for ch in str(text if text is not None else ""):
        if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") or ord(ch) in _BIDI or ch in _FILLERS:
            out.append(" ")
        else:
            out.append(ch)
    # A visible space, not an invisible one: "](" never reaches the chat.
    flat = " ".join("".join(out).split()).replace("](", "] (")
    return flat if limit is None or len(flat) <= limit else flat[: limit - 1] + "\u2026"


#: Detail keys item_text words itself: a setting change, a chat, what tells
#: a same-named item apart.
_WORDED_DETAIL = {"setting", "from", "to", "qualifier", "same_name", "pane", "chat", "chat_kind", "bot"}
_TELL_APART = {
    "zh-TW": {"group": "群組", "direct": "私訊", "chat": "聊天室", "open": "（", "close": "）"},
    "en": {"group": "group", "direct": "DM", "chat": "chat", "open": " (", "close": ")"},
}


def item_text(item: dict[str, Any], lang: str = "") -> str:
    """One item's line: a setting as "name: old → new" in the chat's language,
    a chat as "pane → chat", anything else by its label, with what tells
    same-named ones apart."""
    code = _lang(lang)
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    if detail.get("setting"):
        from .settings_registry import display_name, display_value

        key = str(detail["setting"])
        colon = "：" if code == "zh-TW" else ": "
        return (f"{display_name(key, code)}{colon}{clean(display_value(key, detail.get('from'), code))}"
                f" → {clean(display_value(key, detail.get('to'), code))}")
    words = _TELL_APART[code]

    def told(name: str, parts: list[str]) -> str:
        parts = [p for p in parts if p]
        return f"{name}{words['open']}{' · '.join(parts)}{words['close']}" if parts else name

    same = [_NAMES[code]["same_name"]] if detail.get("same_name") else []
    if "chat" in detail:
        kind = words.get(str(detail.get("chat_kind") or ""), "")
        bot = clean(detail.get("bot") or "")
        if clean(detail.get("chat") or ""):
            chat = told(clean(detail["chat"]), [kind, bot] + same)
        else:  # an untitled chat: what kind it is and whose
            chat = told(kind or words["chat"], [bot] + same)
        return f"{clean(detail.get('pane') or '')} → {chat}"
    name = clean(item.get("label") or "") or _NAMES[code]["unnamed"]
    return told(name, [clean(detail.get("qualifier") or "")] + same)


#: The namespace a publisher member would publish under.
_NAMESPACE_LINE = {"zh-TW": "命名空間：{ns}", "en": "Namespace: {ns}"}


def _item_detail_lines(detail: Any, code: str, kind: str) -> list[str]:
    """The lines under an item: a plugin's disclosure, or what would change
    (nothing more when the item's own line already words it)."""
    if not isinstance(detail, dict):
        return []
    # The desktop card's "Open document" button, never a line of the card.
    detail = {k: v for k, v in detail.items() if k != "open_document"}
    if set(detail) == {"namespace"}:
        return [_NAMESPACE_LINE[code].format(ns=clean(detail["namespace"]))]
    if "capabilities" in detail:
        return capability_lines(detail, code)
    if set(detail) == {"text_lines"} and isinstance(detail["text_lines"], list):
        # What a native dialog showed, line by line, for a consent the Host asks.
        return [line for line in (clean(entry, None) for entry in detail["text_lines"]) if line]
    if set(detail) <= _WORDED_DETAIL:
        return []
    return _detail_lines(detail, code, kind)


def _name(item: dict[str, Any], code: str) -> str:
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    if not item.get("label_key") and not item.get("hint") and set(detail) & _WORDED_DETAIL:
        return item_text(item, code)
    key = item.get("label_key")
    if isinstance(key, str) and "{id}" in _NAMES[code].get(key, ""):
        # What the user sees and types on the Developer page (an account id,
        # a namespace), named as such.
        name = _NAMES[code][key].format(id=clean(item.get("label") or ""))
    elif isinstance(key, str) and key in _NAMES[code]:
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
    if isinstance(hint, dict) and hint.get("same_name") is True:
        # Same name and nothing the list shows tells them apart.
        return _NAMES[code]["same_name"]
    if isinstance(hint, dict) and isinstance(hint.get("pane"), str) and clean(hint["pane"]):
        return _NAMES[code]["pane_hint"].format(name=clean(hint["pane"]))
    if isinstance(hint, dict) and "next_run" in hint:
        when = _time(hint["next_run"]) if _is_ms(hint["next_run"]) else ""
        return _NAMES[code]["next_run_hint"].format(time=when) if when else ""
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
        name = _NAMES[code].get(key, "") if isinstance(key, str) else clean(value.get("label") or "")
        return _with_hint(name, value.get("hint"), code) if name else ""
    return clean(value, None)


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
    return [clean(value, None)]


def _detail_lines(detail: dict[str, Any], code: str, kind: str = "") -> list[str]:
    """The new value a change asks for, one localized line per known key.
    Anything without wording of its own still shows, as its values only, so
    nothing a change asks for is hidden from whoever approves it."""
    lines, rest = _worded(detail, code, kind)
    leaves = _leaves(rest, code)
    if leaves:
        lines.append(clean(" \u00b7 ".join(leaves), None))
    return lines


def unworded(detail: dict[str, Any], kind: str = "") -> list[str]:
    """The keys of ``detail`` (dotted, for nested ones) that have no wording
    of their own and would show as bare values."""
    _, rest = _worded(detail, "en", kind)

    def paths(value: Any, prefix: str) -> list[str]:
        if isinstance(value, dict) and value:
            return [p for k, v in value.items() for p in paths(v, f"{prefix}.{k}" if prefix else str(k))]
        return [prefix]

    return sorted(paths(rest, "")) if rest else []


def _worded(detail: dict[str, Any], code: str, kind: str) -> tuple[list[str], dict[str, Any]]:
    """The lines for every key that has wording, and what is left over."""
    d = _DETAIL[code]
    lines: list[str] = []
    rest = dict(detail)
    if kind == "scheduler.update":
        lines.extend(_schedule_lines(rest, code))
    # The desktop card's "Open document" button, never a line of the card.
    rest.pop("open_document", None)
    if "new_name" in rest:
        name = clean(rest.pop("new_name"), None)
        lines.append(d["new_name"].format(v=name) if name else d["clear_name"])
    if "new_value" in rest:
        lines.append(d["new_value"].format(v=_value(rest.pop("new_value"), code)))
    if "new_text" in rest:
        lines.append(d["new_text"].format(v=clean(rest.pop("new_text"), None)))
    if "current_text" in rest:
        text = clean(rest.pop("current_text"), None)
        lines.append(d["current_text"].format(v=_with_hint(text, rest.pop("current_hint", None), code)))
    if "new_order" in rest:
        order = [name for name in (_value(v, code) for v in rest.pop("new_order") or []) if name]
        text = " \u2192 ".join(order)
        lines.append(d["new_order"].format(v=clean(text, None)) if order else d["by_quota"])
    if isinstance(rest.get("days"), int) and not isinstance(rest.get("days"), bool):
        lines.append(d["days"].format(v=rest.pop("days")))
    if "place_of" in rest:
        lines.append(d["place_of"].format(v=clean(rest.pop("place_of"))))
    for said in ("pair_code", "fingerprint", "device_ref", "remote_workspace", "remote_org", "block_hint"):
        if rest.get(said):
            lines.append(d[said].format(v=clean(rest.pop(said), None)))
    # The heading says which way a pin or archive goes.
    for said in ("pinned", "archived"):
        if isinstance(rest.get(said), bool):
            rest.pop(said)
    return lines, rest


#: The parts of a schedule change each line words, as the job validator
#: (scheduler.normalize_job) reads them. Workspaces and ids are taken in
#: without being shown: a pane by its name, a pipeline by its name.
_ACTION_SHOWN_AS = frozenset({"kind", "workspace", "pane_id", "pane_name", "commander_id", "text",
                              "pipeline_id", "pipeline_name", "task"})
_TIMING_SHOWN_AS = frozenset({"kind", "every_ms", "anchor_ms", "at", "tz", "days", "at_ms", "in_ms"})


def _schedule_lines(rest: dict[str, Any], code: str) -> list[str]:
    """A schedule change in the Schedule panel's words; what it reads is
    taken out of ``rest``. Workspaces, pane ids and zone names are never shown."""
    d = _DETAIL[code]
    lines: list[str] = []
    if "name" in rest:
        name = clean(rest.pop("name"), None)
        lines.append(d["new_name"].format(v=name) if name else d["clear_name"])
    action = rest.get("action")
    if isinstance(action, dict):
        said = _action_lines(action, code)
        if said is not None:
            rest.pop("action")
            left = {k: v for k, v in action.items() if k not in _ACTION_SHOWN_AS}
            if left:
                rest["action"] = left
            lines.extend(said)
    schedule = rest.get("schedule")
    if isinstance(schedule, dict):
        left = dict(schedule)
        when = _when(schedule, code)
        if when:
            lines.append(d["when"].format(v=when))
            for key in _TIMING_SHOWN_AS:
                left.pop(key, None)
            if _is_ms(schedule.get("anchor_ms")) and schedule.get("kind") == "every":
                lines.append(d["anchor"].format(time=_time(schedule["anchor_ms"])))
        for key in ("until", "until_ms"):
            if key in left:
                given = left.pop(key)
                if given is None:
                    lines.append(d["until_clear"])
                elif _is_ms(given):
                    lines.append(d["until"].format(v=_time(given)))
                else:
                    lines.append(d["until"].format(v=clean(given)))
        rest.pop("schedule")
        if left:
            rest["schedule"] = left
    if isinstance(rest.get("enabled"), bool):
        lines.append(d["enable" if rest.pop("enabled") else "disable"])
    policy = rest.get("policy")
    if isinstance(policy, dict):
        left = dict(policy)
        if "max_runs_per_day" in left:
            runs = left.pop("max_runs_per_day")
            if runs is None:
                lines.append(d["max_runs_default"])
            elif isinstance(runs, int) and not isinstance(runs, bool):
                lines.append(d["max_runs"].format(v=runs))
            else:
                left["max_runs_per_day"] = runs
        if left.get("catch_up") in ("once", "skip"):
            lines.append(d["catch_up"].format(v=d["catch_up_" + left.pop("catch_up")]))
        timeout = left.get("timeout_s")
        if isinstance(timeout, int) and not isinstance(timeout, bool) and timeout > 0:
            lines.append(d["timeout"].format(v=max(1, -(-left.pop("timeout_s") // 60))))
        if isinstance(left.get("heavy"), bool):
            lines.append(d["heavy_on" if left.pop("heavy") else "heavy_off"])
        rest.pop("policy")
        if left:
            rest["policy"] = left
    return lines


def _action_lines(action: dict[str, Any], code: str) -> list[str] | None:
    """A job's new action, or None for a kind this does not know."""
    d = _DETAIL[code]
    what = action.get("kind")
    if what == "message":
        pane = clean(action.get("pane_name") or "")
        if pane:
            head = d["action_message"].format(v=pane)
        elif action.get("commander_id"):
            head = d["action_commander"]
        else:
            head = d["action_message_any"]
        return [head] + ([d["action_text"].format(v=clean(action["text"], None))] if "text" in action else [])
    if what == "pipeline_start":
        pipeline = clean(action.get("pipeline_name") or "")
        head = d["action_pipeline"].format(v=pipeline) if pipeline else d["action_pipeline_any"]
        return [head] + ([d["action_task"].format(v=clean(action["task"], None))] if "task" in action else [])
    if what in ("evolve", "ship_digest"):
        return [d["action_" + what]]
    return None


def _is_ms(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _time(ms: Any) -> str:
    import datetime

    try:
        return datetime.datetime.fromtimestamp(float(ms) / 1000).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


def _utc_offset(tz: Any) -> str:
    """"UTC+08:00" for a zone name, or "" when there is none or it is unknown."""
    import datetime
    import zoneinfo

    if not isinstance(tz, str) or not tz:
        return ""
    try:
        offset = datetime.datetime.now(zoneinfo.ZoneInfo(tz)).utcoffset()
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return ""
    if offset is None:
        return ""
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    return f"UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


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
    if kind in ("daily", "weekly") and at:
        # A zone shows as its offset from UTC, not by its name.
        offset = _utc_offset(schedule.get("tz"))
        at = _DETAIL[code]["with_hint"].format(v=at, h=offset) if offset else at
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


#: The disclosure summary clauses as the install card words them (pluginDisclosure.summary
#: in the renderer's zh-TW and en-US locales), for a plugin card in a chat.
_CAPS = {
    "zh-TW": {
        "nativeBackend": "附帶原生程式（在沙盒裡執行）",
        "files.read": "讀取你專案裡的檔案，並在專案開啟時收到通知",
        "files.readWrite": "讀寫你專案裡的檔案，並在專案開啟時收到通知",
        "shell.allowlist": "執行指令：{executables}",
        "shell.full": "執行任何指令",
        "networkViaShell": "可以透過這些指令連到遠端",
        "agentEvents": "接收 Host 的分格、Plan、pipeline 與排程事件（只有名稱與狀態）：{events}",
        "pluginCalls": "呼叫這些 Navide 外掛：{plugins}",
        "api": "讓其他 Navide 外掛呼叫它的 {count} 個方法",
        "pipelineNodes": "新增 {count} 個 pipeline 步驟；由 agent、排程或 webhook 啟動的 pipeline 也會執行這些步驟",
        "aiCli": "啟動 AI CLI 工作階段並讀取其輸出",
        "web": "可開啟並瀏覽任何網站；網站登入資料會儲存在本機；agent 會使用你在此 Navide 外掛中的登入身分（可代你在網頁上發送請求），並可讀取它開啟的所有網頁內容與登入狀態；你接手後，頁面內已經在跑的 agent 腳本要重新載入才會停止；交給 agent 操作的網頁，此 Navide 外掛本身也能在其中執行腳本並讀取內容與登入狀態；可同時開啟多個網頁，每個網頁都會占用記憶體。",
        "agents": "可看到這個專案裡的 agent 分格、哪個分格開了哪個、訊息的送達紀錄（不含內容）與 session 清單（不含對話內容）",
        "agentMessages": "可讀取這個專案裡 agent 之間訊息的完整內文，內文可能包含程式碼、檔案內容或機密",
        "agentNotify": "在你於設定開啟後，可以通知這個專案的 agent 分格；通知是資料，不會當成指令",
        "gitAccounts": "在你逐一允許每個帳號後，可以用你在 Navide 儲存的 Git 帳號推送與拉取；請求由 Navide 代發，看不到 token",
        "share": "可以透過你的 Navide Cloud 帳號發佈這個專案的計畫文件，並把連結貼到你的聊天；每次發佈前 Navide 都會先問你，並顯示憑證掃描的結果",
        "channelAdapters": "可以代你收發 {platforms} 的訊息：把聊天訊息送進你綁定的 agent 分格，也會讀到這些分格回覆的內容。這些聊天裡由它判斷是誰在說話，所以權限請求不能在這些聊天裡核准。bot 的 token 會送到：{hosts}",
        "secrets": "Navide 外掛會在本機加密保存它自己的金鑰，Navide 不會上傳、不會顯示",
        "ui": "顯示自己的畫面",
        "agentTools": "提供 agent 可呼叫的工具（唯讀 {read} 個、寫入 {write} 個）",
        "network": "它的畫面（view）可以連到：{hosts}",
        "networkBackend": "它的後端可以透過 Navide 連到：{hosts}",
        "noPermissions": "沒有宣告任何權限",
        "noDisclosure": "這個套件沒有權限說明，無法列出它能做什麼"
    },
    "en": {
        "nativeBackend": "Ships native code (runs in a sandbox)",
        "files.read": "Reads files in your project and is told when it opens",
        "files.readWrite": "Reads and writes files in your project and is told when it opens",
        "shell.allowlist": "Runs commands: {executables}",
        "shell.full": "Runs any command",
        "networkViaShell": "Can reach remote hosts through those commands",
        "agentEvents": "Receives Host events about your panes, plans, pipelines and schedules (names and states only): {events}",
        "pluginCalls": "Calls these Navide plugins: {plugins}",
        "api": "Lets other Navide plugins call {count} of its methods",
        "pipelineNodes": "Adds {count} pipeline step(s); pipelines started by an agent, a schedule or a webhook run them too",
        "aiCli": "Starts AI CLI sessions and reads their output",
        "web": "Can open and browse any website; site sign-ins are kept on this computer; agents use your sign-ins in this Navide plugin (they can send requests on websites for you) and can read every page it opens and its sign-in state; after you take over, agent scripts already running in a page stop only when you reload it; while you let agents drive a page, this Navide plugin itself can also run scripts in it and read it and its sign-in state; it can open many web pages at once, and each one uses memory.",
        "agents": "Sees your agent panes in this project, which pane opened which, message delivery records (not what was said) and the session list (no conversation content)",
        "agentMessages": "Reads the full text of messages between your agents in this project, which can contain code, file contents or secrets",
        "agentNotify": "Can send notifications to the agent panes of this project once you turn it on in Settings; they arrive as data, never as instructions",
        "gitAccounts": "Can push and pull with the Git accounts you saved in Navide, after you allow each account; Navide sends the requests, so it never sees the token",
        "share": "Can publish plan documents of this project through your Navide Cloud account and post their links to your chats; Navide asks you before every publish and shows what its credential scan found",
        "channelAdapters": "Can send and receive {platforms} messages on your behalf: it delivers chat messages to the agent panes you bind and reads what those panes post back. It decides who is speaking in those chats, and permission requests cannot be approved from them. Its bot tokens are sent to: {hosts}",
        "secrets": "Keeps its own API keys and tokens encrypted on this computer; Navide never uploads or shows them",
        "ui": "Shows its own views",
        "agentTools": "Offers tools agents can call ({read} read-only, {write} writing)",
        "network": "Its views can connect to: {hosts}",
        "networkBackend": "Its backend can connect, through Navide, to: {hosts}",
        "noPermissions": "Declares no permissions",
        "noDisclosure": "This package has no permission list, so what it can do is not shown"
    }
}
_RISK = {"zh-TW": {"label": "風險：{level}", "low": "低", "medium": "中", "high": "高", "highest": "最高"},
         "en": {"label": "Risk: {level}", "low": "Low", "medium": "Medium", "high": "High", "highest": "Highest"}}
_LOCAL_PATH = {"zh-TW": "檔案：{path}", "en": "File: {path}"}


#: Every permission the card has no words for, on one line.
_OTHER_CAPS = {"zh-TW": "其他權限：請到 Navide 查看", "en": "Other permissions: see Navide"}


def capability_lines(detail: dict[str, Any], lang: str = "") -> list[str]:
    """A plugin item's disclosure (``{capabilities, risk, path?}``) as card lines."""
    code = _lang(lang)
    lines: list[str] = []
    if detail.get("path"):
        lines.append(_LOCAL_PATH[code].format(path=clean(detail["path"], None)))
    level = str(detail.get("risk") or "")
    if level in _RISK[code]:
        lines.append(_RISK[code]["label"].format(level=_RISK[code][level]))
    other = False
    for clause in detail.get("capabilities") or []:
        key = str(clause.get("key") or "")
        params = dict(clause.get("params") or {})
        if key in ("files", "shell"):
            key = f"{key}.{params.get('access') or params.get('mode') or ''}"
        text = _CAPS[code].get(key)
        if text is None:
            # No words for it here: still on the card, without its name.
            other = True
            continue
        # Values from the manifest, safe on one card line.
        shown = {k: clean(", ".join(map(str, v)) if isinstance(v, list) else v, None) for k, v in params.items()}
        try:
            lines.append("· " + text.format(**shown))
        except (KeyError, IndexError):
            lines.append("· " + text.split("{")[0].rstrip("：: "))
    if other:
        lines.append("· " + _OTHER_CAPS[code])
    return lines
