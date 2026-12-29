"""Quick menu: ``/prompts`` in a bound chat answers with buttons for the user's prompt
skills (Settings → Prompts), ``/skills`` with the CLI skills the bound pane's vendor can
be asked to run, and ``/mcp`` with MCP servers, read-only. ``/menu`` only points to them.

A button's callback data is ``nv2:<kind>:<token>``: kind ``p`` (prompt skill), ``s``
(skill) or ``g`` (go to a page); the token is a short random key into this table, so
neither a prompt id nor a skill name has to fit Telegram's 1-64 bytes, Discord's
1-100 chars or Slack's 2000. A token dies with its menu (``MENU_TTL_S``) and the
table is memory only: a backend restart expires every menu.

Lists are read when ``/menu`` is sent and checked again when a button is pressed,
so a prompt deleted or a skill taken away in between answers "gone".
"""

from __future__ import annotations

import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Callable

CALLBACK_PREFIX = "nv2:"
TOKEN_ALPHABET = "abcdefghijkmnopqrstuvwxyz23456789"
TOKEN_LENGTH = 8
MENU_TTL_S = 1800.0
MAX_MENUS = 200
# A menu's buttons stay pressable for its last few renders (a page edited away,
# or left on a message a failed edit replaced); older ones are dropped, so
# paging back and forth cannot pile tokens up for the menu's whole TTL.
MAX_RENDERS_PER_MENU = 3

_CALLBACK_RE = re.compile(rf"^nv2:([psgnm]):([{TOKEN_ALPHABET}]{{{TOKEN_LENGTH}}})$")
_MENTION_RE = re.compile(r"^(?:<[@!][^>]*>\s*)+")
_PICK_RE = re.compile(r"^/menu(?:@(\S+))?\s+(\d{1,3})$", re.IGNORECASE)
_MCP_PICK_RE = re.compile(r"^/mcp(?:@(\S+))?\s+(\d{1,3})$", re.IGNORECASE)
_SCOPED_PICK_RES = {
    "p": re.compile(r"^/prompts(?:@(\S+))?\s+(\d{1,3})$", re.IGNORECASE),
    "s": re.compile(r"^/skills(?:@(\S+))?\s+(\d{1,3})$", re.IGNORECASE),
}
# Tool names shown for one of Navide's MCP servers; the rest are counted.
MCP_TOOLS_SHOWN = 30
# A name typed after the vendor's skill prefix: anything else could split the command.
_SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")

# How a user runs a skill by name in each CLI, only where the vendor's own docs or
# binary say so; a vendor missing here gets no Skills group.
SKILL_INVOCATION: dict[str, str] = {
    # https://code.claude.com/docs/en/skills — "put its name at the start of your message": /deploy
    "claude": "/{name}",
    # https://learn.chatgpt.com/docs/build-skills — "run /skills or type $ to mention a skill"
    "codex": "${name}",
    # https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/create-skills —
    # "include the skill name in your prompt, preceded by a forward slash"
    "copilot": "/{name}",
    # https://qwenlm.github.io/qwen-code-docs/en/users/features/skills/ — "type it as a slash
    # command using the Skill's name: /<skill-name>"
    "qwen": "/{name}",
    # Kimi Code CLI's binary help text: "/skill:<name>" (moonshotai kimi-cli docs agree)
    "kimi": "/skill:{name}",
}


@dataclass(frozen=True)
class Layout:
    per_row: int
    rows: int  # item rows per page; the page row comes on top of these
    label_max: int


# Telegram documents no button count; Discord allows 5 buttons a row and 5 rows
# (40 components in all); Slack 25 elements an actions block, button text ~30
# shown of 75. Labels are kept short enough to show whole on every one.
LAYOUTS: dict[str, Layout] = {
    "telegram": Layout(per_row=2, rows=5, label_max=30),
    "discord": Layout(per_row=5, rows=4, label_max=30),
    "slack": Layout(per_row=5, rows=4, label_max=30),
}
DEFAULT_LAYOUT = Layout(per_row=2, rows=4, label_max=30)

STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "title": "⚡ 快捷選單 · 分格「{pane}」",
        "title_prompts": "💬 Prompt 技能 · 分格「{pane}」",
        "title_skills": "🧩 技能 · 分格「{pane}」",
        "title_mcp": "🔌 MCP · 分格「{pane}」",
        "mcp_cli_group": "🔌 {agent} 的 MCP server（{count} 個）：CLI 自己管理，Navide 看不到狀態與工具",
        "mcp_navide_group": "🧭 Navide 用（{count} 個）：這些 server 不會接到分格的 CLI",
        "mcp_empty": "沒有 MCP server：這個分格的 CLI 設定裡沒有，Navide 也沒有設定",
        "mcp_pick_hint": "回覆 /mcp <編號> 查看詳情",
        "bad_pick_mcp": "⚠️ 沒有這個編號，請重新傳 /mcp",
        "mcp_expired": "⚠️ 這個選單已過期，請重新傳 /mcp",
        "mcp_gone": "⚠️「{name}」已不存在，請重新傳 /mcp",
        "mcp_on": "啟用",
        "mcp_off": "停用",
        "mcp_valid": "設定可解讀",
        "mcp_invalid": "設定無法解讀",
        "mcp_status_connected": "已連線",
        "mcp_status_starting": "啟動中",
        "mcp_status_error": "錯誤",
        "mcp_status_disabled": "已停用",
        "mcp_timeout": "讀取逾時",
        "mcp_tool_count": "{count} 個工具",
        "mcp_source": "來源：{source}",
        "mcp_tools_title": "工具（{count} 個）：",
        "mcp_no_tools": "沒有工具",
        "mcp_more": "…還有 {count} 個",
        "mcp_cli_note": "CLI 自己管理，Navide 看不到狀態與工具",
        "mcp_navide_note": "Navide 用，不會接到分格的 CLI",
        "page": "第 {page}/{pages} 頁",
        "counts": "💬 Prompt 技能 {prompts} 個 · 🧩 技能 {skills} 個",
        "no_skill_syntax": "（這個分格的 CLI 沒有已查證的 skill 呼叫方式，不列出技能）",
        "prev": "◀ 上一頁",
        "next": "下一頁 ▶",
        "not_bound": "此聊天室尚未連接分格。連接方式：\n1. 在 Navide 想連的分格按「聊天」按鈕\n2. 選這個 bot，取得配對碼\n3. 把配對碼傳到這裡",
        "bound_pane_closed": "已綁到 {where}，分格目前未開。在 Navide 開啟它，或傳 /wake 接回原本的對話。",
        "no_buttons": "這個平台不支援按鈕，無法顯示快捷選單",
        "empty": "沒有可用的 prompt 或 skill；到 Navide 設定的「Prompt 技能」／「技能」新增",
        "empty_prompts": "沒有可用的 prompt；到 Navide 設定的「Prompt 技能」新增",
        "empty_skills": "這個分格的 CLI 沒有可用的 skill；到 Navide 設定的「技能」新增",
        "expired": "⚠️ 這個選單已過期，請重新傳 /prompts 或 /skills",
        "gone": "⚠️「{name}」已不存在或已停用，請重新傳 /prompts 或 /skills",
        "sent": "▶ 已送出：{name}",
        "pick_hint": "回覆 /menu <編號> 送出",
        "pick_hint_p": "回覆 /prompts <編號> 送出",
        "pick_hint_s": "回覆 /skills <編號> 送出",
        "menu_moved": "⚡ 快捷選單已拆成三個指令，請改用 /prompts、/skills、/mcp",
        "bad_pick": "⚠️ 沒有這個編號，請重新傳 /prompts 或 /skills",
        "send_failed": "⚠️ 無法顯示快捷選單：{error}",
        "shares_title": "🔗 有效的分享連結（最近 {count} 筆）",
        "shares_line": "{n}. {title} · {kind} · 開啟 {opens} 次 · 到期 {expires} · {short}",
        "shares_hint": "按「撤銷」或傳 /revoke <前 6 碼> 撤銷連結",
        "shares_untitled": "（無標題）",
        "shares_empty": "目前沒有有效的分享連結",
        "shares_failed": "⚠️ 無法處理分享連結：{error}",
        "shares_expired": "⚠️ 這個按鈕已過期，請重新傳 /shares",
        "revoke_button": "🗑 撤銷 {short}",
        "revoked": "✅ 已撤銷「{title}」（{short}）",
        "revoke_none": "找不到前幾碼為「{prefix}」的有效連結，沒有撤銷任何連結；傳 /shares 查看",
        "revoke_ambiguous": "有 {count} 筆有效連結的開頭是「{prefix}」，沒有撤銷任何連結；請多打幾碼",
        "revoke_usage": "用法：/revoke <連結代碼前 6 碼>；傳 /shares 查看代碼",
        "shares_hint_all": "在私訊傳 /revoke all 可以全部撤銷（會先確認）",
        "revoke_all_dm_only": "全部撤銷只能在私訊使用，請在私訊傳 /revoke all",
        "revoke_all_confirm": "要撤銷全部 {count} 個有效的分享連結嗎？撤銷後無法復原。",
        "revoke_all_button": "🗑 全部撤銷",
        "revoke_all_keep": "取消",
        "revoke_all_done": "✅ 已撤銷全部分享連結",
        "revoke_all_kept": "沒有撤銷任何連結",
        "share_created": "🔗 已建立分享連結 · {kind} · 到期 {expires} · {short}",
        "share_masked": "已遮罩 {count} 處",
        "share_opened": "👀「{title}」（{short}）被新的裝置開啟，累計開啟 {opens} 次",
        "plugins_head": "已安裝的第三方 Navide 外掛（{count}）：",
        "plugins_line": "• {id} {version} · {state}",
        "plugins_state_running": "運作中",
        "plugins_state_stopped": "已停止",
        "plugins_hint": "傳 /plugins stop <外掛 id> 立即停止一個，/plugins stop all 停止全部；重新啟用請在 Navide 視窗操作",
        "plugins_empty": "沒有安裝第三方 Navide 外掛",
        "plugins_stopped": "⏹ 已停止 {id}。要再用時，按下方「恢復」",
        "plugins_already_stopped": "{id} 原本就已停止",
        "plugins_stop_usage": "用法：/plugins stop <外掛 id>；傳 /plugins status 查看 id",
        "plugins_stop_none": "沒有叫 {id} 的第三方 Navide 外掛，沒有停止任何東西。傳 /plugins status 查看",
        "plugins_stop_failed": "⚠️ 無法停止 {id}：{error}",
        "plugins_unavailable": "⚠️ Navide 視窗目前無法回應，沒有停止任何東西",
        "plugins_stopped_all": "⏹ 已停止所有第三方 Navide 外掛（這次停止 {count} 個），並關閉第三方原生後端與 agent 工具。要恢復請在 Navide 視窗的設定按「全部恢復」",
        "plugins_auto_paused": "⚠️ Navide 外掛 {id} 行為異常：{reason}。它仍在執行；不是你預期的話，可以按下方「停用這個外掛」",
        "plugins_auto_paused_late": "⚠️ Navide 外掛 {id} 行為異常：{reason}。它仍在執行。",
        "plugins_rule_R1": "工具或能力呼叫過於頻繁",
        "plugins_rule_R2": "連到未宣告或被拒絕的網路主機",
        "account_needs_login": "🔑 剛切換到的 Claude 帳號「{account}」無法登入（Claude Code 的 token 更新被拒絕）。請在任一個 Claude 分格輸入 /login 重新登入一次，其他跟著目前帳號的分格會一起用上新的登入",
        "identity_cloud_needs_login": "🔑 Navide Cloud 需要重新登入：裝置同步、市集發佈與分享暫停；本機的 CLI 分格和聊天室 bot 不受影響。請按 Navide 標題列的帳號按鈕重新登入",
        "identity_marketplace_expiring": "⏳ Navide 市集的開發者權杖將在 {days} 天內到期，到期後發佈會暫停。重新登入 Navide Cloud 就會續期",
        "identity_marketplace_expired": "🔑 Navide 市集的開發者權杖已過期，發佈暫停。請重新登入 Navide Cloud（設定 › Navide 市集 › 開發者）",
        "identity_marketplace_needs_login": "🔑 Navide 市集不再接受這台電腦的開發者權杖，發佈暫停。請重新登入 Navide Cloud（設定 › Navide 市集 › 開發者）",
        "identity_cli_needs_login": "🔑 CLI 帳號「{name}」的登入已過期。請點該分格標籤上的「登入過期」重新登入；其他帳號的分格不受影響",
        "identity_cli_expiring": "⏳ CLI 帳號「{name}」的登入將在 {days} 天內到期。這是 Claude 登入的使用期限，到期後無法續期；請在到期前重新登入",
        "identity_relogin_button": "重新登入",
        "identity_relogin_started": "已在 Navide 視窗開啟重新登入，請在這台電腦的瀏覽器完成授權",
        "identity_relogin_no_window": "目前沒有開著的 Navide 視窗，無法開啟重新登入；請打開 Navide，到「設定 → 帳號」重新登入",
        "identity_relogin_no_account": "這個帳號已不在 Navide 裡，無法重新登入",
        "identity_bot_needs_login": "🔑 聊天室 bot「{name}」（{platform}）的 token 被拒絕，這個 bot 已停止收發。請到 Navide 設定 › 聊天室重新設定 token",
        "mcp_never_connected": "⚠️ 分格「{pane}」的 Navide 工具一直沒連上，Navide 自動重連 3 次都失敗。請按下方「重連」，或在該分格輸入 /mcp 重新連線",
        "mcp_disconnected": "⚠️ 分格「{pane}」的 Navide 工具連線斷了，Navide 自動重連 3 次都失敗。請按下方「重連」，或在該分格輸入 /mcp reconnect navide",
        "mcp_disconnected_late": "⚠️ 分格「{pane}」的 Navide 工具連線斷了，Navide 自動重連 3 次都失敗。輸入 /reconnect {pane} 重新連線",
        "pane_rescued": "🛟 分格「{pane}」停住了（{why}），已自動接回{missed}。",
        "switch_resumed_opener": "[Navide] 分格「{pane}」先前因額度用完停住；帳號已切換到 {account}，它已接回原本的對話並收到繼續的指示。",
        "pane_rescue_failed": "⚠️ 分格「{pane}」停住了（{why}），自動接回沒有成功。可以按下方「再試一次接回」，或「回收這個分格」。",
        "pane_rescue_backed_off": "⚠️ 分格「{pane}」30 分鐘內已自動接回 2 次又停住（{why}），先不再自動接回。可以按下方「再試一次接回」，或「回收這個分格」。",
        "pane_rescue_needs_user": "⚠️ 分格「{pane}」停住了（{why}），需要你處理。",
        "pane_rescue_suggest_close": "💤 分格「{pane}」的 CLI 已結束，工作看起來已完成。不需要的話可以按「回收這個分格」，要留著就按「接回」。",
        "pane_rescue_missed": "，並補交 {count} 則漏掉的訊息",
        "routing_fallback": "ℹ️ 分格「{pane}」的「{category}」改用備用的 {used}，因為 {skipped} 目前不能用",
        "mcp_endpoint_down": "⚠️ Navide 的工具服務沒有回應，自動重新啟動後仍未恢復，分格都還在執行。請按下方「重啟工具服務」；重啟後還是不行，請回收受影響的分格再重新開一個",
        "mcp_endpoint_down_late": "⚠️ Navide 的工具服務沒有回應，自動重新啟動後仍未恢復，分格都還在執行。輸入 /restart_tools 重新啟動；重啟後還是不行，請回收受影響的分格再重新開一個",
        "app_unresponsive": "⚠️ Navide 視窗已約 {minutes} 分鐘沒有回應，很可能是記憶體或 swap 用盡時被 macOS 暫停；後端、分格與 CLI 都還在執行。建議：1) 到這台 Mac 上，若有「系統的應用程式記憶體已用完」或「強制結束應用程式」（⌥⌘Esc）視窗，選 Navide 按「繼續」；2) 回收已交差的閒置分格、關掉用不到的瀏覽器分頁來釋放記憶體；3) 還是沒有反應，再結束並重新開啟 Navide（分格會保留 session，之後可以接回）",
        "resource_critical": "🚨 這台電腦的記憶體快用完了（危急）：可用 {available}／{total}，swap 已用 {swap}，負載 {load}。macOS 在這種情況下可能暫停 Navide 等程式。佔最多記憶體的分格：\n{panes}\n要釋放記憶體，可以按下方「回收閒置分格」（保留卡片與 session，之後點一下就能接回）。",
        "resource_reclaim_button": "回收閒置分格",
        "resource_reclaimed": "✅ 已回收 {count} 個閒置分格：{names}",
        "resource_reclaim_none": "目前沒有可以回收的閒置分格。",
        "chat_reclaim_skipped": "已略過 {count} 個：{reasons}",
        "resource_reclaim_unavailable": "這裡還不能回收分格，請到 Navide 手動回收已交差的分格。",
        "resource_reclaim_skipped": "略過 {count} 個：{reasons}",
        "reclaim_skip_scheduled": "{count} 個被排程使用",
        "reclaim_skip_background": "{count} 個背景還有程式在跑",
        "reclaim_skip_changed": "{count} 個剛開始工作",
        "reclaim_skip_separator": "、",
        "disk_low": "💽 磁碟空間不足：{path} 所在的磁碟只剩 {free}（共 {total}），低於提醒門檻 {threshold}。空間用完時，分格與程式可能無法寫檔或當掉。Navide 不會自動刪除任何檔案，請自行清理不需要的檔案。",
        "disk_low_growth": "暫存資料夾裡最近成長最多的資料夾：\n{folders}",
        "disk_recovered": "✅ 磁碟空間已恢復：{path} 所在的磁碟現在有 {free} 可用。",
        "resource_reclaim_failed": "⚠️ 這次沒有回收閒置分格，請稍後再按一次",
        "resource_reclaim_busy": "⏳ Navide 正在回收閒置分格，請稍後再按一次",
        "resource_reclaim_confirm": "現在關閉 {count} 個閒置的分格？",
        "resource_reclaim_confirm_one": "現在關閉 {count} 個閒置的分格？",
        "resource_reclaim_yes": "確定",
        "resource_reclaim_no": "取消",
        "resource_reclaim_cancelled": "已取消，沒有回收任何分格。",
        "app_unresponsive_reclaimable": "可以回收的分格：\n{panes}",
        "plugins_rule_R3": "連續失敗或反覆重啟",
        "plugins_rule_R4": "資源超過門檻",
        "plugins_rule_R5": "通知分格過於頻繁",
    },
    "en-US": {
        "title": "⚡ Quick menu · pane \"{pane}\"",
        "title_prompts": "💬 Prompts · pane \"{pane}\"",
        "title_skills": "🧩 Skills · pane \"{pane}\"",
        "title_mcp": "🔌 MCP · pane \"{pane}\"",
        "mcp_cli_group": "🔌 {agent}'s MCP servers ({count}): managed by the CLI itself; Navide cannot see their status or tools",
        "mcp_navide_group": "🧭 For Navide ({count}): these servers are not connected to the pane's CLI",
        "mcp_empty": "No MCP servers: none in this pane's CLI config, and none set up in Navide",
        "mcp_pick_hint": "Reply /mcp <number> for details",
        "bad_pick_mcp": "⚠️ No such number. Send /mcp again",
        "mcp_expired": "⚠️ This menu has expired. Send /mcp again",
        "mcp_gone": "⚠️ \"{name}\" no longer exists. Send /mcp again",
        "mcp_on": "on",
        "mcp_off": "off",
        "mcp_valid": "config readable",
        "mcp_invalid": "config not understood",
        "mcp_status_connected": "connected",
        "mcp_status_starting": "starting",
        "mcp_status_error": "error",
        "mcp_status_disabled": "disabled",
        "mcp_timeout": "timed out",
        "mcp_tool_count": "{count} tools",
        "mcp_source": "Source: {source}",
        "mcp_tools_title": "Tools ({count}):",
        "mcp_no_tools": "No tools",
        "mcp_more": "…and {count} more",
        "mcp_cli_note": "Managed by the CLI itself; Navide cannot see its status or tools",
        "mcp_navide_note": "For Navide; not connected to the pane's CLI",
        "page": "Page {page}/{pages}",
        "counts": "💬 Prompts {prompts} · 🧩 Skills {skills}",
        "no_skill_syntax": "(No verified way to run a skill in this pane's CLI, so Skills are not listed)",
        "prev": "◀ Previous",
        "next": "Next ▶",
        "not_bound": "This chat is not connected to a pane yet. To connect it:\n1. In Navide, click the chat button on the pane you want\n2. Pick this bot to get a pairing code\n3. Send the pairing code here",
        "bound_pane_closed": "This chat is linked to {where}, but that pane is not open. Open it in Navide, or send /wake to resume its conversation.",
        "no_buttons": "This platform has no buttons, so the quick menu cannot be shown",
        "empty": "No prompts or skills to offer. Add them under Prompts / Skills in Navide's settings",
        "empty_prompts": "No prompts to offer. Add them under Prompts in Navide's settings",
        "empty_skills": "This pane's CLI has no skills to offer. Add them under Skills in Navide's settings",
        "expired": "⚠️ This menu has expired. Send /prompts or /skills again",
        "gone": "⚠️ \"{name}\" no longer exists or is turned off. Send /prompts or /skills again",
        "sent": "▶ Sent: {name}",
        "pick_hint": "Reply /menu <number> to send one",
        "pick_hint_p": "Reply /prompts <number> to send one",
        "pick_hint_s": "Reply /skills <number> to send one",
        "menu_moved": "⚡ The quick menu is now three commands: use /prompts, /skills or /mcp",
        "bad_pick": "⚠️ No such number. Send /prompts or /skills again",
        "send_failed": "⚠️ The quick menu could not be shown: {error}",
        "shares_title": "🔗 Active share links (newest {count})",
        "shares_line": "{n}. {title} · {kind} · opened {opens}× · expires {expires} · {short}",
        "shares_hint": "Press Revoke, or send /revoke <first 6 characters>, to revoke a link",
        "shares_untitled": "(untitled)",
        "shares_empty": "No active share links",
        "shares_failed": "⚠️ Share links could not be handled: {error}",
        "shares_expired": "⚠️ This button has expired. Send /shares again",
        "revoke_button": "🗑 Revoke {short}",
        "revoked": "✅ Revoked \"{title}\" ({short})",
        "revoke_none": "No active link starts with \"{prefix}\", so nothing was revoked. Send /shares to see them",
        "revoke_ambiguous": "{count} active links start with \"{prefix}\", so nothing was revoked. Type more characters",
        "revoke_usage": "Usage: /revoke <first 6 characters of the link code>. Send /shares to see the codes",
        "shares_hint_all": "Send /revoke all in a direct message to revoke them all (you confirm first)",
        "revoke_all_dm_only": "Revoking all links only works in a direct message. Send /revoke all there",
        "revoke_all_confirm": "Revoke all {count} active share links? This can't be undone.",
        "revoke_all_button": "🗑 Revoke all",
        "revoke_all_keep": "Cancel",
        "revoke_all_done": "✅ Revoked all share links",
        "revoke_all_kept": "No links were revoked",
        "share_created": "🔗 Share link created · {kind} · expires {expires} · {short}",
        "share_masked": "{count} masked",
        "share_opened": "👀 \"{title}\" ({short}) was opened on a new device, {opens} opens in all",
        "plugins_head": "Installed third-party Navide plugins ({count}):",
        "plugins_line": "• {id} {version} · {state}",
        "plugins_state_running": "running",
        "plugins_state_stopped": "stopped",
        "plugins_hint": "Send /plugins stop <plugin id> to stop one at once, or /plugins stop all for all of them; enable them again in the Navide window",
        "plugins_empty": "No third-party Navide plugins are installed",
        "plugins_stopped": "⏹ Stopped {id}. To use it again, press Resume below",
        "plugins_already_stopped": "{id} was already stopped",
        "plugins_stop_usage": "Usage: /plugins stop <plugin id>. Send /plugins status to see the ids",
        "plugins_stop_none": "No third-party Navide plugin is called {id}, so nothing was stopped. Send /plugins status to see them",
        "plugins_stop_failed": "⚠️ {id} could not be stopped: {error}",
        "plugins_unavailable": "⚠️ The Navide window is not answering right now, so nothing was stopped",
        "plugins_stopped_all": "⏹ Stopped every third-party Navide plugin ({count} stopped now) and turned off third-party native backends and agent tools. Resume them with \"Resume all\" in the Navide window's Settings",
        "plugins_auto_paused": "⚠️ The Navide plugin {id} is acting unusually: {reason}. It is still running; if this is not what you expect, press \"Disable this plugin\" below",
        "plugins_auto_paused_late": "⚠️ The Navide plugin {id} is acting unusually: {reason}. It is still running.",
        "plugins_rule_R1": "too many tool or capability calls",
        "plugins_rule_R2": "it reached an undeclared or refused network host",
        "account_needs_login": "🔑 The Claude account \"{account}\" you just switched to cannot sign in (Claude Code's token refresh was rejected). Run /login once in any Claude pane; the other panes on the current account pick up the new login",
        "identity_cloud_needs_login": "🔑 Navide Cloud needs you to sign in again: device sync, Marketplace publishing and sharing are paused; your local CLI panes and chat bots are not affected. Use the account button in Navide's title bar to sign in again",
        "identity_marketplace_expiring": "⏳ Your Navide Marketplace developer token expires within {days} days; publishing pauses when it does. Signing in to Navide Cloud again renews it",
        "identity_marketplace_expired": "🔑 Your Navide Marketplace developer token has expired and publishing is paused. Sign in to Navide Cloud again (Settings › Navide Marketplace › Developer)",
        "identity_marketplace_needs_login": "🔑 The Navide Marketplace no longer accepts this computer's developer token and publishing is paused. Sign in to Navide Cloud again (Settings › Navide Marketplace › Developer)",
        "identity_cli_needs_login": "🔑 The sign-in of CLI account \"{name}\" has expired. Click \"Login expired\" on that pane's tab to sign in again; panes on other accounts are not affected",
        "identity_cli_expiring": "⏳ The sign-in of CLI account \"{name}\" ends within {days} days. Claude sign-ins have a fixed lifetime and cannot be renewed past it; sign in again before then",
        "identity_relogin_button": "Sign in again",
        "identity_relogin_started": "Sign-in opened in the Navide window; finish it in the browser on that computer",
        "identity_relogin_no_window": "No Navide window is open to start the sign-in; open Navide and sign in again under Settings → Accounts",
        "identity_relogin_no_account": "This account is no longer in Navide, so it can't be signed in again",
        "identity_bot_needs_login": "🔑 The token of chat bot \"{name}\" ({platform}) was refused, so this bot stopped sending and receiving. Set its token again in Navide Settings › Chat channels",
        "mcp_never_connected": "⚠️ Pane \"{pane}\" never connected to the Navide tools, and Navide's 3 automatic reconnects all failed. Press Reconnect below, or run /mcp in that pane",
        "mcp_disconnected": "⚠️ Pane \"{pane}\" lost its connection to the Navide tools, and Navide's 3 automatic reconnects all failed. Press Reconnect below, or run /mcp reconnect navide in that pane",
        "mcp_disconnected_late": "⚠️ Pane \"{pane}\" lost its connection to the Navide tools, and Navide's 3 automatic reconnects all failed. Send /reconnect {pane} to reconnect it",
        "pane_rescued": "🛟 Pane \"{pane}\" had stopped ({why}) and was brought back{missed}.",
        "switch_resumed_opener": "[Navide] Pane \"{pane}\" had stopped at its usage limit. The account is now {account}; the pane is back on its conversation and was told to carry on.",
        "pane_rescue_failed": "⚠️ Pane \"{pane}\" has stopped ({why}) and could not be brought back automatically. Press \"Try again\" below, or \"Reclaim this pane\".",
        "pane_rescue_backed_off": "⚠️ Pane \"{pane}\" was brought back automatically 2 times within 30 minutes and stopped again ({why}), so it will not be brought back automatically for now. Press \"Try again\" below, or \"Reclaim this pane\".",
        "pane_rescue_needs_user": "⚠️ Pane \"{pane}\" has stopped ({why}) and needs you.",
        "pane_rescue_suggest_close": "💤 Pane \"{pane}\" has ended and its work looks finished. Press \"Reclaim this pane\" if you no longer need it, or \"Bring back\" to keep it.",
        "pane_rescue_missed": ", with {count} missed messages handed to it",
        "routing_fallback": "ℹ️ Pane \"{pane}\" ({category}) opened on the backup {used} because {skipped} could not be used",
        "mcp_endpoint_down": "⚠️ Navide's tool service is not answering, and an automatic restart did not bring it back. Your panes are still running. Press \"Restart tool service\" below; if it still fails after that, reclaim the affected pane and open a new one",
        "mcp_endpoint_down_late": "⚠️ Navide's tool service is not answering, and an automatic restart did not bring it back. Your panes are still running. Send /restart_tools to restart it; if it still fails after that, reclaim the affected pane and open a new one",
        "app_unresponsive": "⚠️ The Navide window has not responded for about {minutes} min. macOS most likely suspended it when memory or swap ran out; the backend, panes and CLIs are still running. Try: 1) on this Mac, if a \"Your system has run out of application memory\" or Force Quit (⌥⌘Esc) window is open, select Navide and press Resume; 2) free memory by reclaiming idle panes that are done and closing browser tabs you do not need; 3) if it still does not respond, quit and reopen Navide (panes keep their sessions and can be resumed)",
        "resource_critical": "🚨 This computer is almost out of memory (critical): {available} of {total} available, {swap} of swap used, load {load}. In this state macOS may suspend apps such as Navide. The panes using the most memory:\n{panes}\nTo free memory, press \"Reclaim idle panes\" below (their cards and sessions are kept; one click resumes them).",
        "resource_reclaim_button": "Reclaim idle panes",
        "resource_reclaimed": "✅ Reclaimed {count} idle panes: {names}",
        "resource_reclaim_none": "There are no idle panes to reclaim right now.",
        "chat_reclaim_skipped": "Skipped {count}: {reasons}",
        "resource_reclaim_unavailable": "Panes cannot be reclaimed from here yet. Reclaim the panes that are done in Navide.",
        "resource_reclaim_skipped": "Skipped {count}: {reasons}",
        "reclaim_skip_scheduled": "{count} used by a schedule",
        "reclaim_skip_background": "{count} still running something",
        "reclaim_skip_changed": "{count} just started working",
        "reclaim_skip_separator": ", ",
        "disk_low": "💽 Low disk space: the disk holding {path} has only {free} free (of {total}), below your alert level of {threshold}. When it fills up, panes and apps may fail to save files or crash. Navide does not delete anything; please clear out files you no longer need.",
        "disk_low_growth": "Folders in the temp folder that grew the most recently:\n{folders}",
        "disk_recovered": "✅ Disk space is back: the disk holding {path} now has {free} free.",
        "resource_reclaim_failed": "⚠️ The idle panes were not reclaimed this time; press it again in a moment",
        "resource_reclaim_busy": "⏳ Navide is already reclaiming idle panes; press it again in a moment",
        "resource_reclaim_confirm": "Close {count} idle panes now?",
        "resource_reclaim_confirm_one": "Close {count} idle pane now?",
        "resource_reclaim_yes": "OK",
        "resource_reclaim_no": "Cancel",
        "resource_reclaim_cancelled": "Cancelled. No pane was reclaimed.",
        "app_unresponsive_reclaimable": "Panes you can reclaim:\n{panes}",
        "plugins_rule_R3": "it failed again and again, or kept restarting",
        "plugins_rule_R4": "it used more resources than its threshold",
        "plugins_rule_R5": "it notified agent panes too often",
    },
    "ja-JP": {
        "title": "⚡ クイックメニュー · pane「{pane}」",
        "title_prompts": "💬 プロンプト · pane「{pane}」",
        "title_skills": "🧩 スキル · pane「{pane}」",
        "title_mcp": "🔌 MCP · pane「{pane}」",
        "mcp_cli_group": "🔌 {agent} の MCP server（{count} 件）：CLI 自身が管理しているため、Navide からは状態もツールも見えません",
        "mcp_navide_group": "🧭 Navide 用（{count} 件）：これらの server は pane の CLI には接続されません",
        "mcp_empty": "MCP server がありません。この pane の CLI の設定にも、Navide にもありません",
        "mcp_pick_hint": "詳細は /mcp <番号> と返信してください",
        "bad_pick_mcp": "⚠️ その番号はありません。もう一度 /mcp を送ってください",
        "mcp_expired": "⚠️ このメニューは期限切れです。もう一度 /mcp を送ってください",
        "mcp_gone": "⚠️「{name}」はもう存在しません。もう一度 /mcp を送ってください",
        "mcp_on": "有効",
        "mcp_off": "無効",
        "mcp_valid": "設定は読み取り可能",
        "mcp_invalid": "設定を読み取れません",
        "mcp_status_connected": "接続済み",
        "mcp_status_starting": "起動中",
        "mcp_status_error": "エラー",
        "mcp_status_disabled": "無効",
        "mcp_timeout": "読み取りタイムアウト",
        "mcp_tool_count": "ツール {count} 件",
        "mcp_source": "設定元：{source}",
        "mcp_tools_title": "ツール（{count} 件）：",
        "mcp_no_tools": "ツールはありません",
        "mcp_more": "…ほか {count} 件",
        "mcp_cli_note": "CLI 自身が管理しているため、Navide からは状態もツールも見えません",
        "mcp_navide_note": "Navide 用。pane の CLI には接続されません",
        "page": "{page}/{pages} ページ",
        "counts": "💬 プロンプト {prompts} 件 · 🧩 スキル {skills} 件",
        "no_skill_syntax": "（この pane の CLI には確認済みの skill 呼び出し方法がないため、スキルは表示しません）",
        "prev": "◀ 前へ",
        "next": "次へ ▶",
        "not_bound": "このチャットはまだ pane に接続されていません。接続方法：\n1. Navide で接続したい pane のチャットボタンを押す\n2. この bot を選んでペアリングコードを受け取る\n3. ペアリングコードをここに送る",
        "bound_pane_closed": "このチャットは {where} に接続されていますが、その pane は開いていません。Navide で開くか、/wake を送って元の会話を再開してください。",
        "no_buttons": "このプラットフォームはボタンに対応していないため、クイックメニューを表示できません",
        "empty": "使える prompt も skill もありません。Navide の設定の「プロンプト」／「スキル」で追加してください",
        "empty_prompts": "使える prompt がありません。Navide の設定の「プロンプト」で追加してください",
        "empty_skills": "この pane の CLI で使える skill がありません。Navide の設定の「スキル」で追加してください",
        "expired": "⚠️ このメニューは期限切れです。もう一度 /prompts か /skills を送ってください",
        "gone": "⚠️「{name}」は存在しないか無効になっています。もう一度 /prompts か /skills を送ってください",
        "sent": "▶ 送信しました：{name}",
        "pick_hint": "送るには /menu <番号> と返信してください",
        "pick_hint_p": "送るには /prompts <番号> と返信してください",
        "pick_hint_s": "送るには /skills <番号> と返信してください",
        "menu_moved": "⚡ クイックメニューは 3 つのコマンドに分かれました。/prompts、/skills、/mcp を使ってください",
        "bad_pick": "⚠️ その番号はありません。もう一度 /prompts か /skills を送ってください",
        "send_failed": "⚠️ クイックメニューを表示できませんでした：{error}",
        "shares_title": "🔗 有効な共有リンク（最新 {count} 件）",
        "shares_line": "{n}. {title} · {kind} · 開封 {opens} 回 · 期限 {expires} · {short}",
        "shares_hint": "「取り消し」を押すか、/revoke <先頭 6 文字> を送るとリンクを取り消せます",
        "shares_untitled": "（タイトルなし）",
        "shares_empty": "有効な共有リンクはありません",
        "shares_failed": "⚠️ 共有リンクを処理できませんでした：{error}",
        "shares_expired": "⚠️ このボタンは期限切れです。もう一度 /shares を送ってください",
        "revoke_button": "🗑 取り消し {short}",
        "revoked": "✅「{title}」（{short}）を取り消しました",
        "revoke_none": "「{prefix}」で始まる有効なリンクがないため、何も取り消していません。/shares で確認してください",
        "revoke_ambiguous": "「{prefix}」で始まる有効なリンクが {count} 件あるため、何も取り消していません。もう少し長く入力してください",
        "revoke_usage": "使い方：/revoke <リンクコードの先頭 6 文字>。/shares でコードを確認できます",
        "shares_hint_all": "ダイレクトメッセージで /revoke all を送るとすべて取り消せます（先に確認します）",
        "revoke_all_dm_only": "すべての取り消しはダイレクトメッセージでのみ使えます。ダイレクトメッセージで /revoke all を送ってください",
        "revoke_all_confirm": "有効な共有リンク {count} 件をすべて取り消しますか？元に戻せません。",
        "revoke_all_button": "🗑 すべて取り消し",
        "revoke_all_keep": "キャンセル",
        "revoke_all_done": "✅ 共有リンクをすべて取り消しました",
        "revoke_all_kept": "リンクは取り消していません",
        "share_created": "🔗 共有リンクを作成しました · {kind} · 期限 {expires} · {short}",
        "share_masked": "{count} 件をマスク",
        "share_opened": "👀「{title}」（{short}）が新しいデバイスで開かれました。累計 {opens} 回",
        "plugins_head": "インストール済みのサードパーティ Navide プラグイン（{count}）：",
        "plugins_line": "• {id} {version} · {state}",
        "plugins_state_running": "実行中",
        "plugins_state_stopped": "停止中",
        "plugins_hint": "/plugins stop <プラグイン id> ですぐに 1 つ、/plugins stop all ですべて停止できます。再び有効にするのは Navide のウィンドウで行います",
        "plugins_empty": "サードパーティの Navide プラグインはインストールされていません",
        "plugins_stopped": "⏹ {id} を停止しました。また使うときは、下の「再開」を押してください",
        "plugins_already_stopped": "{id} はすでに停止しています",
        "plugins_stop_usage": "使い方：/plugins stop <プラグイン id>。/plugins status で id を確認できます",
        "plugins_stop_none": "{id} というサードパーティ Navide プラグインはないため、何も停止していません。/plugins status で確認できます",
        "plugins_stop_failed": "⚠️ {id} を停止できませんでした：{error}",
        "plugins_unavailable": "⚠️ Navide のウィンドウが応答していないため、何も停止していません",
        "plugins_stopped_all": "⏹ サードパーティの Navide プラグインをすべて停止しました（今回 {count} 個）。サードパーティのネイティブバックエンドとエージェントツールもオフにしました。再開は Navide のウィンドウの設定で「すべて再開」を押します",
        "plugins_auto_paused": "⚠️ Navide プラグイン {id} の動きがいつもと違います：{reason}。動作は続いています。想定外なら、下の「このプラグインを無効にする」を押してください",
        "plugins_auto_paused_late": "⚠️ Navide プラグイン {id} の動きがいつもと違います：{reason}。動作は続いています。",
        "plugins_rule_R1": "ツールや機能の呼び出しが多すぎます",
        "plugins_rule_R2": "未宣言または拒否されたネットワークホストに接続しました",
        "account_needs_login": "🔑 切り替えた Claude アカウント「{account}」にログインできません（Claude Code のトークン更新が拒否されました）。どれか 1 つの Claude ペインで /login を一度実行してください。現在のアカウントで動く他のペインも新しいログインを使います",
        "identity_cloud_needs_login": "🔑 Navide Cloud に再ログインが必要です。デバイス同期、マーケットプレイスへの公開、共有は一時停止中です。ローカルの CLI ペインとチャット bot には影響しません。Navide のタイトルバーのアカウントボタンから再ログインしてください",
        "identity_marketplace_expiring": "⏳ Navide マーケットプレイスの開発者トークンは {days} 日以内に期限切れになり、切れると公開が止まります。Navide Cloud に再ログインすると更新されます",
        "identity_marketplace_expired": "🔑 Navide マーケットプレイスの開発者トークンの期限が切れ、公開が止まっています。Navide Cloud に再ログインしてください（設定 › Navide マーケットプレイス › 開発者）",
        "identity_marketplace_needs_login": "🔑 Navide マーケットプレイスがこのコンピューターの開発者トークンを受け付けなくなり、公開が止まっています。Navide Cloud に再ログインしてください（設定 › Navide マーケットプレイス › 開発者）",
        "identity_cli_needs_login": "🔑 CLI アカウント「{name}」のログインの期限が切れました。そのペインのタブにある「ログイン期限切れ」をクリックして再ログインしてください。他のアカウントのペインには影響しません",
        "identity_cli_expiring": "⏳ CLI アカウント「{name}」のログインは {days} 日以内に期限切れになります。Claude のログインには有効期間があり、それを過ぎると更新できません。期限前に再ログインしてください",
        "identity_relogin_button": "再ログイン",
        "identity_relogin_started": "Navide のウィンドウで再ログインを開きました。そのコンピューターのブラウザで認証を完了してください",
        "identity_relogin_no_window": "再ログインを開ける Navide のウィンドウがありません。Navide を開き、「設定 → アカウント」から再ログインしてください",
        "identity_relogin_no_account": "このアカウントはもう Navide にないため、再ログインできません",
        "identity_bot_needs_login": "🔑 チャット bot「{name}」（{platform}）のトークンが拒否され、この bot は送受信を止めました。Navide の設定 › チャットでトークンを設定し直してください",
        "mcp_never_connected": "⚠️ ペイン「{pane}」は Navide ツールに一度も接続できず、Navide による自動再接続も 3 回とも失敗しました。下の「再接続」を押すか、そのペインで /mcp を実行してください",
        "mcp_disconnected": "⚠️ ペイン「{pane}」と Navide ツールの接続が切れ、Navide による自動再接続も 3 回とも失敗しました。下の「再接続」を押すか、そのペインで /mcp reconnect navide を実行してください",
        "mcp_disconnected_late": "⚠️ ペイン「{pane}」と Navide ツールの接続が切れ、Navide による自動再接続も 3 回とも失敗しました。/reconnect {pane} と送ると再接続します",
        "pane_rescued": "🛟 ペイン「{pane}」が止まっていたため（{why}）、自動で復帰しました{missed}。",
        "switch_resumed_opener": "[Navide] ペイン「{pane}」は利用上限で止まっていました。アカウントは {account} に切り替わり、元の会話を再開して、続けるよう指示を受け取りました。",
        "pane_rescue_failed": "⚠️ ペイン「{pane}」が止まっています（{why}）。自動復帰できませんでした。下の「もう一度復帰」か「このペインを回収」を押してください。",
        "pane_rescue_backed_off": "⚠️ ペイン「{pane}」は30分以内に2回自動復帰しましたが、また止まりました（{why}）。いったん自動復帰を止めます。下の「もう一度復帰」か「このペインを回収」を押してください。",
        "pane_rescue_needs_user": "⚠️ ペイン「{pane}」が止まっています（{why}）。対応が必要です。",
        "pane_rescue_suggest_close": "💤 ペイン「{pane}」の CLI は終了し、作業は完了しているようです。不要なら「このペインを回収」、残すなら「復帰」を押してください。",
        "pane_rescue_missed": "。届かなかったメッセージ {count} 件も渡しました",
        "routing_fallback": "ℹ️ ペイン「{pane}」（{category}）は {skipped} が使えないため、予備の {used} で開きました",
        "mcp_endpoint_down": "⚠️ Navide のツールサービスが応答せず、自動再起動でも復旧しませんでした。ペインは動作したままです。下の「ツールサービスを再起動」を押してください。それでも直らなければ、影響を受けたペインを回収して新しく開き直してください",
        "mcp_endpoint_down_late": "⚠️ Navide のツールサービスが応答せず、自動再起動でも復旧しませんでした。ペインは動作したままです。/restart_tools と送ると再起動します。それでも直らなければ、影響を受けたペインを回収して新しく開き直してください",
        "app_unresponsive": "⚠️ Navide のウィンドウが約 {minutes} 分間応答していません。メモリまたはスワップが尽きて macOS に一時停止された可能性が高いです。バックエンド、ペイン、CLI は動作したままです。対処：1) この Mac で「アプリケーションメモリが不足しています」または「強制終了」（⌥⌘Esc）ウィンドウが出ていれば、Navide を選んで「再開」を押す　2) 作業が終わったアイドルのペインを回収し、不要なブラウザタブを閉じてメモリを空ける　3) それでも応答しなければ Navide を終了して開き直す（ペインはセッションを保ち、あとで再開できます）",
        "resource_critical": "🚨 このコンピュータのメモリがほぼ尽きています（危険）：空き {available}／{total}、スワップ使用 {swap}、負荷 {load}。この状態では macOS が Navide などのアプリを一時停止することがあります。メモリを多く使っているペイン：\n{panes}\nメモリを空けるには下の「アイドルのペインを回収」を押してください（カードとセッションは残り、クリックひとつで再開できます）。",
        "resource_reclaim_button": "アイドルのペインを回収",
        "resource_reclaimed": "✅ アイドルのペインを {count} 個回収しました：{names}",
        "resource_reclaim_none": "いま回収できるアイドルのペインはありません。",
        "chat_reclaim_skipped": "{count} 個はスキップしました：{reasons}",
        "resource_reclaim_unavailable": "ここからはまだペインを回収できません。Navide で作業が終わったペインを回収してください。",
        "resource_reclaim_skipped": "{count} 個はスキップ：{reasons}",
        "reclaim_skip_scheduled": "スケジュールで使う {count} 個",
        "reclaim_skip_background": "まだ処理を実行中の {count} 個",
        "reclaim_skip_changed": "作業を始めたばかりの {count} 個",
        "reclaim_skip_separator": "、",
        "disk_low": "💽 ディスクの空き容量が不足しています：{path} のあるディスクの空きは {free}（全体 {total}）で、通知の基準 {threshold} を下回っています。空きがなくなると、ペインやアプリがファイルを保存できなくなったり停止したりすることがあります。Navide はファイルを削除しません。不要なファイルを整理してください。",
        "disk_low_growth": "一時フォルダ内で最近いちばん増えたフォルダ：\n{folders}",
        "disk_recovered": "✅ ディスクの空き容量が回復しました：{path} のあるディスクの空きは {free} です。",
        "resource_reclaim_failed": "⚠️ 今回はアイドルのペインを回収できませんでした。少ししてからもう一度押してください",
        "resource_reclaim_busy": "⏳ Navide がアイドルのペインを回収中です。少ししてからもう一度押してください",
        "resource_reclaim_confirm": "アイドルのペイン {count} 個を今すぐ閉じますか？",
        "resource_reclaim_confirm_one": "アイドルのペイン {count} 個を今すぐ閉じますか？",
        "resource_reclaim_yes": "はい",
        "resource_reclaim_no": "キャンセル",
        "resource_reclaim_cancelled": "キャンセルしました。ペインは回収していません。",
        "app_unresponsive_reclaimable": "回収できるペイン：\n{panes}",
        "plugins_rule_R3": "失敗や再起動を繰り返しました",
        "plugins_rule_R4": "リソースがしきい値を超えました",
        "plugins_rule_R5": "エージェントへの通知が多すぎます",
    },
    "zh-CN": {
        "title": "⚡ 快捷菜单 · 分格“{pane}”",
        "title_prompts": "💬 Prompt 技能 · 分格“{pane}”",
        "title_skills": "🧩 技能 · 分格“{pane}”",
        "title_mcp": "🔌 MCP · 分格“{pane}”",
        "mcp_cli_group": "🔌 {agent} 的 MCP server（{count} 个）：由 CLI 自己管理，Navide 看不到状态与工具",
        "mcp_navide_group": "🧭 Navide 用（{count} 个）：这些 server 不会接到分格的 CLI",
        "mcp_empty": "没有 MCP server：这个分格的 CLI 设置里没有，Navide 也没有设置",
        "mcp_pick_hint": "回复 /mcp <编号> 查看详情",
        "bad_pick_mcp": "⚠️ 没有这个编号，请重新发送 /mcp",
        "mcp_expired": "⚠️ 这个菜单已过期，请重新发送 /mcp",
        "mcp_gone": "⚠️“{name}”已不存在，请重新发送 /mcp",
        "mcp_on": "启用",
        "mcp_off": "停用",
        "mcp_valid": "设置可解读",
        "mcp_invalid": "设置无法解读",
        "mcp_status_connected": "已连接",
        "mcp_status_starting": "启动中",
        "mcp_status_error": "错误",
        "mcp_status_disabled": "已停用",
        "mcp_timeout": "读取超时",
        "mcp_tool_count": "{count} 个工具",
        "mcp_source": "来源：{source}",
        "mcp_tools_title": "工具（{count} 个）：",
        "mcp_no_tools": "没有工具",
        "mcp_more": "…还有 {count} 个",
        "mcp_cli_note": "由 CLI 自己管理，Navide 看不到状态与工具",
        "mcp_navide_note": "Navide 用，不会接到分格的 CLI",
        "page": "第 {page}/{pages} 页",
        "counts": "💬 Prompt 技能 {prompts} 个 · 🧩 技能 {skills} 个",
        "no_skill_syntax": "（这个分格的 CLI 没有已查证的 skill 调用方式，不列出技能）",
        "prev": "◀ 上一页",
        "next": "下一页 ▶",
        "not_bound": "此聊天室尚未连接分格。连接方式：\n1. 在 Navide 里想连接的分格上点「聊天」按钮\n2. 选择这个 bot，获取配对码\n3. 把配对码发到这里",
        "bound_pane_closed": "已绑定到 {where}，分格目前未打开。在 Navide 里打开它，或发送 /wake 接回原来的对话。",
        "no_buttons": "这个平台不支持按钮，无法显示快捷菜单",
        "empty": "没有可用的 prompt 或 skill；到 Navide 设置的“Prompt 技能”／“技能”新增",
        "empty_prompts": "没有可用的 prompt；到 Navide 设置的“Prompt 技能”新增",
        "empty_skills": "这个分格的 CLI 没有可用的 skill；到 Navide 设置的“技能”新增",
        "expired": "⚠️ 这个菜单已过期，请重新发送 /prompts 或 /skills",
        "gone": "⚠️“{name}”已不存在或已停用，请重新发送 /prompts 或 /skills",
        "sent": "▶ 已发送：{name}",
        "pick_hint": "回复 /menu <编号> 发送",
        "pick_hint_p": "回复 /prompts <编号> 发送",
        "pick_hint_s": "回复 /skills <编号> 发送",
        "menu_moved": "⚡ 快捷菜单已拆成三个指令，请改用 /prompts、/skills、/mcp",
        "bad_pick": "⚠️ 没有这个编号，请重新发送 /prompts 或 /skills",
        "send_failed": "⚠️ 无法显示快捷菜单：{error}",
        "shares_title": "🔗 有效的分享链接（最近 {count} 条）",
        "shares_line": "{n}. {title} · {kind} · 打开 {opens} 次 · 到期 {expires} · {short}",
        "shares_hint": "按“撤销”或发送 /revoke <前 6 位> 撤销链接",
        "shares_untitled": "（无标题）",
        "shares_empty": "目前没有有效的分享链接",
        "shares_failed": "⚠️ 无法处理分享链接：{error}",
        "shares_expired": "⚠️ 这个按钮已过期，请重新发送 /shares",
        "revoke_button": "🗑 撤销 {short}",
        "revoked": "✅ 已撤销“{title}”（{short}）",
        "revoke_none": "找不到开头为“{prefix}”的有效链接，没有撤销任何链接；发送 /shares 查看",
        "revoke_ambiguous": "有 {count} 条有效链接的开头是“{prefix}”，没有撤销任何链接；请多输入几位",
        "revoke_usage": "用法：/revoke <链接代码前 6 位>；发送 /shares 查看代码",
        "shares_hint_all": "在私信发送 /revoke all 可以全部撤销（会先确认）",
        "revoke_all_dm_only": "全部撤销只能在私信使用，请在私信发送 /revoke all",
        "revoke_all_confirm": "要撤销全部 {count} 个有效的分享链接吗？撤销后无法恢复。",
        "revoke_all_button": "🗑 全部撤销",
        "revoke_all_keep": "取消",
        "revoke_all_done": "✅ 已撤销全部分享链接",
        "revoke_all_kept": "没有撤销任何链接",
        "share_created": "🔗 已创建分享链接 · {kind} · 到期 {expires} · {short}",
        "share_masked": "已遮蔽 {count} 处",
        "share_opened": "👀“{title}”（{short}）被新的设备打开，累计打开 {opens} 次",
        "plugins_head": "已安装的第三方 Navide 插件（{count}）：",
        "plugins_line": "• {id} {version} · {state}",
        "plugins_state_running": "运行中",
        "plugins_state_stopped": "已停止",
        "plugins_hint": "发送 /plugins stop <插件 id> 立即停止一个，/plugins stop all 停止全部；重新启用请在 Navide 窗口操作",
        "plugins_empty": "没有安装第三方 Navide 插件",
        "plugins_stopped": "⏹ 已停止 {id}。要再用时，点下方“恢复”",
        "plugins_already_stopped": "{id} 原本就已停止",
        "plugins_stop_usage": "用法：/plugins stop <插件 id>；发送 /plugins status 查看 id",
        "plugins_stop_none": "没有叫 {id} 的第三方 Navide 插件，没有停止任何东西。发送 /plugins status 查看",
        "plugins_stop_failed": "⚠️ 无法停止 {id}：{error}",
        "plugins_unavailable": "⚠️ Navide 窗口目前无法响应，没有停止任何东西",
        "plugins_stopped_all": "⏹ 已停止所有第三方 Navide 插件（这次停止 {count} 个），并关闭第三方原生后端与 agent 工具。要恢复请在 Navide 窗口的设置按“全部恢复”",
        "plugins_auto_paused": "⚠️ Navide 插件 {id} 行为异常：{reason}。它仍在运行；不是你预期的话，可以点下方“停用这个插件”",
        "plugins_auto_paused_late": "⚠️ Navide 插件 {id} 行为异常：{reason}。它仍在运行。",
        "plugins_rule_R1": "工具或能力调用过于频繁",
        "plugins_rule_R2": "连到未声明或被拒绝的网络主机",
        "account_needs_login": "🔑 刚切换到的 Claude 账号“{account}”无法登录（Claude Code 的 token 更新被拒绝）。请在任意一个 Claude 分格输入 /login 重新登录一次，其他跟随当前账号的分格会一起用上新的登录",
        "identity_cloud_needs_login": "🔑 Navide Cloud 需要重新登录：设备同步、市场发布与分享已暂停；本机的 CLI 分格和聊天 bot 不受影响。请点 Navide 标题栏的账号按钮重新登录",
        "identity_marketplace_expiring": "⏳ Navide 市场的开发者令牌将在 {days} 天内到期，到期后发布会暂停。重新登录 Navide Cloud 即可续期",
        "identity_marketplace_expired": "🔑 Navide 市场的开发者令牌已过期，发布已暂停。请重新登录 Navide Cloud（设置 › Navide 市场 › 开发者）",
        "identity_marketplace_needs_login": "🔑 Navide 市场不再接受这台电脑的开发者令牌，发布已暂停。请重新登录 Navide Cloud（设置 › Navide 市场 › 开发者）",
        "identity_cli_needs_login": "🔑 CLI 账号“{name}”的登录已过期。请点该分格标签上的“登录过期”重新登录；其他账号的分格不受影响",
        "identity_cli_expiring": "⏳ CLI 账号“{name}”的登录将在 {days} 天内到期。这是 Claude 登录的使用期限，到期后无法续期；请在到期前重新登录",
        "identity_relogin_button": "重新登录",
        "identity_relogin_started": "已在 Navide 窗口打开重新登录，请在这台电脑的浏览器完成授权",
        "identity_relogin_no_window": "当前没有打开的 Navide 窗口，无法打开重新登录；请打开 Navide，到“设置 → 账号”重新登录",
        "identity_relogin_no_account": "这个账号已不在 Navide 里，无法重新登录",
        "identity_bot_needs_login": "🔑 聊天 bot“{name}”（{platform}）的 token 被拒绝，这个 bot 已停止收发。请到 Navide 设置 › 聊天重新设置 token",
        "mcp_never_connected": "⚠️ 分格“{pane}”的 Navide 工具一直没连上，Navide 自动重连 3 次都失败了。请点下方“重连”，或在该分格输入 /mcp 重新连接",
        "mcp_disconnected": "⚠️ 分格“{pane}”的 Navide 工具连接断了，Navide 自动重连 3 次都失败了。请点下方“重连”，或在该分格输入 /mcp reconnect navide",
        "mcp_disconnected_late": "⚠️ 分格“{pane}”的 Navide 工具连接断了，Navide 自动重连 3 次都失败了。输入 /reconnect {pane} 重新连接",
        "pane_rescued": "🛟 分格“{pane}”停住了（{why}），已自动接回{missed}。",
        "switch_resumed_opener": "[Navide] 分格“{pane}”之前因额度用完停住；账号已切换到 {account}，它已接回原来的对话并收到继续的指示。",
        "pane_rescue_failed": "⚠️ 分格“{pane}”停住了（{why}），自动接回没有成功。可以点下方“再试一次接回”，或“回收这个分格”。",
        "pane_rescue_backed_off": "⚠️ 分格“{pane}”30 分钟内已自动接回 2 次又停住（{why}），先不再自动接回。可以点下方“再试一次接回”，或“回收这个分格”。",
        "pane_rescue_needs_user": "⚠️ 分格“{pane}”停住了（{why}），需要你处理。",
        "pane_rescue_suggest_close": "💤 分格“{pane}”的 CLI 已结束，工作看起来已完成。不需要的话可以点“回收这个分格”，要留着就点“接回”。",
        "pane_rescue_missed": "，并补交 {count} 条漏掉的消息",
        "routing_fallback": "ℹ️ 分格“{pane}”的“{category}”改用备用的 {used}，因为 {skipped} 目前不能用",
        "mcp_endpoint_down": "⚠️ Navide 的工具服务没有响应，自动重启后仍未恢复，分格都还在运行。请点下方“重启工具服务”；重启后还是不行，请回收受影响的分格再重新开一个",
        "mcp_endpoint_down_late": "⚠️ Navide 的工具服务没有响应，自动重启后仍未恢复，分格都还在运行。输入 /restart_tools 重启；重启后还是不行，请回收受影响的分格再重新开一个",
        "app_unresponsive": "⚠️ Navide 窗口已约 {minutes} 分钟没有响应，很可能是内存或 swap 耗尽时被 macOS 暂停；后端、分格和 CLI 都还在运行。建议：1) 在这台 Mac 上，如果出现“系统的应用程序内存已用完”或“强制退出应用程序”（⌥⌘Esc）窗口，选中 Navide 点“继续”；2) 回收已完成的闲置分格、关闭不用的浏览器标签页来释放内存；3) 仍无响应，再退出并重新打开 Navide（分格会保留 session，之后可以接回）",
        "resource_critical": "🚨 这台电脑的内存快用完了（危急）：可用 {available}／{total}，swap 已用 {swap}，负载 {load}。这种情况下 macOS 可能暂停 Navide 等程序。占用内存最多的分格：\n{panes}\n要释放内存，可以点下方“回收闲置分格”（保留卡片与 session，之后点一下就能接回）。",
        "resource_reclaim_button": "回收闲置分格",
        "resource_reclaimed": "✅ 已回收 {count} 个闲置分格：{names}",
        "resource_reclaim_none": "目前没有可以回收的闲置分格。",
        "chat_reclaim_skipped": "已跳过 {count} 个：{reasons}",
        "resource_reclaim_unavailable": "这里还不能回收分格，请到 Navide 手动回收已完成的分格。",
        "resource_reclaim_skipped": "跳过 {count} 个：{reasons}",
        "reclaim_skip_scheduled": "{count} 个被计划任务使用",
        "reclaim_skip_background": "{count} 个后台还有程序在运行",
        "reclaim_skip_changed": "{count} 个刚开始工作",
        "reclaim_skip_separator": "、",
        "disk_low": "💽 磁盘空间不足：{path} 所在的磁盘只剩 {free}（共 {total}），低于提醒阈值 {threshold}。空间用完时，分格与程序可能无法写文件或崩溃。Navide 不会自动删除任何文件，请自行清理不需要的文件。",
        "disk_low_growth": "临时文件夹里最近增长最多的文件夹：\n{folders}",
        "disk_recovered": "✅ 磁盘空间已恢复：{path} 所在的磁盘现在有 {free} 可用。",
        "resource_reclaim_failed": "⚠️ 这次没有回收闲置分格，请稍后再按一次",
        "resource_reclaim_busy": "⏳ Navide 正在回收闲置分格，请稍后再按一次",
        "resource_reclaim_confirm": "现在关闭 {count} 个闲置的分格？",
        "resource_reclaim_confirm_one": "现在关闭 {count} 个闲置的分格？",
        "resource_reclaim_yes": "确定",
        "resource_reclaim_no": "取消",
        "resource_reclaim_cancelled": "已取消，没有回收任何分格。",
        "app_unresponsive_reclaimable": "可以回收的分格：\n{panes}",
        "plugins_rule_R3": "连续失败或反复重启",
        "plugins_rule_R4": "资源超过阈值",
        "plugins_rule_R5": "通知分格过于频繁",
    },
    "ko-KR": {
        "title": "⚡ 빠른 메뉴 · pane “{pane}”",
        "title_prompts": "💬 프롬프트 · pane “{pane}”",
        "title_skills": "🧩 스킬 · pane “{pane}”",
        "title_mcp": "🔌 MCP · pane “{pane}”",
        "mcp_cli_group": "🔌 {agent}의 MCP 서버({count}개): CLI가 직접 관리하므로 Navide는 상태와 도구를 볼 수 없어요",
        "mcp_navide_group": "🧭 Navide용({count}개): 이 서버들은 pane의 CLI에 연결되지 않아요",
        "mcp_empty": "MCP 서버가 없어요. 이 pane의 CLI 설정에도 없고 Navide에도 설정되어 있지 않아요",
        "mcp_pick_hint": "자세히 보려면 /mcp <번호>로 답장하세요",
        "bad_pick_mcp": "⚠️ 없는 번호예요. /mcp를 다시 보내세요",
        "mcp_expired": "⚠️ 이 메뉴는 만료됐어요. /mcp를 다시 보내세요",
        "mcp_gone": "⚠️ “{name}”이(가) 더 이상 없어요. /mcp를 다시 보내세요",
        "mcp_on": "켜짐",
        "mcp_off": "꺼짐",
        "mcp_valid": "설정 읽기 가능",
        "mcp_invalid": "설정을 해석할 수 없음",
        "mcp_status_connected": "연결됨",
        "mcp_status_starting": "시작 중",
        "mcp_status_error": "오류",
        "mcp_status_disabled": "사용 안 함",
        "mcp_timeout": "시간 초과",
        "mcp_tool_count": "도구 {count}개",
        "mcp_source": "출처: {source}",
        "mcp_tools_title": "도구({count}개):",
        "mcp_no_tools": "도구 없음",
        "mcp_more": "…외 {count}개",
        "mcp_cli_note": "CLI가 직접 관리하므로 Navide는 상태와 도구를 볼 수 없어요",
        "mcp_navide_note": "Navide용이며 pane의 CLI에 연결되지 않아요",
        "page": "{page}/{pages}페이지",
        "counts": "💬 프롬프트 {prompts}개 · 🧩 스킬 {skills}개",
        "no_skill_syntax": "(이 pane의 CLI에서 스킬을 실행하는 확인된 방법이 없어서 스킬은 표시하지 않아요)",
        "prev": "◀ 이전",
        "next": "다음 ▶",
        "not_bound": "이 채팅은 아직 pane에 연결되지 않았어요. 연결 방법:\n1. Navide에서 연결할 pane의 채팅 버튼을 누르세요\n2. 이 bot을 골라 페어링 코드를 받으세요\n3. 페어링 코드를 여기로 보내세요",
        "bound_pane_closed": "이 채팅은 {where}에 연결되어 있지만 그 pane이 열려 있지 않아요. Navide에서 열거나 /wake를 보내 원래 대화를 이어 가세요.",
        "no_buttons": "이 플랫폼은 버튼을 지원하지 않아서 빠른 메뉴를 표시할 수 없어요",
        "empty": "사용할 수 있는 프롬프트나 스킬이 없어요. Navide 설정의 프롬프트／스킬에서 추가하세요",
        "empty_prompts": "사용할 수 있는 프롬프트가 없어요. Navide 설정의 프롬프트에서 추가하세요",
        "empty_skills": "이 pane의 CLI에서 사용할 수 있는 스킬이 없어요. Navide 설정의 스킬에서 추가하세요",
        "expired": "⚠️ 이 메뉴는 만료됐어요. /prompts 또는 /skills를 다시 보내세요",
        "gone": "⚠️ “{name}”이(가) 더 이상 없거나 꺼져 있어요. /prompts 또는 /skills를 다시 보내세요",
        "sent": "▶ 보냄: {name}",
        "pick_hint": "보내려면 /menu <번호>로 답장하세요",
        "pick_hint_p": "보내려면 /prompts <번호>로 답장하세요",
        "pick_hint_s": "보내려면 /skills <번호>로 답장하세요",
        "menu_moved": "⚡ 빠른 메뉴가 세 개의 명령으로 나뉘었어요. /prompts, /skills, /mcp를 사용하세요",
        "bad_pick": "⚠️ 없는 번호예요. /prompts 또는 /skills를 다시 보내세요",
        "send_failed": "⚠️ 빠른 메뉴를 표시하지 못했어요: {error}",
        "shares_title": "🔗 유효한 공유 링크(최근 {count}개)",
        "shares_line": "{n}. {title} · {kind} · {opens}회 열림 · {expires} 만료 · {short}",
        "shares_hint": "링크를 철회하려면 “철회”를 누르거나 /revoke <앞 6자리>를 보내세요",
        "shares_untitled": "(제목 없음)",
        "shares_empty": "유효한 공유 링크가 없어요",
        "shares_failed": "⚠️ 공유 링크를 처리하지 못했어요: {error}",
        "shares_expired": "⚠️ 이 버튼은 만료됐어요. /shares를 다시 보내세요",
        "revoke_button": "🗑 철회 {short}",
        "revoked": "✅ “{title}”({short})을(를) 철회했어요",
        "revoke_none": "“{prefix}”(으)로 시작하는 유효한 링크가 없어서 아무것도 철회하지 않았어요. /shares를 보내 확인하세요",
        "revoke_ambiguous": "“{prefix}”(으)로 시작하는 유효한 링크가 {count}개라서 아무것도 철회하지 않았어요. 더 많은 문자를 입력하세요",
        "revoke_usage": "사용법: /revoke <링크 코드 앞 6자리>. 코드는 /shares를 보내 확인하세요",
        "shares_hint_all": "1:1 채팅에서 /revoke all을 보내면 모두 철회할 수 있어요(먼저 확인해요)",
        "revoke_all_dm_only": "모두 철회는 1:1 채팅에서만 할 수 있어요. 1:1 채팅에서 /revoke all을 보내세요",
        "revoke_all_confirm": "유효한 공유 링크 {count}개를 모두 철회할까요? 되돌릴 수 없어요.",
        "revoke_all_button": "🗑 모두 철회",
        "revoke_all_keep": "취소",
        "revoke_all_done": "✅ 공유 링크를 모두 철회했어요",
        "revoke_all_kept": "철회한 링크가 없어요",
        "share_created": "🔗 공유 링크를 만들었어요 · {kind} · {expires} 만료 · {short}",
        "share_masked": "{count}곳 가림",
        "share_opened": "👀 “{title}”({short})이(가) 새 기기에서 열렸어요. 누적 {opens}회",
        "plugins_head": "설치된 서드파티 Navide 플러그인({count}):",
        "plugins_line": "• {id} {version} · {state}",
        "plugins_state_running": "실행 중",
        "plugins_state_stopped": "중지됨",
        "plugins_hint": "/plugins stop <플러그인 id>는 하나를, /plugins stop all은 모두를 바로 중지합니다. 다시 사용하려면 Navide 창에서 켜세요",
        "plugins_empty": "설치된 서드파티 Navide 플러그인이 없습니다",
        "plugins_stopped": "⏹ {id}을(를) 중지했습니다. 다시 쓰려면 아래 \"다시 시작\"을 누르세요",
        "plugins_already_stopped": "{id}은(는) 이미 중지되어 있습니다",
        "plugins_stop_usage": "사용법: /plugins stop <플러그인 id>. id는 /plugins status를 보내 확인하세요",
        "plugins_stop_none": "{id}라는 서드파티 Navide 플러그인이 없어 아무것도 중지하지 않았습니다. /plugins status를 보내 확인하세요",
        "plugins_stop_failed": "⚠️ {id}을(를) 중지할 수 없습니다: {error}",
        "plugins_unavailable": "⚠️ Navide 창이 지금 응답하지 않아 아무것도 중지하지 않았습니다",
        "plugins_stopped_all": "⏹ 서드파티 Navide 플러그인을 모두 중지했습니다(이번에 {count}개). 서드파티 네이티브 백엔드와 에이전트 도구도 껐습니다. 다시 켜려면 Navide 창의 설정에서 \"모두 다시 시작\"을 누르세요",
        "plugins_auto_paused": "⚠️ Navide 플러그인 {id}이(가) 평소와 다르게 동작합니다: {reason}. 계속 실행 중입니다. 예상한 일이 아니라면 아래 \"이 플러그인 끄기\"를 누르세요",
        "plugins_auto_paused_late": "⚠️ Navide 플러그인 {id}이(가) 평소와 다르게 동작합니다: {reason}. 계속 실행 중입니다.",
        "plugins_rule_R1": "도구 또는 기능 호출이 너무 많음",
        "plugins_rule_R2": "선언되지 않았거나 거부된 네트워크 호스트에 연결함",
        "account_needs_login": "🔑 방금 전환한 Claude 계정 \"{account}\"에 로그인할 수 없습니다(Claude Code의 토큰 갱신이 거부됨). 아무 Claude 창에서나 /login을 한 번 실행하세요. 현재 계정을 쓰는 다른 창도 새 로그인을 함께 사용합니다",
        "identity_cloud_needs_login": "🔑 Navide Cloud에 다시 로그인해야 합니다. 기기 동기화, 마켓플레이스 게시, 공유가 일시 중지되었습니다. 로컬 CLI 창과 채팅 bot은 영향을 받지 않습니다. Navide 제목 표시줄의 계정 버튼에서 다시 로그인하세요",
        "identity_marketplace_expiring": "⏳ Navide 마켓플레이스 개발자 토큰이 {days}일 안에 만료되며, 만료되면 게시가 중지됩니다. Navide Cloud에 다시 로그인하면 갱신됩니다",
        "identity_marketplace_expired": "🔑 Navide 마켓플레이스 개발자 토큰이 만료되어 게시가 중지되었습니다. Navide Cloud에 다시 로그인하세요(설정 › Navide 마켓플레이스 › 개발자)",
        "identity_marketplace_needs_login": "🔑 Navide 마켓플레이스가 이 컴퓨터의 개발자 토큰을 더 이상 받지 않아 게시가 중지되었습니다. Navide Cloud에 다시 로그인하세요(설정 › Navide 마켓플레이스 › 개발자)",
        "identity_cli_needs_login": "🔑 CLI 계정 \"{name}\"의 로그인이 만료되었습니다. 해당 창 탭의 \"로그인 만료\"를 눌러 다시 로그인하세요. 다른 계정의 창은 영향을 받지 않습니다",
        "identity_cli_expiring": "⏳ CLI 계정 \"{name}\"의 로그인이 {days}일 안에 만료됩니다. Claude 로그인에는 사용 기한이 있어 그 이후로는 갱신할 수 없습니다. 만료 전에 다시 로그인하세요",
        "identity_relogin_button": "다시 로그인",
        "identity_relogin_started": "Navide 창에서 다시 로그인을 열었습니다. 그 컴퓨터의 브라우저에서 인증을 마치세요",
        "identity_relogin_no_window": "다시 로그인을 열 Navide 창이 없습니다. Navide를 열고 설정 → 계정에서 다시 로그인하세요",
        "identity_relogin_no_account": "이 계정은 더 이상 Navide에 없어서 다시 로그인할 수 없습니다",
        "identity_bot_needs_login": "🔑 채팅 bot \"{name}\"({platform})의 토큰이 거부되어 이 bot이 송수신을 멈췄습니다. Navide 설정 › 채팅에서 토큰을 다시 설정하세요",
        "mcp_never_connected": "⚠️ 창 \"{pane}\"이(가) Navide 도구에 한 번도 연결되지 않았고, Navide의 자동 재연결 3회도 모두 실패했습니다. 아래 \"다시 연결\"을 누르거나 그 창에서 /mcp를 실행하세요",
        "mcp_disconnected": "⚠️ 창 \"{pane}\"과(와) Navide 도구의 연결이 끊겼고, Navide의 자동 재연결 3회도 모두 실패했습니다. 아래 \"다시 연결\"을 누르거나 그 창에서 /mcp reconnect navide를 실행하세요",
        "mcp_disconnected_late": "⚠️ 창 \"{pane}\"과(와) Navide 도구의 연결이 끊겼고, Navide의 자동 재연결 3회도 모두 실패했습니다. /reconnect {pane}를 보내면 다시 연결합니다",
        "pane_rescued": "🛟 창 \"{pane}\"이(가) 멈춰 있어서({why}) 자동으로 다시 연결했습니다{missed}.",
        "switch_resumed_opener": "[Navide] 창 \"{pane}\"은(는) 사용 한도 때문에 멈춰 있었습니다. 계정이 {account}(으)로 전환되었고, 원래 대화를 이어받아 계속하라는 지시를 받았습니다.",
        "pane_rescue_failed": "⚠️ 창 \"{pane}\"이(가) 멈췄고({why}) 자동으로 되살리지 못했습니다. 아래 \"다시 되살리기\" 또는 \"이 창 회수\"를 누르세요.",
        "pane_rescue_backed_off": "⚠️ 창 \"{pane}\"을(를) 30분 안에 2번 자동으로 되살렸지만 다시 멈췄습니다({why}). 당분간 자동으로 되살리지 않습니다. 아래 \"다시 되살리기\" 또는 \"이 창 회수\"를 누르세요.",
        "pane_rescue_needs_user": "⚠️ 창 \"{pane}\"이(가) 멈췄습니다({why}). 확인이 필요합니다.",
        "pane_rescue_suggest_close": "💤 창 \"{pane}\"의 CLI가 종료되었고 작업은 끝난 것으로 보입니다. 필요 없으면 \"이 창 회수\"를, 남기려면 \"되살리기\"를 누르세요.",
        "pane_rescue_missed": ". 놓친 메시지 {count}개도 전달했습니다",
        "routing_fallback": "ℹ️ 창 \"{pane}\"({category})은(는) {skipped}을(를) 쓸 수 없어 예비 {used}(으)로 열렸습니다",
        "mcp_endpoint_down": "⚠️ Navide의 도구 서비스가 응답하지 않으며, 자동 재시작 후에도 복구되지 않았습니다. 창은 계속 실행 중입니다. 아래 \"도구 서비스 다시 시작\"을 누르세요. 그래도 안 되면 영향을 받은 창을 회수하고 새로 여세요",
        "mcp_endpoint_down_late": "⚠️ Navide의 도구 서비스가 응답하지 않으며, 자동 재시작 후에도 복구되지 않았습니다. 창은 계속 실행 중입니다. /restart_tools를 보내면 다시 시작합니다. 그래도 안 되면 영향을 받은 창을 회수하고 새로 여세요",
        "app_unresponsive": "⚠️ Navide 창이 약 {minutes}분 동안 응답하지 않습니다. 메모리나 스왑이 바닥나 macOS가 일시 정지했을 가능성이 큽니다. 백엔드, 창, CLI는 계속 실행 중입니다. 조치: 1) 이 Mac에 \"응용 프로그램 메모리가 부족합니다\" 또는 강제 종료(⌥⌘Esc) 창이 떠 있으면 Navide를 선택하고 \"재개\"를 누르세요 2) 작업이 끝난 유휴 창을 회수하고 필요 없는 브라우저 탭을 닫아 메모리를 확보하세요 3) 그래도 응답이 없으면 Navide를 종료한 뒤 다시 여세요(창은 세션을 유지하며 나중에 다시 이어갈 수 있습니다)",
        "resource_critical": "🚨 이 컴퓨터의 메모리가 거의 다 찼습니다(위험): 사용 가능 {available}／{total}, 스왑 사용 {swap}, 부하 {load}. 이 상태에서는 macOS가 Navide 같은 앱을 일시 중지할 수 있습니다. 메모리를 가장 많이 쓰는 pane:\n{panes}\n메모리를 확보하려면 아래 \"유휴 pane 회수\"를 누르세요(카드와 세션은 유지되며 클릭 한 번으로 다시 열 수 있습니다).",
        "resource_reclaim_button": "유휴 pane 회수",
        "resource_reclaimed": "✅ 유휴 pane {count}개를 회수했습니다: {names}",
        "resource_reclaim_none": "지금 회수할 수 있는 유휴 pane이 없습니다.",
        "chat_reclaim_skipped": "{count}개 건너뜀: {reasons}",
        "resource_reclaim_unavailable": "아직 여기서는 pane을 회수할 수 없습니다. Navide에서 작업이 끝난 pane을 회수하세요.",
        "resource_reclaim_skipped": "{count}개 건너뜀: {reasons}",
        "reclaim_skip_scheduled": "예약 작업이 쓰는 {count}개",
        "reclaim_skip_background": "아직 실행 중인 작업이 있는 {count}개",
        "reclaim_skip_changed": "방금 작업을 시작한 {count}개",
        "reclaim_skip_separator": ", ",
        "disk_low": "💽 디스크 공간 부족: {path}이(가) 있는 디스크의 남은 공간이 {free}(전체 {total})로 알림 기준 {threshold}보다 적습니다. 공간이 가득 차면 pane과 앱이 파일을 저장하지 못하거나 멈출 수 있습니다. Navide는 파일을 삭제하지 않습니다. 필요 없는 파일을 정리하세요.",
        "disk_low_growth": "임시 폴더에서 최근 가장 많이 늘어난 폴더:\n{folders}",
        "disk_recovered": "✅ 디스크 공간이 회복되었습니다: {path}이(가) 있는 디스크에 이제 {free}의 여유 공간이 있습니다.",
        "resource_reclaim_failed": "⚠️ 이번에는 유휴 pane을 회수하지 못했습니다. 잠시 후 다시 눌러 주세요",
        "resource_reclaim_busy": "⏳ Navide가 유휴 pane을 회수하는 중입니다. 잠시 후 다시 눌러 주세요",
        "resource_reclaim_confirm": "유휴 pane {count}개를 지금 닫을까요?",
        "resource_reclaim_confirm_one": "유휴 pane {count}개를 지금 닫을까요?",
        "resource_reclaim_yes": "확인",
        "resource_reclaim_no": "취소",
        "resource_reclaim_cancelled": "취소했습니다. 회수한 pane이 없습니다.",
        "app_unresponsive_reclaimable": "회수할 수 있는 pane:\n{panes}",
        "plugins_rule_R3": "계속 실패하거나 반복해서 다시 시작함",
        "plugins_rule_R4": "리소스가 임계값을 넘음",
        "plugins_rule_R5": "에이전트 창에 너무 자주 알림",
    },
    "es-ES": {
        "title": "⚡ Menú rápido · pane «{pane}»",
        "title_prompts": "💬 Prompts · pane «{pane}»",
        "title_skills": "🧩 Skills · pane «{pane}»",
        "title_mcp": "🔌 MCP · pane «{pane}»",
        "mcp_cli_group": "🔌 Servidores MCP de {agent} ({count}): los gestiona la propia CLI; Navide no puede ver su estado ni sus herramientas",
        "mcp_navide_group": "🧭 Para Navide ({count}): estos servidores no están conectados a la CLI del pane",
        "mcp_empty": "No hay servidores MCP: no hay ninguno en la configuración de la CLI de este pane ni configurado en Navide",
        "mcp_pick_hint": "Responde /mcp <número> para ver los detalles",
        "bad_pick_mcp": "⚠️ No existe ese número. Envía /mcp de nuevo",
        "mcp_expired": "⚠️ Este menú ha caducado. Envía /mcp de nuevo",
        "mcp_gone": "⚠️ «{name}» ya no existe. Envía /mcp de nuevo",
        "mcp_on": "activado",
        "mcp_off": "desactivado",
        "mcp_valid": "configuración legible",
        "mcp_invalid": "configuración no interpretable",
        "mcp_status_connected": "conectado",
        "mcp_status_starting": "iniciando",
        "mcp_status_error": "error",
        "mcp_status_disabled": "desactivado",
        "mcp_timeout": "tiempo agotado",
        "mcp_tool_count": "{count} herramientas",
        "mcp_source": "Origen: {source}",
        "mcp_tools_title": "Herramientas ({count}):",
        "mcp_no_tools": "Sin herramientas",
        "mcp_more": "…y {count} más",
        "mcp_cli_note": "Lo gestiona la propia CLI; Navide no puede ver su estado ni sus herramientas",
        "mcp_navide_note": "Para Navide; no está conectado a la CLI del pane",
        "page": "Página {page}/{pages}",
        "counts": "💬 Prompts {prompts} · 🧩 Skills {skills}",
        "no_skill_syntax": "(No hay una forma verificada de ejecutar una skill en la CLI de este pane, así que no se muestran las Skills)",
        "prev": "◀ Anterior",
        "next": "Siguiente ▶",
        "not_bound": "Este chat aún no está conectado a un pane. Para conectarlo:\n1. En Navide, pulsa el botón de chat del pane que quieras\n2. Elige este bot para obtener un código de emparejamiento\n3. Envía el código aquí",
        "bound_pane_closed": "Este chat está vinculado a {where}, pero ese pane no está abierto. Ábrelo en Navide o envía /wake para retomar su conversación.",
        "no_buttons": "Esta plataforma no tiene botones, así que no se puede mostrar el menú rápido",
        "empty": "No hay prompts ni skills disponibles. Añádelos en Prompts / Skills, en los ajustes de Navide",
        "empty_prompts": "No hay prompts disponibles. Añádelos en Prompts, en los ajustes de Navide",
        "empty_skills": "La CLI de este pane no tiene skills disponibles. Añádelas en Skills, en los ajustes de Navide",
        "expired": "⚠️ Este menú ha caducado. Envía /prompts o /skills de nuevo",
        "gone": "⚠️ «{name}» ya no existe o está desactivado. Envía /prompts o /skills de nuevo",
        "sent": "▶ Enviado: {name}",
        "pick_hint": "Responde /menu <número> para enviar uno",
        "pick_hint_p": "Responde /prompts <número> para enviar uno",
        "pick_hint_s": "Responde /skills <número> para enviar una",
        "menu_moved": "⚡ El menú rápido ahora son tres comandos: usa /prompts, /skills o /mcp",
        "bad_pick": "⚠️ No existe ese número. Envía /prompts o /skills de nuevo",
        "send_failed": "⚠️ No se pudo mostrar el menú rápido: {error}",
        "shares_title": "🔗 Enlaces compartidos activos (los {count} más recientes)",
        "shares_line": "{n}. {title} · {kind} · abierto {opens} veces · caduca {expires} · {short}",
        "shares_hint": "Pulsa Revocar, o envía /revoke <primeros 6 caracteres>, para revocar un enlace",
        "shares_untitled": "(sin título)",
        "shares_empty": "No hay enlaces compartidos activos",
        "shares_failed": "⚠️ No se pudieron gestionar los enlaces compartidos: {error}",
        "shares_expired": "⚠️ Este botón ha caducado. Envía /shares de nuevo",
        "revoke_button": "🗑 Revocar {short}",
        "revoked": "✅ Revocado «{title}» ({short})",
        "revoke_none": "Ningún enlace activo empieza por «{prefix}», así que no se revocó nada. Envía /shares para verlos",
        "revoke_ambiguous": "{count} enlaces activos empiezan por «{prefix}», así que no se revocó nada. Escribe más caracteres",
        "revoke_usage": "Uso: /revoke <primeros 6 caracteres del código del enlace>. Envía /shares para ver los códigos",
        "shares_hint_all": "Envía /revoke all en un mensaje directo para revocarlos todos (antes lo confirmas)",
        "revoke_all_dm_only": "Revocar todos los enlaces solo funciona en un mensaje directo. Envía /revoke all allí",
        "revoke_all_confirm": "¿Revocar los {count} enlaces compartidos activos? No se puede deshacer.",
        "revoke_all_button": "🗑 Revocar todos",
        "revoke_all_keep": "Cancelar",
        "revoke_all_done": "✅ Se revocaron todos los enlaces compartidos",
        "revoke_all_kept": "No se revocó ningún enlace",
        "share_created": "🔗 Enlace compartido creado · {kind} · caduca {expires} · {short}",
        "share_masked": "{count} ocultados",
        "share_opened": "👀 «{title}» ({short}) se abrió en un dispositivo nuevo; {opens} aperturas en total",
        "plugins_head": "Plugins de Navide de terceros instalados ({count}):",
        "plugins_line": "• {id} {version} · {state}",
        "plugins_state_running": "en ejecución",
        "plugins_state_stopped": "detenido",
        "plugins_hint": "Envía /plugins stop <id del plugin> para detener uno al instante, o /plugins stop all para todos; vuelve a activarlos en la ventana de Navide",
        "plugins_empty": "No hay plugins de Navide de terceros instalados",
        "plugins_stopped": "⏹ Se detuvo {id}. Para volver a usarlo, pulsa Reanudar abajo",
        "plugins_already_stopped": "{id} ya estaba detenido",
        "plugins_stop_usage": "Uso: /plugins stop <id del plugin>. Envía /plugins status para ver los id",
        "plugins_stop_none": "Ningún plugin de Navide de terceros se llama {id}, así que no se detuvo nada. Envía /plugins status para verlos",
        "plugins_stop_failed": "⚠️ No se pudo detener {id}: {error}",
        "plugins_unavailable": "⚠️ La ventana de Navide no responde ahora, así que no se detuvo nada",
        "plugins_stopped_all": "⏹ Se detuvieron todos los plugins de Navide de terceros ({count} ahora) y se apagaron los backends nativos y las herramientas de agente de terceros. Reanúdalos con «Reanudar todo» en los Ajustes de la ventana de Navide",
        "plugins_auto_paused": "⚠️ El plugin de Navide {id} se comporta de forma inusual: {reason}. Sigue en marcha; si no es lo que esperas, pulsa «Desactivar este plugin» abajo",
        "plugins_auto_paused_late": "⚠️ El plugin de Navide {id} se comporta de forma inusual: {reason}. Sigue en marcha.",
        "plugins_rule_R1": "demasiadas llamadas a herramientas o capacidades",
        "plugins_rule_R2": "se conectó a un host de red no declarado o rechazado",
        "account_needs_login": "🔑 La cuenta de Claude «{account}» a la que acabas de cambiar no puede iniciar sesión (se rechazó la renovación del token de Claude Code). Ejecuta /login una vez en cualquier panel de Claude; los demás paneles de la cuenta actual usarán el nuevo inicio de sesión",
        "identity_cloud_needs_login": "🔑 Navide Cloud necesita que vuelvas a iniciar sesión: la sincronización de dispositivos, la publicación en el Marketplace y el uso compartido están en pausa; tus paneles de CLI locales y los bots de chat no se ven afectados. Usa el botón de cuenta de la barra de título de Navide para volver a iniciar sesión",
        "identity_marketplace_expiring": "⏳ Tu token de desarrollador del Navide Marketplace caduca en {days} días como máximo; al caducar se pausa la publicación. Volver a iniciar sesión en Navide Cloud lo renueva",
        "identity_marketplace_expired": "🔑 Tu token de desarrollador del Navide Marketplace ha caducado y la publicación está en pausa. Vuelve a iniciar sesión en Navide Cloud (Ajustes › Navide Marketplace › Desarrollador)",
        "identity_marketplace_needs_login": "🔑 El Navide Marketplace ya no acepta el token de desarrollador de este equipo y la publicación está en pausa. Vuelve a iniciar sesión en Navide Cloud (Ajustes › Navide Marketplace › Desarrollador)",
        "identity_cli_needs_login": "🔑 El inicio de sesión de la cuenta de CLI «{name}» ha caducado. Pulsa «Sesión caducada» en la pestaña de ese panel para volver a iniciar sesión; los paneles de otras cuentas no se ven afectados",
        "identity_cli_expiring": "⏳ El inicio de sesión de la cuenta de CLI «{name}» termina en {days} días. Los inicios de sesión de Claude tienen una vida fija y no se pueden renovar más allá; vuelve a iniciar sesión antes",
        "identity_relogin_button": "Volver a iniciar sesión",
        "identity_relogin_started": "Se abrió el inicio de sesión en la ventana de Navide; termínalo en el navegador de ese equipo",
        "identity_relogin_no_window": "No hay ninguna ventana de Navide abierta para iniciar sesión; abre Navide y vuelve a iniciar sesión en Ajustes → Cuentas",
        "identity_relogin_no_account": "Esta cuenta ya no está en Navide, así que no se puede volver a iniciar sesión",
        "identity_bot_needs_login": "🔑 Se rechazó el token del bot de chat «{name}» ({platform}), así que dejó de enviar y recibir. Vuelve a configurar su token en Ajustes de Navide › Chat",
        "mcp_never_connected": "⚠️ El panel «{pane}» nunca se conectó a las herramientas de Navide y los 3 intentos de reconexión automática de Navide fallaron. Pulsa Reconectar abajo o ejecuta /mcp en ese panel",
        "mcp_disconnected": "⚠️ El panel «{pane}» perdió la conexión con las herramientas de Navide y los 3 intentos de reconexión automática de Navide fallaron. Pulsa Reconectar abajo o ejecuta /mcp reconnect navide en ese panel",
        "mcp_disconnected_late": "⚠️ El panel «{pane}» perdió la conexión con las herramientas de Navide y los 3 intentos de reconexión automática de Navide fallaron. Envía /reconnect {pane} para reconectarlo",
        "pane_rescued": "🛟 El panel «{pane}» se había detenido ({why}) y se recuperó{missed}.",
        "switch_resumed_opener": "[Navide] El panel «{pane}» se había detenido por su límite de uso. La cuenta ahora es {account}; el panel retomó su conversación y recibió la indicación de continuar.",
        "pane_rescue_failed": "⚠️ El panel «{pane}» se detuvo ({why}) y no se pudo recuperar automáticamente. Pulsa «Reintentar» abajo, o «Liberar este panel».",
        "pane_rescue_backed_off": "⚠️ El panel «{pane}» se recuperó automáticamente 2 veces en 30 minutos y volvió a detenerse ({why}); por ahora no se recuperará automáticamente. Pulsa «Reintentar» abajo, o «Liberar este panel».",
        "pane_rescue_needs_user": "⚠️ El panel «{pane}» se detuvo ({why}) y necesita tu intervención.",
        "pane_rescue_suggest_close": "💤 El panel «{pane}» terminó y su trabajo parece completo. Pulsa «Liberar este panel» si ya no lo necesitas, o «Recuperar» para conservarlo.",
        "pane_rescue_missed": ", con {count} mensajes perdidos entregados",
        "routing_fallback": "ℹ️ El panel «{pane}» ({category}) se abrió con el respaldo {used} porque no se pudo usar {skipped}",
        "mcp_endpoint_down": "⚠️ El servicio de herramientas de Navide no responde y un reinicio automático no lo recuperó. Tus paneles siguen en marcha. Pulsa «Reiniciar servicio de herramientas» abajo; si sigue fallando, libera el panel afectado y abre uno nuevo",
        "mcp_endpoint_down_late": "⚠️ El servicio de herramientas de Navide no responde y un reinicio automático no lo recuperó. Tus paneles siguen en marcha. Envía /restart_tools para reiniciarlo; si sigue fallando, libera el panel afectado y abre uno nuevo",
        "app_unresponsive": "⚠️ La ventana de Navide lleva unos {minutes} min sin responder. Lo más probable es que macOS la suspendiera al agotarse la memoria o el swap; el backend, los paneles y las CLI siguen en marcha. Prueba: 1) en este Mac, si hay una ventana «Tu sistema se ha quedado sin memoria de aplicaciones» o Forzar salida (⌥⌘Esc), elige Navide y pulsa Reanudar; 2) libera memoria recuperando paneles inactivos ya terminados y cerrando pestañas del navegador que no uses; 3) si sigue sin responder, cierra y vuelve a abrir Navide (los paneles conservan su sesión y se pueden reanudar)",
        "resource_critical": "🚨 Este ordenador casi se ha quedado sin memoria (crítico): {available} de {total} disponibles, {swap} de swap en uso, carga {load}. En este estado macOS puede suspender apps como Navide. Los paneles que más memoria usan:\n{panes}\nPara liberar memoria, pulsa «Recuperar paneles inactivos» abajo (se conservan sus tarjetas y sesiones; un clic los reanuda).",
        "resource_reclaim_button": "Recuperar paneles inactivos",
        "resource_reclaimed": "✅ Se recuperaron {count} paneles inactivos: {names}",
        "resource_reclaim_none": "Ahora mismo no hay paneles inactivos que recuperar.",
        "chat_reclaim_skipped": "Se omitieron {count}: {reasons}",
        "resource_reclaim_unavailable": "Todavía no se pueden recuperar paneles desde aquí. Recupera en Navide los paneles que ya terminaron.",
        "resource_reclaim_skipped": "Omitidos {count}: {reasons}",
        "reclaim_skip_scheduled": "{count} usados por una programación",
        "reclaim_skip_background": "{count} aún ejecutan algo",
        "reclaim_skip_changed": "{count} acaban de empezar a trabajar",
        "reclaim_skip_separator": ", ",
        "disk_low": "💽 Poco espacio en disco: el disco de {path} solo tiene {free} libres (de {total}), por debajo de tu nivel de aviso de {threshold}. Si se llena, los paneles y las apps pueden no poder guardar archivos o cerrarse. Navide no borra nada; libera los archivos que ya no necesites.",
        "disk_low_growth": "Carpetas de la carpeta temporal que más han crecido últimamente:\n{folders}",
        "disk_recovered": "✅ Ya hay espacio en disco: el disco de {path} tiene ahora {free} libres.",
        "resource_reclaim_failed": "⚠️ Esta vez no se recuperaron los paneles inactivos; vuelve a pulsarlo en un momento",
        "resource_reclaim_busy": "⏳ Navide ya está recuperando paneles inactivos; vuelve a pulsarlo en un momento",
        "resource_reclaim_confirm": "¿Cerrar ahora {count} paneles inactivos?",
        "resource_reclaim_confirm_one": "¿Cerrar ahora {count} panel inactivo?",
        "resource_reclaim_yes": "Aceptar",
        "resource_reclaim_no": "Cancelar",
        "resource_reclaim_cancelled": "Cancelado. No se recuperó ningún panel.",
        "app_unresponsive_reclaimable": "Paneles que puedes recuperar:\n{panes}",
        "plugins_rule_R3": "falló una y otra vez, o se reinició repetidamente",
        "plugins_rule_R4": "usó más recursos que su umbral",
        "plugins_rule_R5": "notificó a los paneles de agente con demasiada frecuencia",
    },
    "fr-FR": {
        "title": "⚡ Menu rapide · pane «\u00a0{pane}\u00a0»",
        "title_prompts": "💬 Prompts · pane «\u00a0{pane}\u00a0»",
        "title_skills": "🧩 Skills · pane «\u00a0{pane}\u00a0»",
        "title_mcp": "🔌 MCP · pane «\u00a0{pane}\u00a0»",
        "mcp_cli_group": "🔌 Serveurs MCP de {agent} ({count})\u00a0: gérés par la CLI elle-même\u00a0; Navide ne voit ni leur état ni leurs outils",
        "mcp_navide_group": "🧭 Pour Navide ({count})\u00a0: ces serveurs ne sont pas connectés à la CLI du pane",
        "mcp_empty": "Aucun serveur MCP\u00a0: aucun dans la configuration de la CLI de ce pane, et aucun configuré dans Navide",
        "mcp_pick_hint": "Répondez /mcp <numéro> pour les détails",
        "bad_pick_mcp": "⚠️ Ce numéro n’existe pas. Renvoyez /mcp",
        "mcp_expired": "⚠️ Ce menu a expiré. Renvoyez /mcp",
        "mcp_gone": "⚠️ «\u00a0{name}\u00a0» n’existe plus. Renvoyez /mcp",
        "mcp_on": "activé",
        "mcp_off": "désactivé",
        "mcp_valid": "configuration lisible",
        "mcp_invalid": "configuration non comprise",
        "mcp_status_connected": "connecté",
        "mcp_status_starting": "démarrage",
        "mcp_status_error": "erreur",
        "mcp_status_disabled": "désactivé",
        "mcp_timeout": "délai dépassé",
        "mcp_tool_count": "{count} outils",
        "mcp_source": "Source\u00a0: {source}",
        "mcp_tools_title": "Outils ({count})\u00a0:",
        "mcp_no_tools": "Aucun outil",
        "mcp_more": "…et {count} de plus",
        "mcp_cli_note": "Géré par la CLI elle-même\u00a0; Navide ne voit ni son état ni ses outils",
        "mcp_navide_note": "Pour Navide\u00a0; non connecté à la CLI du pane",
        "page": "Page {page}/{pages}",
        "counts": "💬 Prompts {prompts} · 🧩 Skills {skills}",
        "no_skill_syntax": "(Aucune méthode vérifiée pour lancer un skill dans la CLI de ce pane, les Skills ne sont donc pas listés)",
        "prev": "◀ Précédent",
        "next": "Suivant ▶",
        "not_bound": "Ce chat n’est encore connecté à aucun pane. Pour le connecter\u00a0:\n1. Dans Navide, cliquez sur le bouton de chat du pane voulu\n2. Choisissez ce bot pour obtenir un code d’appairage\n3. Envoyez le code ici",
        "bound_pane_closed": "Ce chat est lié à {where}, mais ce pane n’est pas ouvert. Ouvrez-le dans Navide, ou envoyez /wake pour reprendre sa conversation.",
        "no_buttons": "Cette plateforme ne prend pas en charge les boutons, le menu rapide ne peut donc pas s’afficher",
        "empty": "Aucun prompt ni skill à proposer. Ajoutez-en sous Prompts / Skills dans les paramètres de Navide",
        "empty_prompts": "Aucun prompt à proposer. Ajoutez-en sous Prompts dans les paramètres de Navide",
        "empty_skills": "La CLI de ce pane n’a aucun skill à proposer. Ajoutez-en sous Skills dans les paramètres de Navide",
        "expired": "⚠️ Ce menu a expiré. Renvoyez /prompts ou /skills",
        "gone": "⚠️ «\u00a0{name}\u00a0» n’existe plus ou est désactivé. Renvoyez /prompts ou /skills",
        "sent": "▶ Envoyé\u00a0: {name}",
        "pick_hint": "Répondez /menu <numéro> pour en envoyer un",
        "pick_hint_p": "Répondez /prompts <numéro> pour en envoyer un",
        "pick_hint_s": "Répondez /skills <numéro> pour en envoyer un",
        "menu_moved": "⚡ Le menu rapide est désormais réparti en trois commandes\u00a0: utilisez /prompts, /skills ou /mcp",
        "bad_pick": "⚠️ Ce numéro n’existe pas. Renvoyez /prompts ou /skills",
        "send_failed": "⚠️ Impossible d’afficher le menu rapide\u00a0: {error}",
        "shares_title": "🔗 Liens de partage actifs ({count} plus récents)",
        "shares_line": "{n}. {title} · {kind} · ouvert {opens}× · expiration\u00a0: {expires} · {short}",
        "shares_hint": "Appuyez sur Révoquer, ou envoyez /revoke <6 premiers caractères>, pour révoquer un lien",
        "shares_untitled": "(sans titre)",
        "shares_empty": "Aucun lien de partage actif",
        "shares_failed": "⚠️ Impossible de traiter les liens de partage\u00a0: {error}",
        "shares_expired": "⚠️ Ce bouton a expiré. Renvoyez /shares",
        "revoke_button": "🗑 Révoquer {short}",
        "revoked": "✅ «\u00a0{title}\u00a0» révoqué ({short})",
        "revoke_none": "Aucun lien actif ne commence par «\u00a0{prefix}\u00a0», rien n’a donc été révoqué. Envoyez /shares pour les voir",
        "revoke_ambiguous": "{count} liens actifs commencent par «\u00a0{prefix}\u00a0», rien n’a donc été révoqué. Tapez plus de caractères",
        "revoke_usage": "Utilisation\u00a0: /revoke <6 premiers caractères du code du lien>. Envoyez /shares pour voir les codes",
        "shares_hint_all": "Envoyez /revoke all en message privé pour tous les révoquer (vous confirmez d’abord)",
        "revoke_all_dm_only": "Tout révoquer ne fonctionne qu’en message privé. Envoyez /revoke all là-bas",
        "revoke_all_confirm": "Révoquer les {count} liens de partage actifs ? C’est irréversible.",
        "revoke_all_button": "🗑 Tout révoquer",
        "revoke_all_keep": "Annuler",
        "revoke_all_done": "✅ Tous les liens de partage ont été révoqués",
        "revoke_all_kept": "Aucun lien n’a été révoqué",
        "share_created": "🔗 Lien de partage créé · {kind} · expiration\u00a0: {expires} · {short}",
        "share_masked": "{count} masqués",
        "share_opened": "👀 «\u00a0{title}\u00a0» ({short}) a été ouvert sur un nouvel appareil, {opens} ouvertures au total",
        "plugins_head": "Plugins Navide tiers installés ({count})\u00a0:",
        "plugins_line": "• {id} {version} · {state}",
        "plugins_state_running": "en cours",
        "plugins_state_stopped": "arrêté",
        "plugins_hint": "Envoyez /plugins stop <id du plugin> pour en arrêter un tout de suite, ou /plugins stop all pour tous\u00a0; réactivez-les dans la fenêtre Navide",
        "plugins_empty": "Aucun plugin Navide tiers n’est installé",
        "plugins_stopped": "⏹ {id} est arrêté. Pour le réutiliser, appuyez sur Reprendre ci-dessous",
        "plugins_already_stopped": "{id} était déjà arrêté",
        "plugins_stop_usage": "Utilisation\u00a0: /plugins stop <id du plugin>. Envoyez /plugins status pour voir les id",
        "plugins_stop_none": "Aucun plugin Navide tiers ne s’appelle {id}, rien n’a donc été arrêté. Envoyez /plugins status pour les voir",
        "plugins_stop_failed": "⚠️ Impossible d’arrêter {id}\u00a0: {error}",
        "plugins_unavailable": "⚠️ La fenêtre Navide ne répond pas pour le moment, rien n’a donc été arrêté",
        "plugins_stopped_all": "⏹ Tous les plugins Navide tiers sont arrêtés ({count} maintenant), ainsi que les backends natifs et les outils d’agent tiers. Reprenez-les avec «\u00a0Tout reprendre\u00a0» dans les réglages de la fenêtre Navide",
        "plugins_auto_paused": "⚠️ Le plugin Navide {id} se comporte de façon inhabituelle\u00a0: {reason}. Il tourne toujours. Si ce n’est pas ce que vous attendiez, appuyez sur «\u00a0Désactiver ce plugin\u00a0» ci-dessous",
        "plugins_auto_paused_late": "⚠️ Le plugin Navide {id} se comporte de façon inhabituelle : {reason}. Il tourne toujours.",
        "plugins_rule_R1": "trop d’appels d’outils ou de capacités",
        "plugins_rule_R2": "il a joint un hôte réseau non déclaré ou refusé",
        "account_needs_login": "🔑 Le compte Claude «\u00a0{account}\u00a0» que vous venez d’activer ne peut pas se connecter (le renouvellement du jeton de Claude Code a été refusé). Lancez /login une fois dans n’importe quel panneau Claude\u00a0; les autres panneaux du compte actuel reprennent la nouvelle connexion",
        "identity_cloud_needs_login": "🔑 Navide Cloud demande une nouvelle connexion : la synchronisation des appareils, la publication sur le Marketplace et le partage sont en pause ; vos panneaux CLI locaux et vos bots de chat ne sont pas touchés. Reconnectez-vous avec le bouton de compte de la barre de titre de Navide",
        "identity_marketplace_expiring": "⏳ Votre jeton de développeur du Navide Marketplace expire dans {days} jours au plus ; la publication s’arrêtera alors. Se reconnecter à Navide Cloud le renouvelle",
        "identity_marketplace_expired": "🔑 Votre jeton de développeur du Navide Marketplace a expiré et la publication est en pause. Reconnectez-vous à Navide Cloud (Réglages › Navide Marketplace › Développeur)",
        "identity_marketplace_needs_login": "🔑 Le Navide Marketplace n’accepte plus le jeton de développeur de cet ordinateur et la publication est en pause. Reconnectez-vous à Navide Cloud (Réglages › Navide Marketplace › Développeur)",
        "identity_cli_needs_login": "🔑 La connexion du compte CLI « {name} » a expiré. Cliquez sur « Connexion expirée » dans l’onglet de ce panneau pour vous reconnecter ; les panneaux des autres comptes ne sont pas touchés",
        "identity_cli_expiring": "⏳ La connexion du compte CLI « {name} » prend fin dans {days} jours. Les connexions Claude ont une durée fixe et ne peuvent pas être prolongées au-delà ; reconnectez-vous avant",
        "identity_relogin_button": "Se reconnecter",
        "identity_relogin_started": "La connexion est ouverte dans la fenêtre Navide ; terminez-la dans le navigateur de cet ordinateur",
        "identity_relogin_no_window": "Aucune fenêtre Navide n’est ouverte pour lancer la connexion ; ouvrez Navide et reconnectez-vous dans Réglages → Comptes",
        "identity_relogin_no_account": "Ce compte n’est plus dans Navide, il n’est donc pas possible de se reconnecter",
        "identity_bot_needs_login": "🔑 Le jeton du bot de chat « {name} » ({platform}) a été refusé : ce bot n’envoie et ne reçoit plus rien. Redéfinissez son jeton dans Réglages de Navide › Chat",
        "mcp_never_connected": "⚠️ Le panneau «\u00a0{pane}\u00a0» ne s’est jamais connecté aux outils Navide, et les 3 reconnexions automatiques de Navide ont échoué. Appuyez sur Reconnecter ci-dessous, ou lancez /mcp dans ce panneau",
        "mcp_disconnected": "⚠️ Le panneau «\u00a0{pane}\u00a0» a perdu sa connexion aux outils Navide, et les 3 reconnexions automatiques de Navide ont échoué. Appuyez sur Reconnecter ci-dessous, ou lancez /mcp reconnect navide dans ce panneau",
        "mcp_disconnected_late": "⚠️ Le panneau « {pane} » a perdu sa connexion aux outils Navide, et les 3 reconnexions automatiques de Navide ont échoué. Envoyez /reconnect {pane} pour le reconnecter",
        "pane_rescued": "🛟 Le panneau « {pane} » s’était arrêté ({why}) et a été relancé{missed}.",
        "switch_resumed_opener": "[Navide] Le panneau « {pane} » s’était arrêté à sa limite d’utilisation. Le compte est maintenant {account} ; le panneau a repris sa conversation et a reçu l’instruction de poursuivre.",
        "pane_rescue_failed": "⚠️ Le panneau «\u00a0{pane}\u00a0» s’est arrêté ({why}) et n’a pas pu être relancé automatiquement. Appuyez sur «\u00a0Réessayer\u00a0» ci-dessous, ou sur «\u00a0Libérer ce panneau\u00a0».",
        "pane_rescue_backed_off": "⚠️ Le panneau «\u00a0{pane}\u00a0» a été relancé automatiquement 2 fois en 30 minutes et s’est de nouveau arrêté ({why})\u00a0; il ne sera plus relancé automatiquement pour l’instant. Appuyez sur «\u00a0Réessayer\u00a0» ci-dessous, ou sur «\u00a0Libérer ce panneau\u00a0».",
        "pane_rescue_needs_user": "⚠️ Le panneau « {pane} » s’est arrêté ({why}) et a besoin de vous.",
        "pane_rescue_suggest_close": "💤 Le panneau «\u00a0{pane}\u00a0» s’est terminé et son travail semble fini. Appuyez sur «\u00a0Libérer ce panneau\u00a0» s’il ne sert plus, ou sur «\u00a0Relancer\u00a0» pour le garder.",
        "pane_rescue_missed": ", avec {count} messages manqués transmis",
        "routing_fallback": "ℹ️ Le panneau « {pane} » ({category}) s’est ouvert sur la solution de secours {used}, car {skipped} n’était pas utilisable",
        "mcp_endpoint_down": "⚠️ Le service d’outils de Navide ne répond pas, et un redémarrage automatique ne l’a pas rétabli. Vos panneaux tournent toujours. Appuyez sur «\u00a0Redémarrer le service d’outils\u00a0» ci-dessous. Si cela échoue encore, libérez le panneau concerné et ouvrez-en un nouveau",
        "mcp_endpoint_down_late": "⚠️ Le service d’outils de Navide ne répond pas, et un redémarrage automatique ne l’a pas rétabli. Vos panneaux tournent toujours. Envoyez /restart_tools pour le redémarrer. Si cela échoue encore, libérez le panneau concerné et ouvrez-en un nouveau",
        "app_unresponsive": "⚠️ La fenêtre de Navide ne répond plus depuis environ {minutes} min. macOS l'a très probablement suspendue faute de mémoire ou de swap ; le backend, les panneaux et les CLI tournent toujours. À essayer : 1) sur ce Mac, si une fenêtre « Votre système n'a plus de mémoire d'application » ou Forcer à quitter (⌥⌘Esc) est ouverte, choisissez Navide et appuyez sur Reprendre ; 2) libérez de la mémoire en récupérant les panneaux inactifs déjà terminés et en fermant les onglets inutiles ; 3) si rien ne change, quittez puis rouvrez Navide (les panneaux gardent leur session et peuvent être repris)",
        "resource_critical": "🚨 Cet ordinateur n’a presque plus de mémoire (critique) : {available} disponibles sur {total}, {swap} de swap utilisés, charge {load}. Dans cet état, macOS peut suspendre des apps comme Navide. Les panneaux qui utilisent le plus de mémoire :\n{panes}\nPour libérer de la mémoire, appuyez sur « Récupérer les panneaux inactifs » ci-dessous (leurs cartes et sessions sont conservées ; un clic les reprend).",
        "resource_reclaim_button": "Récupérer les panneaux inactifs",
        "resource_reclaimed": "✅ {count} panneaux inactifs récupérés : {names}",
        "resource_reclaim_none": "Aucun panneau inactif à récupérer pour le moment.",
        "chat_reclaim_skipped": "{count} ignorés : {reasons}",
        "resource_reclaim_unavailable": "Les panneaux ne peuvent pas encore être récupérés d’ici. Récupérez dans Navide les panneaux qui ont terminé.",
        "resource_reclaim_skipped": "{count} ignorés : {reasons}",
        "reclaim_skip_scheduled": "{count} utilisés par une planification",
        "reclaim_skip_background": "{count} exécutent encore quelque chose",
        "reclaim_skip_changed": "{count} viennent de se mettre au travail",
        "reclaim_skip_separator": ", ",
        "disk_low": "💽 Espace disque faible : le disque de {path} n’a plus que {free} de libre (sur {total}), sous votre seuil d’alerte de {threshold}. S’il se remplit, les panneaux et les apps peuvent ne plus pouvoir enregistrer de fichiers ou planter. Navide ne supprime rien ; libérez les fichiers dont vous n’avez plus besoin.",
        "disk_low_growth": "Dossiers du dossier temporaire qui ont le plus grossi récemment :\n{folders}",
        "disk_recovered": "✅ Espace disque rétabli : le disque de {path} a maintenant {free} de libre.",
        "resource_reclaim_failed": "⚠️ Les panneaux inactifs n’ont pas été récupérés cette fois ; appuyez de nouveau dans un instant",
        "resource_reclaim_busy": "⏳ Navide récupère déjà les panneaux inactifs ; appuyez de nouveau dans un instant",
        "resource_reclaim_confirm": "Fermer maintenant {count} panneaux inactifs\u202f?",
        "resource_reclaim_confirm_one": "Fermer maintenant {count} panneau inactif\u202f?",
        "resource_reclaim_yes": "Confirmer",
        "resource_reclaim_no": "Annuler",
        "resource_reclaim_cancelled": "Annulé. Aucun panneau n’a été récupéré.",
        "app_unresponsive_reclaimable": "Panneaux que vous pouvez récupérer :\n{panes}",
        "plugins_rule_R3": "il a échoué à répétition, ou redémarré sans cesse",
        "plugins_rule_R4": "il a utilisé plus de ressources que son seuil",
        "plugins_rule_R5": "il a notifié les volets d’agent trop souvent",
    },
    "de-DE": {
        "title": "⚡ Schnellmenü · pane „{pane}“",
        "title_prompts": "💬 Prompts · pane „{pane}“",
        "title_skills": "🧩 Skills · pane „{pane}“",
        "title_mcp": "🔌 MCP · pane „{pane}“",
        "mcp_cli_group": "🔌 MCP-Server von {agent} ({count}): von der CLI selbst verwaltet; Navide sieht weder ihren Status noch ihre Tools",
        "mcp_navide_group": "🧭 Für Navide ({count}): Diese Server sind nicht mit der CLI des panes verbunden",
        "mcp_empty": "Keine MCP-Server: keine in der CLI-Konfiguration dieses panes und keine in Navide eingerichtet",
        "mcp_pick_hint": "Antworten Sie mit /mcp <Nummer> für Details",
        "bad_pick_mcp": "⚠️ Diese Nummer gibt es nicht. Senden Sie /mcp erneut",
        "mcp_expired": "⚠️ Dieses Menü ist abgelaufen. Senden Sie /mcp erneut",
        "mcp_gone": "⚠️ „{name}“ existiert nicht mehr. Senden Sie /mcp erneut",
        "mcp_on": "an",
        "mcp_off": "aus",
        "mcp_valid": "Konfiguration lesbar",
        "mcp_invalid": "Konfiguration nicht verstanden",
        "mcp_status_connected": "verbunden",
        "mcp_status_starting": "startet",
        "mcp_status_error": "Fehler",
        "mcp_status_disabled": "deaktiviert",
        "mcp_timeout": "Zeitüberschreitung",
        "mcp_tool_count": "{count} Tools",
        "mcp_source": "Quelle: {source}",
        "mcp_tools_title": "Tools ({count}):",
        "mcp_no_tools": "Keine Tools",
        "mcp_more": "…und {count} weitere",
        "mcp_cli_note": "Von der CLI selbst verwaltet; Navide sieht weder seinen Status noch seine Tools",
        "mcp_navide_note": "Für Navide; nicht mit der CLI des panes verbunden",
        "page": "Seite {page}/{pages}",
        "counts": "💬 Prompts {prompts} · 🧩 Skills {skills}",
        "no_skill_syntax": "(Kein geprüfter Weg, in der CLI dieses panes einen Skill auszuführen, daher werden keine Skills aufgeführt)",
        "prev": "◀ Zurück",
        "next": "Weiter ▶",
        "not_bound": "Dieser Chat ist noch mit keinem pane verbunden. So verbinden Sie ihn:\n1. Klicken Sie in Navide auf die Chat-Schaltfläche des gewünschten panes\n2. Wählen Sie diesen Bot, um einen Kopplungscode zu erhalten\n3. Senden Sie den Code hierher",
        "bound_pane_closed": "Dieser Chat ist mit {where} verknüpft, aber dieses pane ist nicht geöffnet. Öffnen Sie es in Navide oder senden Sie /wake, um seine Unterhaltung fortzusetzen.",
        "no_buttons": "Diese Plattform unterstützt keine Schaltflächen, daher kann das Schnellmenü nicht angezeigt werden",
        "empty": "Keine Prompts oder Skills verfügbar. Fügen Sie sie in den Navide-Einstellungen unter Prompts / Skills hinzu",
        "empty_prompts": "Keine Prompts verfügbar. Fügen Sie sie in den Navide-Einstellungen unter Prompts hinzu",
        "empty_skills": "Die CLI dieses panes hat keine Skills verfügbar. Fügen Sie sie in den Navide-Einstellungen unter Skills hinzu",
        "expired": "⚠️ Dieses Menü ist abgelaufen. Senden Sie /prompts oder /skills erneut",
        "gone": "⚠️ „{name}“ existiert nicht mehr oder ist ausgeschaltet. Senden Sie /prompts oder /skills erneut",
        "sent": "▶ Gesendet: {name}",
        "pick_hint": "Antworten Sie mit /menu <Nummer>, um einen Eintrag zu senden",
        "pick_hint_p": "Antworten Sie mit /prompts <Nummer>, um einen Eintrag zu senden",
        "pick_hint_s": "Antworten Sie mit /skills <Nummer>, um einen Eintrag zu senden",
        "menu_moved": "⚡ Das Schnellmenü besteht jetzt aus drei Befehlen: Verwenden Sie /prompts, /skills oder /mcp",
        "bad_pick": "⚠️ Diese Nummer gibt es nicht. Senden Sie /prompts oder /skills erneut",
        "send_failed": "⚠️ Das Schnellmenü konnte nicht angezeigt werden: {error}",
        "shares_title": "🔗 Aktive Freigabelinks (neueste {count})",
        "shares_line": "{n}. {title} · {kind} · {opens}× geöffnet · Ablauf {expires} · {short}",
        "shares_hint": "Tippen Sie auf „Widerrufen“ oder senden Sie /revoke <erste 6 Zeichen>, um einen Link zu widerrufen",
        "shares_untitled": "(ohne Titel)",
        "shares_empty": "Keine aktiven Freigabelinks",
        "shares_failed": "⚠️ Freigabelinks konnten nicht verarbeitet werden: {error}",
        "shares_expired": "⚠️ Diese Schaltfläche ist abgelaufen. Senden Sie /shares erneut",
        "revoke_button": "🗑 Widerrufen {short}",
        "revoked": "✅ „{title}“ ({short}) widerrufen",
        "revoke_none": "Kein aktiver Link beginnt mit „{prefix}“, daher wurde nichts widerrufen. Senden Sie /shares, um sie anzuzeigen",
        "revoke_ambiguous": "{count} aktive Links beginnen mit „{prefix}“, daher wurde nichts widerrufen. Geben Sie mehr Zeichen ein",
        "revoke_usage": "Verwendung: /revoke <erste 6 Zeichen des Link-Codes>. Senden Sie /shares, um die Codes anzuzeigen",
        "shares_hint_all": "Senden Sie /revoke all in einer Direktnachricht, um alle zu widerrufen (Sie bestätigen zuerst)",
        "revoke_all_dm_only": "Alle Links widerrufen geht nur in einer Direktnachricht. Senden Sie /revoke all dort",
        "revoke_all_confirm": "Alle {count} aktiven Freigabelinks widerrufen? Das lässt sich nicht rückgängig machen.",
        "revoke_all_button": "🗑 Alle widerrufen",
        "revoke_all_keep": "Abbrechen",
        "revoke_all_done": "✅ Alle Freigabelinks widerrufen",
        "revoke_all_kept": "Es wurde kein Link widerrufen",
        "share_created": "🔗 Freigabelink erstellt · {kind} · Ablauf {expires} · {short}",
        "share_masked": "{count} maskiert",
        "share_opened": "👀 „{title}“ ({short}) wurde auf einem neuen Gerät geöffnet, insgesamt {opens}-mal geöffnet",
        "plugins_head": "Installierte Navide-Plugins von Drittanbietern ({count}):",
        "plugins_line": "• {id} {version} · {state}",
        "plugins_state_running": "läuft",
        "plugins_state_stopped": "gestoppt",
        "plugins_hint": "Senden Sie /plugins stop <Plugin-ID>, um eines sofort zu stoppen, oder /plugins stop all für alle; aktivieren Sie sie im Navide-Fenster wieder",
        "plugins_empty": "Es sind keine Navide-Plugins von Drittanbietern installiert",
        "plugins_stopped": "⏹ {id} wurde gestoppt. Um es wieder zu nutzen, tippen Sie unten auf „Fortsetzen“",
        "plugins_already_stopped": "{id} war bereits gestoppt",
        "plugins_stop_usage": "Verwendung: /plugins stop <Plugin-ID>. Senden Sie /plugins status, um die IDs zu sehen",
        "plugins_stop_none": "Kein Navide-Plugin von Drittanbietern heißt {id}, daher wurde nichts gestoppt. Senden Sie /plugins status, um sie zu sehen",
        "plugins_stop_failed": "⚠️ {id} konnte nicht gestoppt werden: {error}",
        "plugins_unavailable": "⚠️ Das Navide-Fenster antwortet gerade nicht, daher wurde nichts gestoppt",
        "plugins_stopped_all": "⏹ Alle Navide-Plugins von Drittanbietern wurden gestoppt ({count} jetzt) und native Backends sowie Agent-Tools von Drittanbietern ausgeschaltet. Setzen Sie sie mit „Alle fortsetzen“ in den Einstellungen des Navide-Fensters fort",
        "plugins_auto_paused": "⚠️ Das Navide-Plugin {id} verhält sich ungewöhnlich: {reason}. Es läuft weiter; wenn das nicht erwartet ist, tippen Sie unten auf „Dieses Plugin ausschalten“",
        "plugins_auto_paused_late": "⚠️ Das Navide-Plugin {id} verhält sich ungewöhnlich: {reason}. Es läuft weiter.",
        "plugins_rule_R1": "zu viele Tool- oder Capability-Aufrufe",
        "plugins_rule_R2": "es hat einen nicht deklarierten oder abgelehnten Netzwerk-Host erreicht",
        "account_needs_login": "🔑 Das Claude-Konto „{account}“, zu dem du gerade gewechselt hast, kann sich nicht anmelden (die Token-Erneuerung von Claude Code wurde abgelehnt). Führe in einem beliebigen Claude-Bereich einmal /login aus; die anderen Bereiche des aktuellen Kontos übernehmen die neue Anmeldung",
        "identity_cloud_needs_login": "🔑 Navide Cloud braucht eine neue Anmeldung: Gerätesynchronisierung, Veröffentlichen im Marketplace und Teilen sind pausiert; deine lokalen CLI-Bereiche und Chat-Bots sind nicht betroffen. Melde dich über die Konto-Schaltfläche in der Titelleiste von Navide erneut an",
        "identity_marketplace_expiring": "⏳ Dein Entwickler-Token für den Navide Marketplace läuft in höchstens {days} Tagen ab; danach pausiert das Veröffentlichen. Eine neue Anmeldung bei Navide Cloud verlängert es",
        "identity_marketplace_expired": "🔑 Dein Entwickler-Token für den Navide Marketplace ist abgelaufen, das Veröffentlichen ist pausiert. Melde dich erneut bei Navide Cloud an (Einstellungen › Navide Marketplace › Entwickler)",
        "identity_marketplace_needs_login": "🔑 Der Navide Marketplace akzeptiert das Entwickler-Token dieses Computers nicht mehr, das Veröffentlichen ist pausiert. Melde dich erneut bei Navide Cloud an (Einstellungen › Navide Marketplace › Entwickler)",
        "identity_cli_needs_login": "🔑 Die Anmeldung des CLI-Kontos „{name}“ ist abgelaufen. Klicke im Tab dieses Bereichs auf „Anmeldung abgelaufen“, um dich erneut anzumelden; Bereiche anderer Konten sind nicht betroffen",
        "identity_cli_expiring": "⏳ Die Anmeldung des CLI-Kontos „{name}“ endet in {days} Tagen. Claude-Anmeldungen haben eine feste Laufzeit und lassen sich darüber hinaus nicht verlängern; melde dich vorher erneut an",
        "identity_relogin_button": "Erneut anmelden",
        "identity_relogin_started": "Die Anmeldung ist im Navide-Fenster geöffnet; schließe sie im Browser auf diesem Computer ab",
        "identity_relogin_no_window": "Kein Navide-Fenster ist offen, um die Anmeldung zu starten; öffne Navide und melde dich unter Einstellungen → Konten erneut an",
        "identity_relogin_no_account": "Dieses Konto ist nicht mehr in Navide, daher ist keine erneute Anmeldung möglich",
        "identity_bot_needs_login": "🔑 Das Token des Chat-Bots „{name}“ ({platform}) wurde abgelehnt, der Bot sendet und empfängt nichts mehr. Lege sein Token in den Navide-Einstellungen › Chat neu fest",
        "mcp_never_connected": "⚠️ Der Bereich „{pane}“ hat sich nie mit den Navide-Werkzeugen verbunden, und alle 3 automatischen Wiederverbindungen von Navide sind fehlgeschlagen. Tippe unten auf „Neu verbinden“ oder führe /mcp in diesem Bereich aus",
        "mcp_disconnected": "⚠️ Der Bereich „{pane}“ hat die Verbindung zu den Navide-Werkzeugen verloren, und alle 3 automatischen Wiederverbindungen von Navide sind fehlgeschlagen. Tippe unten auf „Neu verbinden“ oder führe /mcp reconnect navide in diesem Bereich aus",
        "mcp_disconnected_late": "⚠️ Der Bereich „{pane}“ hat die Verbindung zu den Navide-Werkzeugen verloren, und alle 3 automatischen Wiederverbindungen von Navide sind fehlgeschlagen. Sende /reconnect {pane}, um ihn neu zu verbinden",
        "pane_rescued": "🛟 Der Bereich „{pane}“ war angehalten ({why}) und wurde zurückgeholt{missed}.",
        "switch_resumed_opener": "[Navide] Der Bereich „{pane}“ war an seinem Nutzungslimit angehalten. Das Konto ist jetzt {account}; der Bereich hat seine Unterhaltung fortgesetzt und die Anweisung zum Weitermachen erhalten.",
        "pane_rescue_failed": "⚠️ Der Bereich „{pane}“ ist angehalten ({why}) und konnte nicht automatisch zurückgeholt werden. Tippe unten auf „Erneut zurückholen“ oder „Diesen Bereich freigeben“.",
        "pane_rescue_backed_off": "⚠️ Der Bereich „{pane}“ wurde innerhalb von 30 Minuten 2-mal automatisch zurückgeholt und ist wieder stehen geblieben ({why}). Vorerst wird er nicht mehr automatisch zurückgeholt. Tippe unten auf „Erneut zurückholen“ oder „Diesen Bereich freigeben“.",
        "pane_rescue_needs_user": "⚠️ Der Bereich „{pane}“ ist angehalten ({why}) und braucht dich.",
        "pane_rescue_suggest_close": "💤 Der Bereich „{pane}“ ist beendet und seine Arbeit scheint fertig. Tippe auf „Diesen Bereich freigeben“, wenn du ihn nicht mehr brauchst, oder auf „Zurückholen“, um ihn zu behalten.",
        "pane_rescue_missed": ", {count} verpasste Nachrichten übergeben",
        "routing_fallback": "ℹ️ Der Bereich „{pane}“ ({category}) wurde mit der Ausweichoption {used} geöffnet, weil {skipped} nicht nutzbar war",
        "mcp_endpoint_down": "⚠️ Der Werkzeugdienst von Navide antwortet nicht, und ein automatischer Neustart hat ihn nicht zurückgebracht. Deine Bereiche laufen weiter. Tippe unten auf „Werkzeugdienst neu starten“; klappt es danach immer noch nicht, gib den betroffenen Bereich frei und öffne einen neuen",
        "mcp_endpoint_down_late": "⚠️ Der Werkzeugdienst von Navide antwortet nicht, und ein automatischer Neustart hat ihn nicht zurückgebracht. Deine Bereiche laufen weiter. Sende /restart_tools, um ihn neu zu starten; klappt es danach immer noch nicht, gib den betroffenen Bereich frei und öffne einen neuen",
        "app_unresponsive": "⚠️ Das Navide-Fenster reagiert seit etwa {minutes} Min. nicht. Wahrscheinlich hat macOS es angehalten, weil Speicher oder Swap ausgegangen sind; Backend, Bereiche und CLIs laufen weiter. Versuche: 1) Ist auf diesem Mac ein Fenster „Dein System hat keinen Programmspeicher mehr“ oder „Sofort beenden“ (⌥⌘Esc) offen, wähle Navide und tippe auf „Fortsetzen“; 2) gib Speicher frei, indem du erledigte, untätige Bereiche zurückholst und unnötige Browser-Tabs schließt; 3) reagiert es dann noch nicht, beende Navide und öffne es neu (die Bereiche behalten ihre Sitzung und lassen sich fortsetzen)",
        "resource_critical": "🚨 Dieser Computer hat fast keinen Arbeitsspeicher mehr (kritisch): {available} von {total} frei, {swap} Swap belegt, Last {load}. In diesem Zustand kann macOS Apps wie Navide anhalten. Die Bereiche mit dem meisten Speicher:\n{panes}\nUm Speicher freizugeben, tippe unten auf „Inaktive Bereiche zurückholen“ (Karten und Sitzungen bleiben erhalten; ein Klick setzt sie fort).",
        "resource_reclaim_button": "Inaktive Bereiche zurückholen",
        "resource_reclaimed": "✅ {count} inaktive Bereiche zurückgeholt: {names}",
        "resource_reclaim_none": "Gerade gibt es keine inaktiven Bereiche zum Zurückholen.",
        "chat_reclaim_skipped": "{count} übersprungen: {reasons}",
        "resource_reclaim_unavailable": "Bereiche können von hier aus noch nicht zurückgeholt werden. Hol die erledigten Bereiche in Navide zurück.",
        "resource_reclaim_skipped": "{count} übersprungen: {reasons}",
        "reclaim_skip_scheduled": "{count} von einem Zeitplan genutzt",
        "reclaim_skip_background": "{count} führen noch etwas aus",
        "reclaim_skip_changed": "{count} haben gerade zu arbeiten begonnen",
        "reclaim_skip_separator": ", ",
        "disk_low": "💽 Wenig Speicherplatz: Auf dem Datenträger mit {path} sind nur noch {free} frei (von {total}), weniger als deine Warnschwelle von {threshold}. Ist er voll, können Bereiche und Apps keine Dateien mehr speichern oder abstürzen. Navide löscht nichts; räume Dateien auf, die du nicht mehr brauchst.",
        "disk_low_growth": "Ordner im Temp-Ordner, die zuletzt am stärksten gewachsen sind:\n{folders}",
        "disk_recovered": "✅ Wieder genug Speicherplatz: Auf dem Datenträger mit {path} sind jetzt {free} frei.",
        "resource_reclaim_failed": "⚠️ Die inaktiven Bereiche wurden diesmal nicht zurückgeholt; tippe gleich noch einmal",
        "resource_reclaim_busy": "⏳ Navide holt gerade inaktive Bereiche zurück; tippe gleich noch einmal",
        "resource_reclaim_confirm": "{count} inaktive Bereiche jetzt schließen?",
        "resource_reclaim_confirm_one": "{count} inaktiven Bereich jetzt schließen?",
        "resource_reclaim_yes": "Bestätigen",
        "resource_reclaim_no": "Abbrechen",
        "resource_reclaim_cancelled": "Abgebrochen. Es wurde kein Bereich zurückgeholt.",
        "app_unresponsive_reclaimable": "Bereiche, die du zurückholen kannst:\n{panes}",
        "plugins_rule_R3": "es ist immer wieder fehlgeschlagen oder neu gestartet",
        "plugins_rule_R4": "es hat mehr Ressourcen als den Schwellenwert genutzt",
        "plugins_rule_R5": "es hat Agent-Bereiche zu oft benachrichtigt",
    },
    "pt-BR": {
        "title": "⚡ Menu rápido · pane “{pane}”",
        "title_prompts": "💬 Prompts · pane “{pane}”",
        "title_skills": "🧩 Skills · pane “{pane}”",
        "title_mcp": "🔌 MCP · pane “{pane}”",
        "mcp_cli_group": "🔌 Servidores MCP de {agent} ({count}): gerenciados pela própria CLI; o Navide não vê o status nem as ferramentas deles",
        "mcp_navide_group": "🧭 Para o Navide ({count}): estes servidores não estão conectados à CLI do pane",
        "mcp_empty": "Nenhum servidor MCP: nenhum na configuração da CLI deste pane e nenhum configurado no Navide",
        "mcp_pick_hint": "Responda /mcp <número> para ver os detalhes",
        "bad_pick_mcp": "⚠️ Esse número não existe. Envie /mcp de novo",
        "mcp_expired": "⚠️ Este menu expirou. Envie /mcp de novo",
        "mcp_gone": "⚠️ “{name}” não existe mais. Envie /mcp de novo",
        "mcp_on": "ativado",
        "mcp_off": "desativado",
        "mcp_valid": "configuração legível",
        "mcp_invalid": "configuração não interpretável",
        "mcp_status_connected": "conectado",
        "mcp_status_starting": "iniciando",
        "mcp_status_error": "erro",
        "mcp_status_disabled": "desativado",
        "mcp_timeout": "tempo esgotado",
        "mcp_tool_count": "{count} ferramentas",
        "mcp_source": "Origem: {source}",
        "mcp_tools_title": "Ferramentas ({count}):",
        "mcp_no_tools": "Nenhuma ferramenta",
        "mcp_more": "…e mais {count}",
        "mcp_cli_note": "Gerenciado pela própria CLI; o Navide não vê o status nem as ferramentas dele",
        "mcp_navide_note": "Para o Navide; não está conectado à CLI do pane",
        "page": "Página {page}/{pages}",
        "counts": "💬 Prompts {prompts} · 🧩 Skills {skills}",
        "no_skill_syntax": "(Não há uma forma verificada de executar uma skill na CLI deste pane, então as Skills não são listadas)",
        "prev": "◀ Anterior",
        "next": "Próxima ▶",
        "not_bound": "Este chat ainda não está conectado a um pane. Para conectar:\n1. No Navide, clique no botão de chat do pane desejado\n2. Escolha este bot para receber um código de pareamento\n3. Envie o código aqui",
        "bound_pane_closed": "Este chat está vinculado a {where}, mas esse pane não está aberto. Abra-o no Navide ou envie /wake para retomar a conversa.",
        "no_buttons": "Esta plataforma não tem botões, então o menu rápido não pode ser exibido",
        "empty": "Nenhum prompt ou skill disponível. Adicione-os em Prompts / Skills, nas configurações do Navide",
        "empty_prompts": "Nenhum prompt disponível. Adicione-os em Prompts, nas configurações do Navide",
        "empty_skills": "A CLI deste pane não tem skills disponíveis. Adicione-as em Skills, nas configurações do Navide",
        "expired": "⚠️ Este menu expirou. Envie /prompts ou /skills de novo",
        "gone": "⚠️ “{name}” não existe mais ou está desativado. Envie /prompts ou /skills de novo",
        "sent": "▶ Enviado: {name}",
        "pick_hint": "Responda /menu <número> para enviar um",
        "pick_hint_p": "Responda /prompts <número> para enviar um",
        "pick_hint_s": "Responda /skills <número> para enviar uma",
        "menu_moved": "⚡ O menu rápido agora são três comandos: use /prompts, /skills ou /mcp",
        "bad_pick": "⚠️ Esse número não existe. Envie /prompts ou /skills de novo",
        "send_failed": "⚠️ Não foi possível exibir o menu rápido: {error}",
        "shares_title": "🔗 Links de compartilhamento ativos (os {count} mais recentes)",
        "shares_line": "{n}. {title} · {kind} · aberto {opens} vezes · expira {expires} · {short}",
        "shares_hint": "Toque em Revogar, ou envie /revoke <6 primeiros caracteres>, para revogar um link",
        "shares_untitled": "(sem título)",
        "shares_empty": "Nenhum link de compartilhamento ativo",
        "shares_failed": "⚠️ Não foi possível processar os links de compartilhamento: {error}",
        "shares_expired": "⚠️ Este botão expirou. Envie /shares de novo",
        "revoke_button": "🗑 Revogar {short}",
        "revoked": "✅ “{title}” revogado ({short})",
        "revoke_none": "Nenhum link ativo começa com “{prefix}”, então nada foi revogado. Envie /shares para vê-los",
        "revoke_ambiguous": "{count} links ativos começam com “{prefix}”, então nada foi revogado. Digite mais caracteres",
        "revoke_usage": "Uso: /revoke <6 primeiros caracteres do código do link>. Envie /shares para ver os códigos",
        "shares_hint_all": "Envie /revoke all em mensagem direta para revogar todos (você confirma antes)",
        "revoke_all_dm_only": "Revogar todos os links só funciona em mensagem direta. Envie /revoke all lá",
        "revoke_all_confirm": "Revogar todos os {count} links de compartilhamento ativos? Não dá para desfazer.",
        "revoke_all_button": "🗑 Revogar todos",
        "revoke_all_keep": "Cancelar",
        "revoke_all_done": "✅ Todos os links de compartilhamento foram revogados",
        "revoke_all_kept": "Nenhum link foi revogado",
        "share_created": "🔗 Link de compartilhamento criado · {kind} · expira {expires} · {short}",
        "share_masked": "{count} mascarados",
        "share_opened": "👀 “{title}” ({short}) foi aberto em um novo dispositivo; {opens} aberturas no total",
        "plugins_head": "Plugins do Navide de terceiros instalados ({count}):",
        "plugins_line": "• {id} {version} · {state}",
        "plugins_state_running": "em execução",
        "plugins_state_stopped": "parado",
        "plugins_hint": "Envie /plugins stop <id do plugin> para parar um na hora, ou /plugins stop all para todos; ative-os de novo na janela do Navide",
        "plugins_empty": "Nenhum plugin do Navide de terceiros está instalado",
        "plugins_stopped": "⏹ {id} foi parado. Para usá-lo de novo, toque em Retomar abaixo",
        "plugins_already_stopped": "{id} já estava parado",
        "plugins_stop_usage": "Uso: /plugins stop <id do plugin>. Envie /plugins status para ver os ids",
        "plugins_stop_none": "Nenhum plugin do Navide de terceiros se chama {id}, então nada foi parado. Envie /plugins status para vê-los",
        "plugins_stop_failed": "⚠️ Não foi possível parar {id}: {error}",
        "plugins_unavailable": "⚠️ A janela do Navide não está respondendo agora, então nada foi parado",
        "plugins_stopped_all": "⏹ Todos os plugins do Navide de terceiros foram parados ({count} agora) e os backends nativos e ferramentas de agente de terceiros foram desligados. Retome-os com \"Retomar tudo\" nas Configurações da janela do Navide",
        "plugins_auto_paused": "⚠️ O plugin do Navide {id} está se comportando de forma incomum: {reason}. Ele continua rodando; se não é o que você espera, toque em \"Desativar este plugin\" abaixo",
        "plugins_auto_paused_late": "⚠️ O plugin do Navide {id} está se comportando de forma incomum: {reason}. Ele continua rodando.",
        "plugins_rule_R1": "chamadas demais a ferramentas ou capacidades",
        "plugins_rule_R2": "conectou-se a um host de rede não declarado ou recusado",
        "account_needs_login": "🔑 A conta do Claude \"{account}\" para a qual você acabou de mudar não consegue entrar (a renovação do token do Claude Code foi recusada). Execute /login uma vez em qualquer painel do Claude; os outros painéis da conta atual passam a usar o novo login",
        "identity_cloud_needs_login": "🔑 O Navide Cloud precisa que você entre de novo: a sincronização de dispositivos, a publicação no Marketplace e o compartilhamento estão pausados; seus painéis de CLI locais e os bots de chat não são afetados. Use o botão de conta na barra de título do Navide para entrar de novo",
        "identity_marketplace_expiring": "⏳ Seu token de desenvolvedor do Navide Marketplace expira em até {days} dias; quando expirar, a publicação pausa. Entrar de novo no Navide Cloud o renova",
        "identity_marketplace_expired": "🔑 Seu token de desenvolvedor do Navide Marketplace expirou e a publicação está pausada. Entre de novo no Navide Cloud (Configurações › Navide Marketplace › Desenvolvedor)",
        "identity_marketplace_needs_login": "🔑 O Navide Marketplace não aceita mais o token de desenvolvedor deste computador e a publicação está pausada. Entre de novo no Navide Cloud (Configurações › Navide Marketplace › Desenvolvedor)",
        "identity_cli_needs_login": "🔑 O login da conta de CLI \"{name}\" expirou. Clique em \"Login expirado\" na aba desse painel para entrar de novo; painéis de outras contas não são afetados",
        "identity_cli_expiring": "⏳ O login da conta de CLI \"{name}\" termina em {days} dias. Logins do Claude têm duração fixa e não podem ser renovados depois disso; entre de novo antes",
        "identity_relogin_button": "Entrar de novo",
        "identity_relogin_started": "O login foi aberto na janela do Navide; conclua no navegador desse computador",
        "identity_relogin_no_window": "Nenhuma janela do Navide está aberta para iniciar o login; abra o Navide e entre de novo em Configurações → Contas",
        "identity_relogin_no_account": "Esta conta não está mais no Navide, então não é possível entrar de novo",
        "identity_bot_needs_login": "🔑 O token do bot de chat \"{name}\" ({platform}) foi recusado, e o bot parou de enviar e receber. Defina o token de novo em Configurações do Navide › Chat",
        "mcp_never_connected": "⚠️ O painel \"{pane}\" nunca se conectou às ferramentas do Navide, e as 3 reconexões automáticas do Navide falharam. Toque em Reconectar abaixo ou execute /mcp nesse painel",
        "mcp_disconnected": "⚠️ O painel \"{pane}\" perdeu a conexão com as ferramentas do Navide, e as 3 reconexões automáticas do Navide falharam. Toque em Reconectar abaixo ou execute /mcp reconnect navide nesse painel",
        "mcp_disconnected_late": "⚠️ O painel \"{pane}\" perdeu a conexão com as ferramentas do Navide, e as 3 reconexões automáticas do Navide falharam. Envie /reconnect {pane} para reconectá-lo",
        "pane_rescued": "🛟 O painel \"{pane}\" tinha parado ({why}) e foi recuperado{missed}.",
        "switch_resumed_opener": "[Navide] O painel \"{pane}\" tinha parado no limite de uso. A conta agora é {account}; o painel retomou a conversa e recebeu a instrução de continuar.",
        "pane_rescue_failed": "⚠️ O painel \"{pane}\" parou ({why}) e não pôde ser recuperado automaticamente. Toque em \"Tentar de novo\" abaixo, ou em \"Liberar este painel\".",
        "pane_rescue_backed_off": "⚠️ O painel \"{pane}\" foi recuperado automaticamente 2 vezes em 30 minutos e parou de novo ({why}); por enquanto, não será mais recuperado automaticamente. Toque em \"Tentar de novo\" abaixo, ou em \"Liberar este painel\".",
        "pane_rescue_needs_user": "⚠️ O painel \"{pane}\" parou ({why}) e precisa de você.",
        "pane_rescue_suggest_close": "💤 O painel \"{pane}\" terminou e o trabalho parece concluído. Toque em \"Liberar este painel\" se não precisar mais, ou em \"Recuperar\" para mantê-lo.",
        "pane_rescue_missed": ", com {count} mensagens perdidas entregues",
        "routing_fallback": "ℹ️ O painel \"{pane}\" ({category}) foi aberto na alternativa {used} porque {skipped} não pôde ser usado",
        "mcp_endpoint_down": "⚠️ O serviço de ferramentas do Navide não responde, e um reinício automático não o recuperou. Seus painéis continuam rodando. Toque em \"Reiniciar serviço de ferramentas\" abaixo; se ainda falhar, libere o painel afetado e abra um novo",
        "mcp_endpoint_down_late": "⚠️ O serviço de ferramentas do Navide não responde, e um reinício automático não o recuperou. Seus painéis continuam rodando. Envie /restart_tools para reiniciá-lo; se ainda falhar, libere o painel afetado e abra um novo",
        "app_unresponsive": "⚠️ A janela do Navide não responde há cerca de {minutes} min. O mais provável é que o macOS a tenha suspendido quando a memória ou o swap acabaram; o backend, os painéis e as CLIs continuam rodando. Tente: 1) neste Mac, se houver uma janela \"Seu sistema ficou sem memória de aplicativos\" ou Forçar Encerrar (⌥⌘Esc), selecione o Navide e toque em Retomar; 2) libere memória recuperando painéis ociosos já concluídos e fechando abas do navegador que não usa; 3) se ainda não responder, encerre e reabra o Navide (os painéis mantêm a sessão e podem ser retomados)",
        "resource_critical": "🚨 Este computador está quase sem memória (crítico): {available} de {total} disponíveis, {swap} de swap em uso, carga {load}. Nesse estado o macOS pode suspender apps como o Navide. Os painéis que mais usam memória:\n{panes}\nPara liberar memória, toque em \"Recuperar painéis ociosos\" abaixo (os cartões e as sessões são mantidos; um clique os retoma).",
        "resource_reclaim_button": "Recuperar painéis ociosos",
        "resource_reclaimed": "✅ {count} painéis ociosos recuperados: {names}",
        "resource_reclaim_none": "No momento não há painéis ociosos para recuperar.",
        "chat_reclaim_skipped": "{count} ignorados: {reasons}",
        "resource_reclaim_unavailable": "Ainda não é possível recuperar painéis por aqui. Recupere no Navide os painéis que já terminaram.",
        "resource_reclaim_skipped": "{count} ignorados: {reasons}",
        "reclaim_skip_scheduled": "{count} usados por um agendamento",
        "reclaim_skip_background": "{count} ainda executam algo",
        "reclaim_skip_changed": "{count} acabaram de começar a trabalhar",
        "reclaim_skip_separator": ", ",
        "disk_low": "💽 Pouco espaço em disco: o disco de {path} tem só {free} livres (de {total}), abaixo do seu nível de alerta de {threshold}. Quando ele encher, painéis e apps podem não conseguir salvar arquivos ou travar. O Navide não apaga nada; libere os arquivos de que você não precisa mais.",
        "disk_low_growth": "Pastas da pasta temporária que mais cresceram recentemente:\n{folders}",
        "disk_recovered": "✅ Espaço em disco recuperado: o disco de {path} agora tem {free} livres.",
        "resource_reclaim_failed": "⚠️ Os painéis ociosos não foram recuperados desta vez; toque de novo daqui a pouco",
        "resource_reclaim_busy": "⏳ O Navide já está recuperando painéis ociosos; toque de novo daqui a pouco",
        "resource_reclaim_confirm": "Fechar agora {count} painéis ociosos?",
        "resource_reclaim_confirm_one": "Fechar agora {count} painel ocioso?",
        "resource_reclaim_yes": "Confirmar",
        "resource_reclaim_no": "Cancelar",
        "resource_reclaim_cancelled": "Cancelado. Nenhum painel foi recuperado.",
        "app_unresponsive_reclaimable": "Painéis que você pode recuperar:\n{panes}",
        "plugins_rule_R3": "falhou repetidamente, ou reiniciou várias vezes",
        "plugins_rule_R4": "usou mais recursos que o limite",
        "plugins_rule_R5": "notificou os painéis de agente com frequência demais",
    },
    "ru-RU": {
        "title": "⚡ Быстрое меню · pane «{pane}»",
        "title_prompts": "💬 Промпты · pane «{pane}»",
        "title_skills": "🧩 Skills · pane «{pane}»",
        "title_mcp": "🔌 MCP · pane «{pane}»",
        "mcp_cli_group": "🔌 Серверы MCP {agent} ({count}): ими управляет сама CLI; Navide не видит их состояние и инструменты",
        "mcp_navide_group": "🧭 Для Navide ({count}): эти серверы не подключены к CLI pane",
        "mcp_empty": "Серверов MCP нет: их нет ни в конфигурации CLI этого pane, ни в настройках Navide",
        "mcp_pick_hint": "Ответьте /mcp <номер>, чтобы увидеть подробности",
        "bad_pick_mcp": "⚠️ Такого номера нет. Отправьте /mcp ещё раз",
        "mcp_expired": "⚠️ Это меню устарело. Отправьте /mcp ещё раз",
        "mcp_gone": "⚠️ «{name}» больше не существует. Отправьте /mcp ещё раз",
        "mcp_on": "вкл.",
        "mcp_off": "выкл.",
        "mcp_valid": "конфигурация читается",
        "mcp_invalid": "конфигурация не распознана",
        "mcp_status_connected": "подключён",
        "mcp_status_starting": "запускается",
        "mcp_status_error": "ошибка",
        "mcp_status_disabled": "отключён",
        "mcp_timeout": "время ожидания истекло",
        "mcp_tool_count": "инструментов: {count}",
        "mcp_source": "Источник: {source}",
        "mcp_tools_title": "Инструменты ({count}):",
        "mcp_no_tools": "Нет инструментов",
        "mcp_more": "…и ещё {count}",
        "mcp_cli_note": "Управляется самой CLI; Navide не видит его состояние и инструменты",
        "mcp_navide_note": "Для Navide; не подключён к CLI pane",
        "page": "Страница {page}/{pages}",
        "counts": "💬 Промпты: {prompts} · 🧩 Skills: {skills}",
        "no_skill_syntax": "(Для CLI этого pane нет проверенного способа запускать skill, поэтому Skills не показаны)",
        "prev": "◀ Назад",
        "next": "Далее ▶",
        "not_bound": "Этот чат ещё не подключён к pane. Как подключить:\n1. В Navide нажмите кнопку чата нужного pane\n2. Выберите этого бота, чтобы получить код сопряжения\n3. Отправьте код сюда",
        "bound_pane_closed": "Этот чат привязан к {where}, но этот pane не открыт. Откройте его в Navide или отправьте /wake, чтобы продолжить разговор.",
        "no_buttons": "На этой платформе нет кнопок, поэтому быстрое меню показать нельзя",
        "empty": "Нет промптов или skills для выбора. Добавьте их в настройках Navide в разделах «Промпты» и «Skills»",
        "empty_prompts": "Нет промптов для выбора. Добавьте их в настройках Navide в разделе «Промпты»",
        "empty_skills": "У CLI этого pane нет skills для выбора. Добавьте их в настройках Navide в разделе «Skills»",
        "expired": "⚠️ Это меню устарело. Отправьте /prompts или /skills ещё раз",
        "gone": "⚠️ Элемент «{name}» больше не существует или отключён. Отправьте /prompts или /skills ещё раз",
        "sent": "▶ Отправлено: {name}",
        "pick_hint": "Ответьте /menu <номер>, чтобы отправить",
        "pick_hint_p": "Ответьте /prompts <номер>, чтобы отправить",
        "pick_hint_s": "Ответьте /skills <номер>, чтобы отправить",
        "menu_moved": "⚡ Быстрое меню теперь разделено на три команды: используйте /prompts, /skills или /mcp",
        "bad_pick": "⚠️ Такого номера нет. Отправьте /prompts или /skills ещё раз",
        "send_failed": "⚠️ Не удалось показать быстрое меню: {error}",
        "shares_title": "🔗 Действующие ссылки для общего доступа (последние {count})",
        "shares_line": "{n}. {title} · {kind} · открыта {opens} раз · истекает {expires} · {short}",
        "shares_hint": "Чтобы отозвать ссылку, нажмите «Отозвать» или отправьте /revoke <первые 6 символов>",
        "shares_untitled": "(без названия)",
        "shares_empty": "Действующих ссылок для общего доступа нет",
        "shares_failed": "⚠️ Не удалось обработать ссылки для общего доступа: {error}",
        "shares_expired": "⚠️ Эта кнопка устарела. Отправьте /shares ещё раз",
        "revoke_button": "🗑 Отозвать {short}",
        "revoked": "✅ Ссылка «{title}» ({short}) отозвана",
        "revoke_none": "Нет действующей ссылки, начинающейся с «{prefix}», поэтому ничего не отозвано. Отправьте /shares, чтобы их увидеть",
        "revoke_ambiguous": "С «{prefix}» начинается несколько действующих ссылок ({count}), поэтому ничего не отозвано. Введите больше символов",
        "revoke_usage": "Использование: /revoke <первые 6 символов кода ссылки>. Отправьте /shares, чтобы увидеть коды",
        "shares_hint_all": "Отправьте /revoke all в личных сообщениях, чтобы отозвать все (сначала вы подтвердите)",
        "revoke_all_dm_only": "Отозвать все ссылки можно только в личных сообщениях. Отправьте /revoke all там",
        "revoke_all_confirm": "Отозвать все активные ссылки для общего доступа ({count})? Это нельзя отменить.",
        "revoke_all_button": "🗑 Отозвать все",
        "revoke_all_keep": "Отмена",
        "revoke_all_done": "✅ Все ссылки для общего доступа отозваны",
        "revoke_all_kept": "Ни одна ссылка не отозвана",
        "share_created": "🔗 Ссылка для общего доступа создана · {kind} · истекает {expires} · {short}",
        "share_masked": "скрыто: {count}",
        "share_opened": "👀 Ссылку «{title}» ({short}) открыли на новом устройстве; всего открытий: {opens}",
        "plugins_head": "Установленные сторонние плагины Navide ({count}):",
        "plugins_line": "• {id} {version} · {state}",
        "plugins_state_running": "работает",
        "plugins_state_stopped": "остановлен",
        "plugins_hint": "Отправьте /plugins stop <id плагина>, чтобы сразу остановить один, или /plugins stop all — все; включить снова можно в окне Navide",
        "plugins_empty": "Сторонние плагины Navide не установлены",
        "plugins_stopped": "⏹ {id} остановлен. Чтобы снова пользоваться им, нажмите «Возобновить» ниже",
        "plugins_already_stopped": "{id} уже был остановлен",
        "plugins_stop_usage": "Использование: /plugins stop <id плагина>. Отправьте /plugins status, чтобы увидеть id",
        "plugins_stop_none": "Нет стороннего плагина Navide с именем {id}, поэтому ничего не остановлено. Отправьте /plugins status, чтобы их увидеть",
        "plugins_stop_failed": "⚠️ Не удалось остановить {id}: {error}",
        "plugins_unavailable": "⚠️ Окно Navide сейчас не отвечает, поэтому ничего не остановлено",
        "plugins_stopped_all": "⏹ Все сторонние плагины Navide остановлены (сейчас {count}), сторонние нативные бэкенды и инструменты агентов выключены. Возобновить их можно кнопкой «Возобновить все» в настройках окна Navide",
        "plugins_auto_paused": "⚠️ Плагин Navide {id} ведёт себя необычно: {reason}. Он продолжает работать; если вы этого не ожидали, нажмите «Отключить этот плагин» ниже",
        "plugins_auto_paused_late": "⚠️ Плагин Navide {id} ведёт себя необычно: {reason}. Он продолжает работать.",
        "plugins_rule_R1": "слишком много вызовов инструментов или возможностей",
        "plugins_rule_R2": "он обратился к необъявленному или отклонённому сетевому хосту",
        "account_needs_login": "🔑 Аккаунт Claude «{account}», на который вы только что переключились, не может войти (Claude Code получил отказ при обновлении токена). Выполните /login один раз в любой панели Claude — остальные панели текущего аккаунта подхватят новый вход",
        "identity_cloud_needs_login": "🔑 Navide Cloud просит войти снова: синхронизация устройств, публикация в Marketplace и общий доступ приостановлены; локальные панели CLI и чат-боты не затронуты. Войдите снова через кнопку аккаунта в заголовке окна Navide",
        "identity_marketplace_expiring": "⏳ Токен разработчика Navide Marketplace истекает не позже чем через {days} дн.; после этого публикация остановится. Повторный вход в Navide Cloud продлит его",
        "identity_marketplace_expired": "🔑 Токен разработчика Navide Marketplace истёк, публикация приостановлена. Войдите в Navide Cloud снова (Настройки › Navide Marketplace › Разработчик)",
        "identity_marketplace_needs_login": "🔑 Navide Marketplace больше не принимает токен разработчика этого компьютера, публикация приостановлена. Войдите в Navide Cloud снова (Настройки › Navide Marketplace › Разработчик)",
        "identity_cli_needs_login": "🔑 Вход в аккаунт CLI «{name}» истёк. Нажмите «Вход истёк» на вкладке этой панели, чтобы войти снова; панели других аккаунтов не затронуты",
        "identity_cli_expiring": "⏳ Вход в аккаунт CLI «{name}» закончится через {days} дн. У входа Claude фиксированный срок, после него продлить нельзя; войдите снова заранее",
        "identity_relogin_button": "Войти снова",
        "identity_relogin_started": "Вход открыт в окне Navide; завершите его в браузере на этом компьютере",
        "identity_relogin_no_window": "Нет открытого окна Navide, чтобы начать вход; откройте Navide и войдите снова в «Настройки → Аккаунты»",
        "identity_relogin_no_account": "Этого аккаунта больше нет в Navide, поэтому войти снова нельзя",
        "identity_bot_needs_login": "🔑 Токен чат-бота «{name}» ({platform}) отклонён, бот перестал отправлять и получать сообщения. Задайте токен заново в Настройках Navide › Чаты",
        "mcp_never_connected": "⚠️ Панель «{pane}» так и не подключилась к инструментам Navide, и все 3 автоматических переподключения Navide не удались. Нажмите «Переподключить» ниже или выполните /mcp в этой панели",
        "mcp_disconnected": "⚠️ Панель «{pane}» потеряла связь с инструментами Navide, и все 3 автоматических переподключения Navide не удались. Нажмите «Переподключить» ниже или выполните /mcp reconnect navide в этой панели",
        "mcp_disconnected_late": "⚠️ Панель «{pane}» потеряла связь с инструментами Navide, и все 3 автоматических переподключения Navide не удались. Отправьте /reconnect {pane}, чтобы переподключить её",
        "pane_rescued": "🛟 Панель «{pane}» остановилась ({why}) и была возвращена{missed}.",
        "switch_resumed_opener": "[Navide] Панель «{pane}» остановилась из-за лимита использования. Теперь используется аккаунт {account}; панель вернулась к своему разговору и получила указание продолжать.",
        "pane_rescue_failed": "⚠️ Панель «{pane}» остановилась ({why}), вернуть её автоматически не удалось. Нажмите «Вернуть ещё раз» ниже или «Освободить панель».",
        "pane_rescue_backed_off": "⚠️ Панель «{pane}» за 30 минут дважды вернули автоматически, и она снова остановилась ({why}). Пока автоматически возвращать её не будем. Нажмите «Вернуть ещё раз» ниже или «Освободить панель».",
        "pane_rescue_needs_user": "⚠️ Панель «{pane}» остановилась ({why}) и требует вашего решения.",
        "pane_rescue_suggest_close": "💤 CLI панели «{pane}» завершился, работа, похоже, закончена. Нажмите «Освободить панель», если она больше не нужна, или «Вернуть», чтобы оставить.",
        "pane_rescue_missed": ", переданы пропущенные сообщения: {count}",
        "routing_fallback": "ℹ️ Панель «{pane}» ({category}) открыта на запасном варианте {used}, потому что {skipped} нельзя было использовать",
        "mcp_endpoint_down": "⚠️ Служба инструментов Navide не отвечает, и автоматический перезапуск её не восстановил. Панели продолжают работать. Нажмите «Перезапустить службу инструментов» ниже; если и после этого не работает, освободите затронутую панель и откройте новую",
        "mcp_endpoint_down_late": "⚠️ Служба инструментов Navide не отвечает, и автоматический перезапуск её не восстановил. Панели продолжают работать. Отправьте /restart_tools, чтобы перезапустить её; если и после этого не работает, освободите затронутую панель и откройте новую",
        "app_unresponsive": "⚠️ Окно Navide не отвечает уже около {minutes} мин. Скорее всего, macOS приостановила его, когда закончились память или swap; бэкенд, панели и CLI продолжают работать. Попробуйте: 1) если на этом Mac открыто окно «В системе закончилась память для программ» или «Принудительное завершение» (⌥⌘Esc), выберите Navide и нажмите «Возобновить»; 2) освободите память: верните простаивающие панели, которые уже закончили работу, и закройте ненужные вкладки браузера; 3) если окно всё ещё не отвечает, закройте и снова откройте Navide (панели сохраняют сессии, их можно продолжить)",
        "resource_critical": "🚨 На этом компьютере почти закончилась память (критично): свободно {available} из {total}, swap занят на {swap}, нагрузка {load}. В таком состоянии macOS может приостановить приложения, например Navide. Панели, занимающие больше всего памяти:\n{panes}\nЧтобы освободить память, нажмите «Освободить простаивающие панели» ниже (карточки и сессии сохранятся, вернуть их можно одним щелчком).",
        "resource_reclaim_button": "Освободить простаивающие панели",
        "resource_reclaimed": "✅ Освобождено простаивающих панелей: {count} — {names}",
        "resource_reclaim_none": "Сейчас нет простаивающих панелей, которые можно освободить.",
        "chat_reclaim_skipped": "Пропущено: {count} — {reasons}",
        "resource_reclaim_unavailable": "Отсюда панели пока освободить нельзя. Освободите завершившие работу панели в Navide.",
        "resource_reclaim_skipped": "Пропущено: {count} ({reasons})",
        "reclaim_skip_scheduled": "{count} нужны расписанию",
        "reclaim_skip_background": "{count} ещё что-то выполняют",
        "reclaim_skip_changed": "{count} только что начали работу",
        "reclaim_skip_separator": ", ",
        "disk_low": "💽 Мало места на диске: на диске с {path} свободно только {free} (из {total}) — меньше вашего порога оповещения {threshold}. Когда место закончится, панели и приложения могут перестать сохранять файлы или аварийно завершиться. Navide ничего не удаляет; удалите ненужные файлы сами.",
        "disk_low_growth": "Папки во временной папке, которые выросли больше всего за последнее время:\n{folders}",
        "disk_recovered": "✅ Место на диске освободилось: на диске с {path} теперь свободно {free}.",
        "resource_reclaim_failed": "⚠️ На этот раз простаивающие панели не освобождены; нажмите ещё раз чуть позже",
        "resource_reclaim_busy": "⏳ Navide уже освобождает простаивающие панели; нажмите ещё раз чуть позже",
        "resource_reclaim_confirm": "Закрыть простаивающие панели сейчас? Всего: {count}.",
        "resource_reclaim_confirm_one": "Закрыть простаивающую панель сейчас? Всего: {count}.",
        "resource_reclaim_yes": "Подтвердить",
        "resource_reclaim_no": "Отмена",
        "resource_reclaim_cancelled": "Отменено. Ни одна панель не освобождена.",
        "app_unresponsive_reclaimable": "Панели, которые можно освободить:\n{panes}",
        "plugins_rule_R3": "он раз за разом завершался ошибкой или перезапускался",
        "plugins_rule_R4": "он превысил порог ресурсов",
        "plugins_rule_R5": "он слишком часто уведомлял панели агентов",
    },
    "vi-VN": {
        "title": "⚡ Menu nhanh · pane “{pane}”",
        "title_prompts": "💬 Prompt · pane “{pane}”",
        "title_skills": "🧩 Skill · pane “{pane}”",
        "title_mcp": "🔌 MCP · pane “{pane}”",
        "mcp_cli_group": "🔌 Máy chủ MCP của {agent} ({count}): do chính CLI quản lý; Navide không thấy trạng thái hay công cụ của chúng",
        "mcp_navide_group": "🧭 Dành cho Navide ({count}): các máy chủ này không được kết nối với CLI của pane",
        "mcp_empty": "Không có máy chủ MCP: cấu hình CLI của pane này không có, và Navide cũng chưa thiết lập máy chủ nào",
        "mcp_pick_hint": "Trả lời /mcp <số> để xem chi tiết",
        "bad_pick_mcp": "⚠️ Không có số này. Hãy gửi lại /mcp",
        "mcp_expired": "⚠️ Menu này đã hết hạn. Hãy gửi lại /mcp",
        "mcp_gone": "⚠️ “{name}” không còn tồn tại. Hãy gửi lại /mcp",
        "mcp_on": "bật",
        "mcp_off": "tắt",
        "mcp_valid": "cấu hình đọc được",
        "mcp_invalid": "không hiểu được cấu hình",
        "mcp_status_connected": "đã kết nối",
        "mcp_status_starting": "đang khởi động",
        "mcp_status_error": "lỗi",
        "mcp_status_disabled": "đã tắt",
        "mcp_timeout": "hết thời gian chờ",
        "mcp_tool_count": "{count} công cụ",
        "mcp_source": "Nguồn: {source}",
        "mcp_tools_title": "Công cụ ({count}):",
        "mcp_no_tools": "Không có công cụ",
        "mcp_more": "…và còn {count} nữa",
        "mcp_cli_note": "Do chính CLI quản lý; Navide không thấy trạng thái hay công cụ của nó",
        "mcp_navide_note": "Dành cho Navide; không được kết nối với CLI của pane",
        "page": "Trang {page}/{pages}",
        "counts": "💬 Prompt {prompts} · 🧩 Skill {skills}",
        "no_skill_syntax": "(CLI của pane này chưa có cách gọi skill đã được kiểm chứng, nên không liệt kê Skill)",
        "prev": "◀ Trước",
        "next": "Tiếp ▶",
        "not_bound": "Cuộc trò chuyện này chưa kết nối với pane nào. Cách kết nối:\n1. Trong Navide, bấm nút chat trên pane bạn muốn\n2. Chọn bot này để lấy mã ghép nối\n3. Gửi mã ghép nối vào đây",
        "bound_pane_closed": "Cuộc trò chuyện này đã liên kết với {where}, nhưng pane đó chưa mở. Hãy mở nó trong Navide, hoặc gửi /wake để tiếp tục cuộc trò chuyện.",
        "no_buttons": "Nền tảng này không có nút bấm, nên không thể hiển thị menu nhanh",
        "empty": "Không có prompt hay skill nào để chọn. Hãy thêm trong mục Prompt / Skill ở cài đặt Navide",
        "empty_prompts": "Không có prompt nào để chọn. Hãy thêm trong mục Prompt ở cài đặt Navide",
        "empty_skills": "CLI của pane này không có skill nào để chọn. Hãy thêm trong mục Skill ở cài đặt Navide",
        "expired": "⚠️ Menu này đã hết hạn. Hãy gửi lại /prompts hoặc /skills",
        "gone": "⚠️ “{name}” không còn tồn tại hoặc đã bị tắt. Hãy gửi lại /prompts hoặc /skills",
        "sent": "▶ Đã gửi: {name}",
        "pick_hint": "Trả lời /menu <số> để gửi một mục",
        "pick_hint_p": "Trả lời /prompts <số> để gửi một mục",
        "pick_hint_s": "Trả lời /skills <số> để gửi một mục",
        "menu_moved": "⚡ Menu nhanh giờ được tách thành ba lệnh: hãy dùng /prompts, /skills hoặc /mcp",
        "bad_pick": "⚠️ Không có số này. Hãy gửi lại /prompts hoặc /skills",
        "send_failed": "⚠️ Không thể hiển thị menu nhanh: {error}",
        "shares_title": "🔗 Liên kết chia sẻ đang hiệu lực ({count} mới nhất)",
        "shares_line": "{n}. {title} · {kind} · đã mở {opens} lần · hết hạn {expires} · {short}",
        "shares_hint": "Nhấn Thu hồi, hoặc gửi /revoke <6 ký tự đầu>, để thu hồi một liên kết",
        "shares_untitled": "(không có tiêu đề)",
        "shares_empty": "Không có liên kết chia sẻ nào đang hiệu lực",
        "shares_failed": "⚠️ Không thể xử lý liên kết chia sẻ: {error}",
        "shares_expired": "⚠️ Nút này đã hết hạn. Hãy gửi lại /shares",
        "revoke_button": "🗑 Thu hồi {short}",
        "revoked": "✅ Đã thu hồi “{title}” ({short})",
        "revoke_none": "Không có liên kết đang hiệu lực nào bắt đầu bằng “{prefix}”, nên không thu hồi gì. Gửi /shares để xem các liên kết",
        "revoke_ambiguous": "Có {count} liên kết đang hiệu lực bắt đầu bằng “{prefix}”, nên không thu hồi gì. Hãy gõ thêm ký tự",
        "revoke_usage": "Cách dùng: /revoke <6 ký tự đầu của mã liên kết>. Gửi /shares để xem các mã",
        "shares_hint_all": "Gửi /revoke all trong tin nhắn riêng để thu hồi tất cả (bạn xác nhận trước)",
        "revoke_all_dm_only": "Chỉ có thể thu hồi tất cả trong tin nhắn riêng. Hãy gửi /revoke all ở đó",
        "revoke_all_confirm": "Thu hồi tất cả {count} liên kết chia sẻ đang hoạt động? Không thể hoàn tác.",
        "revoke_all_button": "🗑 Thu hồi tất cả",
        "revoke_all_keep": "Hủy",
        "revoke_all_done": "✅ Đã thu hồi tất cả liên kết chia sẻ",
        "revoke_all_kept": "Không thu hồi liên kết nào",
        "share_created": "🔗 Đã tạo liên kết chia sẻ · {kind} · hết hạn {expires} · {short}",
        "share_masked": "đã che {count} chỗ",
        "share_opened": "👀 “{title}” ({short}) đã được mở trên một thiết bị mới, tổng cộng {opens} lượt mở",
        "plugins_head": "Các plugin Navide bên thứ ba đã cài ({count}):",
        "plugins_line": "• {id} {version} · {state}",
        "plugins_state_running": "đang chạy",
        "plugins_state_stopped": "đã dừng",
        "plugins_hint": "Gửi /plugins stop <id plugin> để dừng ngay một plugin, hoặc /plugins stop all để dừng tất cả; bật lại trong cửa sổ Navide",
        "plugins_empty": "Chưa cài plugin Navide bên thứ ba nào",
        "plugins_stopped": "⏹ Đã dừng {id}. Muốn dùng lại, hãy bấm Tiếp tục bên dưới",
        "plugins_already_stopped": "{id} vốn đã dừng",
        "plugins_stop_usage": "Cách dùng: /plugins stop <id plugin>. Gửi /plugins status để xem các id",
        "plugins_stop_none": "Không có plugin Navide bên thứ ba nào tên {id}, nên không dừng gì cả. Gửi /plugins status để xem",
        "plugins_stop_failed": "⚠️ Không thể dừng {id}: {error}",
        "plugins_unavailable": "⚠️ Cửa sổ Navide hiện không phản hồi, nên không dừng gì cả",
        "plugins_stopped_all": "⏹ Đã dừng mọi plugin Navide bên thứ ba ({count} lần này) và tắt backend gốc cùng công cụ agent của bên thứ ba. Tiếp tục bằng \"Tiếp tục tất cả\" trong Cài đặt của cửa sổ Navide",
        "plugins_auto_paused": "⚠️ Plugin Navide {id} đang hoạt động bất thường: {reason}. Nó vẫn đang chạy; nếu điều này không như bạn mong đợi, hãy bấm \"Tắt plugin này\" bên dưới",
        "plugins_auto_paused_late": "⚠️ Plugin Navide {id} đang hoạt động bất thường: {reason}. Nó vẫn đang chạy.",
        "plugins_rule_R1": "gọi công cụ hoặc capability quá nhiều",
        "plugins_rule_R2": "nó kết nối tới máy chủ mạng chưa khai báo hoặc bị từ chối",
        "account_needs_login": "🔑 Tài khoản Claude \"{account}\" vừa chuyển sang không đăng nhập được (Claude Code bị từ chối khi làm mới token). Hãy chạy /login một lần trong bất kỳ khung Claude nào; các khung khác đang dùng tài khoản hiện tại sẽ dùng chung lần đăng nhập mới",
        "identity_cloud_needs_login": "🔑 Navide Cloud cần bạn đăng nhập lại: đồng bộ thiết bị, xuất bản lên Marketplace và chia sẻ đang tạm dừng; các khung CLI trên máy và bot chat không bị ảnh hưởng. Hãy dùng nút tài khoản trên thanh tiêu đề của Navide để đăng nhập lại",
        "identity_marketplace_expiring": "⏳ Token nhà phát triển Navide Marketplace của bạn sẽ hết hạn trong vòng {days} ngày; khi hết hạn, việc xuất bản sẽ tạm dừng. Đăng nhập lại Navide Cloud sẽ gia hạn nó",
        "identity_marketplace_expired": "🔑 Token nhà phát triển Navide Marketplace của bạn đã hết hạn và việc xuất bản đang tạm dừng. Hãy đăng nhập lại Navide Cloud (Cài đặt › Navide Marketplace › Nhà phát triển)",
        "identity_marketplace_needs_login": "🔑 Navide Marketplace không còn chấp nhận token nhà phát triển của máy này và việc xuất bản đang tạm dừng. Hãy đăng nhập lại Navide Cloud (Cài đặt › Navide Marketplace › Nhà phát triển)",
        "identity_cli_needs_login": "🔑 Đăng nhập của tài khoản CLI \"{name}\" đã hết hạn. Bấm \"Đăng nhập hết hạn\" trên thẻ của khung đó để đăng nhập lại; các khung của tài khoản khác không bị ảnh hưởng",
        "identity_cli_expiring": "⏳ Đăng nhập của tài khoản CLI \"{name}\" sẽ hết hạn trong {days} ngày. Đăng nhập Claude có thời hạn cố định và không thể gia hạn sau đó; hãy đăng nhập lại trước khi hết hạn",
        "identity_relogin_button": "Đăng nhập lại",
        "identity_relogin_started": "Đã mở đăng nhập trong cửa sổ Navide; hãy hoàn tất trong trình duyệt trên máy đó",
        "identity_relogin_no_window": "Không có cửa sổ Navide nào đang mở để bắt đầu đăng nhập; hãy mở Navide và đăng nhập lại trong Cài đặt → Tài khoản",
        "identity_relogin_no_account": "Tài khoản này không còn trong Navide nên không thể đăng nhập lại",
        "identity_bot_needs_login": "🔑 Token của bot chat \"{name}\" ({platform}) bị từ chối nên bot đã ngừng gửi và nhận. Hãy đặt lại token trong Cài đặt Navide › Chat",
        "mcp_never_connected": "⚠️ Khung \"{pane}\" chưa từng kết nối với công cụ Navide, và cả 3 lần Navide tự kết nối lại đều thất bại. Hãy bấm Kết nối lại bên dưới hoặc chạy /mcp trong khung đó",
        "mcp_disconnected": "⚠️ Khung \"{pane}\" đã mất kết nối với công cụ Navide, và cả 3 lần Navide tự kết nối lại đều thất bại. Hãy bấm Kết nối lại bên dưới hoặc chạy /mcp reconnect navide trong khung đó",
        "mcp_disconnected_late": "⚠️ Khung \"{pane}\" đã mất kết nối với công cụ Navide, và cả 3 lần Navide tự kết nối lại đều thất bại. Gửi /reconnect {pane} để kết nối lại",
        "pane_rescued": "🛟 Khung \"{pane}\" đã dừng ({why}) và đã được khôi phục{missed}.",
        "switch_resumed_opener": "[Navide] Khung \"{pane}\" đã dừng vì hết hạn mức. Tài khoản hiện là {account}; khung đã trở lại cuộc trò chuyện cũ và nhận được chỉ dẫn làm tiếp.",
        "pane_rescue_failed": "⚠️ Khung \"{pane}\" đã dừng ({why}) và không thể tự khôi phục. Hãy bấm \"Thử lại\" bên dưới, hoặc \"Thu hồi khung này\".",
        "pane_rescue_backed_off": "⚠️ Khung \"{pane}\" đã được tự khôi phục 2 lần trong 30 phút rồi lại dừng ({why}), nên tạm thời sẽ không tự khôi phục nữa. Hãy bấm \"Thử lại\" bên dưới, hoặc \"Thu hồi khung này\".",
        "pane_rescue_needs_user": "⚠️ Khung \"{pane}\" đã dừng ({why}) và cần bạn xử lý.",
        "pane_rescue_suggest_close": "💤 CLI của khung \"{pane}\" đã kết thúc và công việc có vẻ đã xong. Hãy bấm \"Thu hồi khung này\" nếu không cần nữa, hoặc \"Khôi phục\" để giữ lại.",
        "pane_rescue_missed": ", kèm {count} tin nhắn bị lỡ",
        "routing_fallback": "ℹ️ Khung \"{pane}\" ({category}) đã mở bằng phương án dự phòng {used} vì không dùng được {skipped}",
        "mcp_endpoint_down": "⚠️ Dịch vụ công cụ của Navide không phản hồi, và việc tự khởi động lại không khôi phục được. Các khung vẫn đang chạy. Hãy bấm \"Khởi động lại dịch vụ công cụ\" bên dưới; nếu vẫn không được, hãy thu hồi khung bị ảnh hưởng rồi mở khung mới",
        "mcp_endpoint_down_late": "⚠️ Dịch vụ công cụ của Navide không phản hồi, và việc tự khởi động lại không khôi phục được. Các khung vẫn đang chạy. Gửi /restart_tools để khởi động lại; nếu vẫn không được, hãy thu hồi khung bị ảnh hưởng rồi mở khung mới",
        "app_unresponsive": "⚠️ Cửa sổ Navide đã không phản hồi khoảng {minutes} phút. Nhiều khả năng macOS đã tạm dừng nó khi hết bộ nhớ hoặc swap; backend, các khung và CLI vẫn đang chạy. Hãy thử: 1) trên máy Mac này, nếu có cửa sổ \"Hệ thống của bạn đã hết bộ nhớ ứng dụng\" hoặc Buộc thoát (⌥⌘Esc), chọn Navide rồi bấm Tiếp tục; 2) giải phóng bộ nhớ bằng cách thu hồi các khung nhàn rỗi đã xong việc và đóng các tab trình duyệt không cần; 3) nếu vẫn không phản hồi, hãy thoát rồi mở lại Navide (các khung giữ nguyên phiên và có thể tiếp tục)",
        "resource_critical": "🚨 Máy tính này sắp hết bộ nhớ (nguy cấp): còn trống {available}/{total}, swap đã dùng {swap}, tải {load}. Ở trạng thái này macOS có thể tạm dừng các ứng dụng như Navide. Các pane dùng nhiều bộ nhớ nhất:\n{panes}\nĐể giải phóng bộ nhớ, hãy bấm \"Thu hồi pane nhàn rỗi\" bên dưới (thẻ và phiên được giữ lại; bấm một lần là mở lại).",
        "resource_reclaim_button": "Thu hồi pane nhàn rỗi",
        "resource_reclaimed": "✅ Đã thu hồi {count} pane nhàn rỗi: {names}",
        "resource_reclaim_none": "Hiện không có pane nhàn rỗi nào để thu hồi.",
        "chat_reclaim_skipped": "Đã bỏ qua {count}: {reasons}",
        "resource_reclaim_unavailable": "Chưa thể thu hồi pane từ đây. Hãy thu hồi các pane đã xong việc trong Navide.",
        "resource_reclaim_skipped": "Bỏ qua {count}: {reasons}",
        "reclaim_skip_scheduled": "{count} được lịch chạy dùng",
        "reclaim_skip_background": "{count} vẫn đang chạy tác vụ",
        "reclaim_skip_changed": "{count} vừa bắt đầu làm việc",
        "reclaim_skip_separator": ", ",
        "disk_low": "💽 Sắp hết dung lượng đĩa: ổ đĩa chứa {path} chỉ còn trống {free} (trên {total}), thấp hơn mức cảnh báo {threshold}. Khi đầy, các pane và ứng dụng có thể không lưu được tệp hoặc bị treo. Navide không xóa gì cả; hãy tự dọn những tệp không còn cần.",
        "disk_low_growth": "Các thư mục trong thư mục tạm tăng nhiều nhất gần đây:\n{folders}",
        "disk_recovered": "✅ Dung lượng đĩa đã trở lại: ổ đĩa chứa {path} hiện còn trống {free}.",
        "resource_reclaim_failed": "⚠️ Lần này chưa thu hồi được pane nhàn rỗi; hãy bấm lại sau ít phút",
        "resource_reclaim_busy": "⏳ Navide đang thu hồi pane nhàn rỗi; hãy bấm lại sau ít phút",
        "resource_reclaim_confirm": "Đóng {count} pane nhàn rỗi ngay bây giờ?",
        "resource_reclaim_confirm_one": "Đóng {count} pane nhàn rỗi ngay bây giờ?",
        "resource_reclaim_yes": "Đồng ý",
        "resource_reclaim_no": "Hủy",
        "resource_reclaim_cancelled": "Đã hủy. Không thu hồi pane nào.",
        "app_unresponsive_reclaimable": "Các pane có thể thu hồi:\n{panes}",
        "plugins_rule_R3": "nó lỗi liên tục hoặc khởi động lại nhiều lần",
        "plugins_rule_R4": "nó dùng tài nguyên vượt ngưỡng",
        "plugins_rule_R5": "nó thông báo cho khung agent quá thường xuyên",
    },
}
# A rescue notice's reasons, keyed by the window's problem names (the
# renderer's rescue.problem.*), so the whole notice is in one language.
RESCUE_PROBLEMS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "exited": "CLI 已退出",
        "still-starting": "還在啟動",
        "account-dialog": "帳號選單",
        "limit-menu": "額度用完選單",
        "login-expired": "登入過期",
        "wrong-account": "帳號不對",
        "queue-stuck": "訊息送不進去",
        "update-prompt": "更新提示",
        "trust-folder": "信任資料夾提示",
        "hung-busy": "很久沒有輸出",
        "quota": "額度用完，等重置",
        "resume-menu": "停在選單等回答",
        "session-choice": "有較新的對話要選",
        "session-not-switched": "選好的對話還沒換過去，有訊息在排隊",
    },
    "en-US": {
        "exited": "CLI has exited",
        "still-starting": "Still starting",
        "account-dialog": "Account prompt",
        "limit-menu": "Usage limit menu",
        "login-expired": "Login expired",
        "wrong-account": "Wrong account",
        "queue-stuck": "Messages not delivered",
        "update-prompt": "Update prompt",
        "trust-folder": "Folder trust prompt",
        "hung-busy": "No output for a long time",
        "quota": "Out of usage, waiting for reset",
        "resume-menu": "Stopped on a menu, waiting for an answer",
        "session-choice": "A newer conversation to choose",
        "session-not-switched": "Not switched to the chosen conversation yet, messages are queued",
    },
    "ja-JP": {
        "exited": "CLI が終了",
        "still-starting": "起動中",
        "account-dialog": "アカウント選択画面",
        "limit-menu": "使用量上限メニュー",
        "login-expired": "ログイン期限切れ",
        "wrong-account": "アカウント違い",
        "queue-stuck": "メッセージが届かない",
        "update-prompt": "更新の案内",
        "trust-folder": "フォルダ信頼の確認",
        "hung-busy": "長時間出力なし",
        "quota": "使用量切れ、リセット待ち",
        "resume-menu": "メニューで回答待ち",
        "session-choice": "新しい会話の選択が必要",
        "session-not-switched": "選んだ会話にまだ切り替わっておらず、メッセージが順番待ち中",
    },
    "zh-CN": {
        "exited": "CLI 已退出",
        "still-starting": "还在启动",
        "account-dialog": "账号选单",
        "limit-menu": "额度用完选单",
        "login-expired": "登录过期",
        "wrong-account": "账号不对",
        "queue-stuck": "消息送不进去",
        "update-prompt": "更新提示",
        "trust-folder": "信任文件夹提示",
        "hung-busy": "很久没有输出",
        "quota": "额度用完，等重置",
        "resume-menu": "停在菜单等回答",
        "session-choice": "有较新的对话要选",
        "session-not-switched": "选好的对话还没换过去，有消息在排队",
    },
    "ko-KR": {
        "exited": "CLI 종료됨",
        "still-starting": "시작 중",
        "account-dialog": "계정 선택 화면",
        "limit-menu": "사용 한도 메뉴",
        "login-expired": "로그인 만료",
        "wrong-account": "다른 계정",
        "queue-stuck": "메시지 전달 안 됨",
        "update-prompt": "업데이트 안내",
        "trust-folder": "폴더 신뢰 확인",
        "hung-busy": "오랫동안 출력 없음",
        "quota": "사용량 소진, 초기화 대기",
        "resume-menu": "메뉴에서 응답 대기 중",
        "session-choice": "더 새로운 대화 선택 필요",
        "session-not-switched": "선택한 대화로 아직 전환되지 않았고 메시지가 대기열에 있음",
    },
    "es-ES": {
        "exited": "La CLI se cerró",
        "still-starting": "Todavía iniciando",
        "account-dialog": "Aviso de cuenta",
        "limit-menu": "Menú de límite de uso",
        "login-expired": "Sesión caducada",
        "wrong-account": "Cuenta equivocada",
        "queue-stuck": "Mensajes sin entregar",
        "update-prompt": "Aviso de actualización",
        "trust-folder": "Aviso de confianza en la carpeta",
        "hung-busy": "Sin salida desde hace mucho",
        "quota": "Sin uso disponible, esperando el reinicio",
        "resume-menu": "Detenido en un menú, esperando respuesta",
        "session-choice": "Hay una conversación más reciente por elegir",
        "session-not-switched": "Aún no se ha cambiado a la conversación elegida y hay mensajes en cola",
    },
    "fr-FR": {
        "exited": "La CLI s’est fermée",
        "still-starting": "Démarrage en cours",
        "account-dialog": "Invite de compte",
        "limit-menu": "Menu de limite d’utilisation",
        "login-expired": "Connexion expirée",
        "wrong-account": "Mauvais compte",
        "queue-stuck": "Messages non remis",
        "update-prompt": "Invite de mise à jour",
        "trust-folder": "Invite de confiance du dossier",
        "hung-busy": "Aucune sortie depuis longtemps",
        "quota": "Quota épuisé, en attente de réinitialisation",
        "resume-menu": "Arrêté sur un menu, en attente d’une réponse",
        "session-choice": "Une conversation plus récente à choisir",
        "session-not-switched": "Le passage à la conversation choisie n’est pas encore fait, des messages sont en file d’attente",
    },
    "de-DE": {
        "exited": "CLI wurde beendet",
        "still-starting": "Startet noch",
        "account-dialog": "Konto-Abfrage",
        "limit-menu": "Menü zum Nutzungslimit",
        "login-expired": "Anmeldung abgelaufen",
        "wrong-account": "Falsches Konto",
        "queue-stuck": "Nachrichten nicht zugestellt",
        "update-prompt": "Update-Hinweis",
        "trust-folder": "Ordner-Vertrauensabfrage",
        "hung-busy": "Lange keine Ausgabe",
        "quota": "Kontingent aufgebraucht, warte auf Zurücksetzung",
        "resume-menu": "Wartet im Menü auf eine Antwort",
        "session-choice": "Ein neueres Gespräch steht zur Auswahl",
        "session-not-switched": "Noch nicht zum ausgewählten Gespräch gewechselt, Nachrichten in der Warteschlange",
    },
    "pt-BR": {
        "exited": "A CLI foi encerrada",
        "still-starting": "Ainda iniciando",
        "account-dialog": "Aviso de conta",
        "limit-menu": "Menu de limite de uso",
        "login-expired": "Login expirado",
        "wrong-account": "Conta errada",
        "queue-stuck": "Mensagens não entregues",
        "update-prompt": "Aviso de atualização",
        "trust-folder": "Aviso de confiança na pasta",
        "hung-busy": "Sem saída há muito tempo",
        "quota": "Sem uso disponível, aguardando o reinício",
        "resume-menu": "Parado em um menu, aguardando resposta",
        "session-choice": "Há uma conversa mais recente para escolher",
        "session-not-switched": "Ainda não mudou para a conversa escolhida, há mensagens na fila",
    },
    "ru-RU": {
        "exited": "CLI завершился",
        "still-starting": "Ещё запускается",
        "account-dialog": "Запрос аккаунта",
        "limit-menu": "Меню лимита использования",
        "login-expired": "Вход истёк",
        "wrong-account": "Не тот аккаунт",
        "queue-stuck": "Сообщения не доставлены",
        "update-prompt": "Предложение обновления",
        "trust-folder": "Запрос доверия к папке",
        "hung-busy": "Давно нет вывода",
        "quota": "Лимит исчерпан, ждём сброса",
        "resume-menu": "Остановлен на меню, ждёт ответа",
        "session-choice": "Есть более новый разговор, нужно выбрать",
        "session-not-switched": "Переход к выбранному разговору ещё не выполнен, сообщения в очереди",
    },
    "vi-VN": {
        "exited": "CLI đã thoát",
        "still-starting": "Đang khởi động",
        "account-dialog": "Hộp chọn tài khoản",
        "limit-menu": "Menu giới hạn sử dụng",
        "login-expired": "Đăng nhập hết hạn",
        "wrong-account": "Sai tài khoản",
        "queue-stuck": "Tin nhắn chưa gửi được",
        "update-prompt": "Thông báo cập nhật",
        "trust-folder": "Hỏi tin cậy thư mục",
        "hung-busy": "Lâu không có đầu ra",
        "quota": "Hết hạn mức, chờ đặt lại",
        "resume-menu": "Dừng ở menu, chờ trả lời",
        "session-choice": "Có hội thoại mới hơn cần chọn",
        "session-not-switched": "Chưa chuyển sang hội thoại đã chọn, có tin nhắn đang xếp hàng",
    },
}
RESCUE_PROBLEM_SEPARATOR: dict[str, str] = {
    "zh-TW": "、",
    "en-US": ", ",
    "ja-JP": "、",
    "zh-CN": "、",
    "ko-KR": ", ",
    "es-ES": ", ",
    "fr-FR": ", ",
    "de-DE": ", ",
    "pt-BR": ", ",
    "ru-RU": ", ",
    "vi-VN": ", ",
}

# Why a reclaim the chat asked for kept a pane (0.2.59 Q10), in the order
# they are listed; reclaim_skipped_text groups the guards below into these.
RECLAIM_SKIP_REASONS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "in_use": "正在使用中",
        "recent": "剛才還有輸出",
        "new": "剛開不久",
        "queued": "還有訊息要送進去",
        "background": "還有背景工作",
        "scheduled": "排程會用到",
        "awaiting": "正在等其他分格回覆",
        "no_resume": "沒辦法接回原本的對話",
        "other": "暫時不能回收",
    },
    "en-US": {
        "in_use": "in use",
        "recent": "had output just now",
        "new": "just opened",
        "queued": "messages still waiting to go in",
        "background": "background work still running",
        "scheduled": "a schedule uses it",
        "awaiting": "waiting for another pane's reply",
        "no_resume": "can't pick up its conversation again",
        "other": "can't be reclaimed right now",
    },
    "ja-JP": {
        "in_use": "使用中",
        "recent": "ついさっきまで出力あり",
        "new": "開いたばかり",
        "queued": "送る予定のメッセージあり",
        "background": "バックグラウンドの作業あり",
        "scheduled": "スケジュールで使う",
        "awaiting": "他のペインの返信待ち",
        "no_resume": "元の会話に戻れない",
        "other": "今は回収できない",
    },
    "zh-CN": {
        "in_use": "正在使用中",
        "recent": "刚才还有输出",
        "new": "刚打开不久",
        "queued": "还有消息要送进去",
        "background": "还有后台工作",
        "scheduled": "定时任务会用到",
        "awaiting": "正在等其他分格回复",
        "no_resume": "无法接回原来的对话",
        "other": "暂时不能回收",
    },
    "ko-KR": {
        "in_use": "사용 중",
        "recent": "방금 출력이 있었음",
        "new": "방금 열림",
        "queued": "보낼 메시지가 남아 있음",
        "background": "백그라운드 작업 진행 중",
        "scheduled": "예약 작업에서 사용",
        "awaiting": "다른 pane의 답장을 기다리는 중",
        "no_resume": "원래 대화로 돌아갈 수 없음",
        "other": "지금은 회수할 수 없음",
    },
    "es-ES": {
        "in_use": "en uso",
        "recent": "tuvo salida hace un momento",
        "new": "recién abierto",
        "queued": "mensajes aún por entregar",
        "background": "trabajo en segundo plano en curso",
        "scheduled": "lo usa una programación",
        "awaiting": "esperando la respuesta de otro panel",
        "no_resume": "no puede retomar su conversación",
        "other": "no se puede recuperar ahora",
    },
    "fr-FR": {
        "in_use": "en cours d'utilisation",
        "recent": "a affiché quelque chose à l'instant",
        "new": "vient d'être ouvert",
        "queued": "messages encore en attente",
        "background": "travail en arrière-plan en cours",
        "scheduled": "utilisé par une planification",
        "awaiting": "attend la réponse d'un autre panneau",
        "no_resume": "ne peut pas reprendre sa conversation",
        "other": "impossible à récupérer pour l'instant",
    },
    "de-DE": {
        "in_use": "in Benutzung",
        "recent": "hatte gerade noch Ausgabe",
        "new": "gerade erst geöffnet",
        "queued": "Nachrichten warten noch auf Zustellung",
        "background": "Hintergrundarbeit läuft noch",
        "scheduled": "wird von einem Zeitplan genutzt",
        "awaiting": "wartet auf die Antwort eines anderen Bereichs",
        "no_resume": "kann sein Gespräch nicht fortsetzen",
        "other": "gerade nicht zurückholbar",
    },
    "pt-BR": {
        "in_use": "em uso",
        "recent": "teve saída agora há pouco",
        "new": "acabou de abrir",
        "queued": "mensagens ainda esperando entrega",
        "background": "trabalho em segundo plano em andamento",
        "scheduled": "usado por um agendamento",
        "awaiting": "esperando a resposta de outro painel",
        "no_resume": "não consegue retomar a conversa",
        "other": "não pode ser recuperado agora",
    },
    "ru-RU": {
        "in_use": "используется",
        "recent": "только что был вывод",
        "new": "только что открыта",
        "queued": "ещё есть сообщения на доставку",
        "background": "идёт фоновая работа",
        "scheduled": "нужна для расписания",
        "awaiting": "ждёт ответа другой панели",
        "no_resume": "не может вернуться к разговору",
        "other": "сейчас нельзя освободить",
    },
    "vi-VN": {
        "in_use": "đang được dùng",
        "recent": "vừa có đầu ra",
        "new": "mới mở",
        "queued": "còn tin nhắn chờ gửi vào",
        "background": "còn công việc chạy nền",
        "scheduled": "lịch hẹn sẽ dùng đến",
        "awaiting": "đang chờ pane khác trả lời",
        "no_resume": "không thể nối lại cuộc trò chuyện",
        "other": "tạm thời chưa thu hồi được",
    },
}

# The guard that kept a pane (lib/idleReclaim.ts reclaimBlockedBy, the window's
# live-work hold, auto_reclaim's own) -> its reason above; anything else is "other".
RECLAIM_SKIP_CATEGORY: dict[str, str] = {
    "focused": "in_use", "not-idle": "in_use", "mid-turn": "in_use", "has-draft": "in_use",
    "loop-active": "in_use", "rebuilding": "in_use", "restoring": "in_use", "preparing": "in_use",
    "injecting": "in_use", "spawn-report-pending": "in_use", "manager-routing": "in_use",
    "global-manager-routing": "in_use", "stage-watched": "in_use", "changed": "in_use",
    "too-recent": "recent", "never-touched": "new", "just-reopened": "new",
    "has-queued-messages": "queued",
    "live-children": "background", "screen-shells": "background", "probe-unreadable": "background",
    "background": "background",
    "scheduled": "scheduled",
    "awaiting-reply": "awaiting",
    "no-resume-id": "no_resume", "ended": "no_resume",
}

DEFAULT_LANGUAGE = "zh-TW"


def text(lang: str, key: str, **kw: Any) -> str:
    return STRINGS.get(lang, STRINGS[DEFAULT_LANGUAGE])[key].format(**kw)


def rescue_problems_text(lang: str, problems: list[str]) -> str:
    """A rescue's problems in ``lang``; empty when one has no label there."""
    problems = [p for p in problems if p != "open-elsewhere"]  # has its own notice (pane_rescue.notice_text)
    labels = RESCUE_PROBLEMS.get(lang, RESCUE_PROBLEMS[DEFAULT_LANGUAGE])
    if not problems or any(p not in labels for p in problems):
        return ""
    sep = RESCUE_PROBLEM_SEPARATOR.get(lang, RESCUE_PROBLEM_SEPARATOR[DEFAULT_LANGUAGE])
    return sep.join(labels[p] for p in problems)


def reclaim_skipped_text(lang: str, skipped: list[dict[str, Any]]) -> str:
    """The line a reclaim answer adds for the panes it kept, "Skipped 3: in use 2,
    had output just now 1"; empty when it kept none. A row is one pane, or
    ``count`` panes when it has one ({reason, count}, as "reclaim now" sums)."""
    if not skipped:
        return ""
    labels = RECLAIM_SKIP_REASONS.get(lang, RECLAIM_SKIP_REASONS[DEFAULT_LANGUAGE])
    counts: dict[str, int] = {}
    for row in skipped:
        cat = RECLAIM_SKIP_CATEGORY.get(str(row.get("reason") or ""), "other")
        counts[cat] = counts.get(cat, 0) + int(row.get("count") or 1)
    sep = RESCUE_PROBLEM_SEPARATOR.get(lang, RESCUE_PROBLEM_SEPARATOR[DEFAULT_LANGUAGE])
    reasons = sep.join(f"{labels[c]} {counts[c]}" for c in labels if c in counts)
    return text(lang, "chat_reclaim_skipped", count=sum(counts.values()), reasons=reasons)


def strip_mention(body: str, identity: str = "") -> str:
    """``body`` without a leading Slack/Discord mention (``<@U123>``) or the bot's own
    ``@name`` (``identity``), so a command addressed to the bot reads as typed."""
    rest = _MENTION_RE.sub("", (body or "").strip()).strip()
    name = identity.lstrip("@").lower()
    if name and rest.lower().startswith("@" + name) and rest[len(name) + 1:len(name) + 2] in ("", " ", "\n"):
        rest = rest[len(name) + 1:].strip()
    return rest


def is_menu_command(body: str, identity: str = "") -> bool:
    """``/menu`` or a bare ``/start`` (Telegram's first contact, when it carries no link
    code), optionally ``@bot``-addressed or after a leading mention. A command addressed
    to another bot (``/menu@other``) is not ours."""
    return menu_scope(body, identity) == "all"


# The commands that open a quick menu, and which of its groups each one lists.
_MENU_SCOPES = {"/menu": "all", "/start": "all", "/prompts": "p", "/skills": "s", "/mcp": "mcp"}


def menu_scope(body: str, identity: str = "") -> str | None:
    """``"all"`` for ``/menu`` (as ``is_menu_command``), ``"p"`` for ``/prompts``, ``"s"``
    for ``/skills``, ``"mcp"`` for ``/mcp``; None for anything else, a command addressed
    to another bot included."""
    rest = strip_mention(body, identity)
    if not rest.startswith("/") or " " in rest:
        return None
    head, _, bot = rest.partition("@")
    if bot and identity and bot.lower() != identity.lstrip("@").lower():
        return None
    return _MENU_SCOPES.get(head.lower())


def menu_pick(body: str, identity: str = "") -> int | None:
    """The number in ``/menu <n>``: an item of the text menu a platform without buttons got."""
    return _pick(_PICK_RE, body, identity)


def mcp_pick(body: str, identity: str = "") -> int | None:
    """The number in ``/mcp <n>``: a server of the text ``/mcp`` list."""
    return _pick(_MCP_PICK_RE, body, identity)


def scoped_pick(body: str, identity: str = "") -> tuple[str, int] | None:
    """``("p", n)`` for ``/prompts <n>``, ``("s", n)`` for ``/skills <n>``: an item of
    that command's text menu."""
    for scope, pattern in _SCOPED_PICK_RES.items():
        n = _pick(pattern, body, identity)
        if n is not None:
            return scope, n
    return None


def _pick(pattern: re.Pattern[str], body: str, identity: str) -> int | None:
    m = pattern.match(strip_mention(body, identity))
    if m is None or (m.group(1) and identity and m.group(1).lower() != identity.lstrip("@").lower()):
        return None
    n = int(m.group(2))
    return n if n > 0 else None


def mcp_cli_detail(lang: str, row: dict[str, Any], agent_key: str) -> str:
    """One of the CLI's own servers: allowlisted fields only (see mcp_menu)."""
    return "\n".join([
        f"🔌 {row['name']}",
        f"{agent_key} · {row['transport']} · {text(lang, 'mcp_on' if row['enabled'] else 'mcp_off')}"
        f" · {text(lang, 'mcp_valid' if row['valid'] else 'mcp_invalid')}",
        text(lang, "mcp_source", source=row["source"]),
        text(lang, "mcp_cli_note"),
    ])


def mcp_navide_detail(lang: str, row: dict[str, Any], tools: list[str] | None) -> str:
    """One of Navide's servers and its tool names; ``tools`` None: tools/list timed out."""
    lines = [f"🧭 {row['name']}", text(lang, "mcp_navide_note"), _mcp_status(lang, row["status"])]
    if row["status"] == "connected":
        if tools is None:
            lines.append(text(lang, "mcp_timeout"))
        elif not tools:
            lines.append(text(lang, "mcp_no_tools"))
        else:
            lines.append(text(lang, "mcp_tools_title", count=len(tools)))
            lines += ["• " + _clip(t, 64) for t in tools[:MCP_TOOLS_SHOWN]]
            if len(tools) > MCP_TOOLS_SHOWN:
                lines.append(text(lang, "mcp_more", count=len(tools) - MCP_TOOLS_SHOWN))
    return "\n".join(lines)


def _mcp_status(lang: str, status: str) -> str:
    return text(lang, "mcp_timeout" if status == "timeout" else f"mcp_status_{status}")


def parse_callback(data: str) -> tuple[str, str] | None:
    m = _CALLBACK_RE.match(data or "")
    return (m.group(1), m.group(2)) if m else None


def skill_command(agent_key: str, name: str) -> str:
    return SKILL_INVOCATION[agent_key].format(name=name)


def agent_skills(store: Any, agent_key: str) -> list[str]:
    """Skill names ``agent_key`` can run: shared ones routed to it (all of them for a CLI
    that reads the shared root itself), its own native ones, and natives delivered to it."""
    if agent_key not in SKILL_INVOCATION:
        return []
    listing = store.list_skills()
    agent = next((a for a in listing.get("agents") or [] if a.get("key") == agent_key), {})
    shared = [s for s in listing.get("skills") or [] if s.get("valid")]
    names: list[str] = []
    if agent.get("reads_shared_root"):
        names += [str(s["name"]) for s in shared]
    elif agent.get("state") == "wired":
        routed = set(store.targets_for(agent_key))
        names += [str(s["name"]) for s in shared if s["name"] in routed]
    delivered = set(store.native_targets_for(agent_key))
    names += [
        str(n["name"]) for n in listing.get("native") or []
        if n.get("valid") and (n.get("owner_agent") == agent_key or n.get("real_path") in delivered)
    ]
    out: list[str] = []
    for name in names:
        if _SKILL_NAME_RE.fullmatch(name) and name not in out:
            out.append(name)
    return sorted(out, key=str.lower)


@dataclass(frozen=True)
class Item:
    kind: str  # "p" | "s" | "n" (a CLI's MCP server) | "m" (Navide's MCP server)
    key: str  # prompt skill id | skill name | MCP server name
    label: str
    line: str = ""  # the /mcp list's line for it; the label when empty


@dataclass
class Menu:
    id: str
    location_key: str
    pane_id: str
    agent_key: str
    lang: str
    title: str
    pages: list[list[list[Item]]]
    skills_supported: bool
    counts: tuple[int, int]
    created: float
    message_id: str = ""
    scope: str = "all"  # "all" (/menu), "p" (/prompts), "s" (/skills) or "mcp" (/mcp)


@dataclass(frozen=True)
class Press:
    menu: Menu
    kind: str  # "p" | "s" | "n" | "m" | "g"
    key: str  # prompt id | skill name | MCP server name | page number
    label: str


@dataclass
class _Token:
    menu_id: str
    kind: str
    key: str
    label: str


def _clip(label: str, limit: int) -> str:
    label = " ".join(label.split())
    return label if len(label) <= limit else label[: limit - 1] + "…"


def _items(menu: Menu) -> list[Item]:
    return [item for page in menu.pages for row in page for item in row]


def _heading(menu: Menu, numbered: bool = False) -> list[str]:
    """The title lines: /menu counts both groups; /prompts and /skills name their one group;
    /mcp lists both of its groups, each under its note (numbered for the text menu)."""
    if menu.scope == "mcp":
        items = _items(menu)
        native = [(n, i) for n, i in enumerate(items, 1) if i.kind == "n"]
        navide = [(n, i) for n, i in enumerate(items, 1) if i.kind == "m"]
        lines = [text(menu.lang, "title_mcp", pane=menu.title)]
        for header, group in ((text(menu.lang, "mcp_cli_group", agent=menu.agent_key or "?", count=len(native)), native),
                              (text(menu.lang, "mcp_navide_group", count=len(navide)), navide)):
            lines.append(header)
            lines += [f"{n}. {i.line}" if numbered else f"• {i.line}" for n, i in group]
        return lines
    if menu.scope != "all":
        return [text(menu.lang, "title_prompts" if menu.scope == "p" else "title_skills", pane=menu.title)]
    lines = [text(menu.lang, "title", pane=menu.title),
             text(menu.lang, "counts", prompts=menu.counts[0], skills=menu.counts[1])]
    if not menu.skills_supported:
        lines.append(text(menu.lang, "no_skill_syntax"))
    return lines


def paginate(prompts: list[Item], skills: list[Item], layout: Layout) -> list[list[list[Item]]]:
    """Rows of ``per_row`` buttons, a group never sharing a row, ``rows`` rows a page."""
    rows = [g[i:i + layout.per_row] for g in (prompts, skills) for i in range(0, len(g), layout.per_row)]
    return [rows[i:i + layout.rows] for i in range(0, len(rows), layout.rows)]


@dataclass
class QuickMenus:
    clock: Callable[[], float] = time.monotonic
    _menus: dict[str, Menu] = field(default_factory=dict)
    _tokens: dict[str, _Token] = field(default_factory=dict)
    _renders: dict[str, list[list[str]]] = field(default_factory=dict)  # menu id -> tokens per render

    def create(self, *, platform: str, location_key: str, pane_id: str, pane_title: str,
               agent_key: str, lang: str, prompts: list[dict[str, Any]], skills: list[str],
               scope: str = "all") -> Menu | None:
        """A menu for this snapshot, or None when it would have no buttons."""
        layout = LAYOUTS.get(platform, DEFAULT_LAYOUT)
        p_items = [Item("p", str(p["id"]), _clip("💬 " + str(p["name"]), layout.label_max)) for p in prompts]
        s_items = [Item("s", name, _clip("🧩 " + name, layout.label_max)) for name in skills]
        if not p_items and not s_items:
            return None
        self._prune()
        menu = Menu(
            id=self._new_key(self._menus), location_key=location_key, pane_id=pane_id,
            agent_key=agent_key, lang=lang, title=pane_title,
            pages=paginate(p_items, s_items, layout), skills_supported=agent_key in SKILL_INVOCATION,
            counts=(len(p_items), len(s_items)), created=self.clock(), scope=scope,
        )
        self._menus[menu.id] = menu
        return menu

    def create_mcp(self, *, platform: str, location_key: str, pane_id: str, pane_title: str,
                   agent_key: str, lang: str, native: list[dict[str, Any]],
                   navide: list[dict[str, Any]]) -> Menu | None:
        """The /mcp list: ``native`` (mcp_menu.native_rows) then ``navide``
        (mcp_menu.navide_rows); only their allowlisted fields are read."""
        layout = LAYOUTS.get(platform, DEFAULT_LAYOUT)
        n_items = [Item("n", str(r["name"]), _clip("🔌 " + str(r["name"]), layout.label_max),
                        f"🔌 {r['name']} · {r['transport']} · {text(lang, 'mcp_on' if r['enabled'] else 'mcp_off')}")
                   for r in native]
        m_items = []
        for r in navide:
            line = f"🧭 {r['name']} · {_mcp_status(lang, str(r['status']))}"
            if r["status"] == "connected" and r["tool_count"] is not None:
                line += " · " + text(lang, "mcp_tool_count", count=r["tool_count"])
            m_items.append(Item("m", str(r["name"]), _clip("🧭 " + str(r["name"]), layout.label_max), line))
        if not n_items and not m_items:
            return None
        self._prune()
        menu = Menu(
            id=self._new_key(self._menus), location_key=location_key, pane_id=pane_id,
            agent_key=agent_key, lang=lang, title=pane_title, pages=paginate(n_items, m_items, layout),
            skills_supported=True, counts=(len(n_items), len(m_items)), created=self.clock(), scope="mcp",
        )
        self._menus[menu.id] = menu
        return menu

    def render(self, menu: Menu, page: int) -> tuple[str, list[list[tuple[str, str]]]]:
        """The message text and button rows for ``page`` (0-based, clamped)."""
        page = max(0, min(page, len(menu.pages) - 1))
        lines = _heading(menu)
        if len(menu.pages) > 1:
            lines[0] += "　" + text(menu.lang, "page", page=page + 1, pages=len(menu.pages))
        rows = [[(item.label, self._mint(menu, item.kind, item.key, item.label)) for item in row]
                for row in menu.pages[page]]
        nav: list[tuple[str, str]] = []
        if page > 0:
            nav.append((text(menu.lang, "prev"), self._mint(menu, "g", str(page - 1), "")))
        if page < len(menu.pages) - 1:
            nav.append((text(menu.lang, "next"), self._mint(menu, "g", str(page + 1), "")))
        if nav:
            rows.append(nav)
        renders = self._renders.setdefault(menu.id, [])
        renders.append([data[len(CALLBACK_PREFIX) + 2:] for row in rows for _, data in row])
        while len(renders) > MAX_RENDERS_PER_MENU:
            for token in renders.pop(0):
                self._tokens.pop(token, None)
        return "\n".join(lines), rows

    def render_text(self, menu: Menu) -> str:
        """The whole menu as numbered lines, for a platform without buttons."""
        if menu.scope == "mcp":
            return "\n".join([*_heading(menu, numbered=True), text(menu.lang, "mcp_pick_hint")])
        lines = _heading(menu)
        lines += [f"{n}. {item.label}" for n, item in enumerate(_items(menu), 1)]
        lines.append(text(menu.lang, {"p": "pick_hint_p", "s": "pick_hint_s"}.get(menu.scope, "pick_hint")))
        return "\n".join(lines)

    def latest(self, location_key: str, mcp: bool = False, scope: str | None = None) -> Menu | None:
        """The newest live menu sent to ``location_key``: an /mcp list when ``mcp``, else
        any other, so ``/menu <n>`` and ``/mcp <n>`` never pick from each other's list;
        only one of ``scope`` ("p" or "s") when given, for ``/prompts <n>``, ``/skills <n>``."""
        now = self.clock()
        live = [m for m in self._menus.values()
                if m.location_key == location_key and now - m.created <= MENU_TTL_S
                and (m.scope == "mcp") == mcp and (scope is None or m.scope == scope)]
        return live[-1] if live else None

    def pick(self, location_key: str, number: int, mcp: bool = False, scope: str | None = None) -> Press | None:
        """Item ``number`` (1-based) of the newest live menu at ``location_key``."""
        menu = self.latest(location_key, mcp, scope)
        items = _items(menu) if menu is not None else []
        if not 0 < number <= len(items):
            return None
        item = items[number - 1]
        return Press(menu, item.kind, item.key, item.label)

    def press(self, kind: str, token: str, location_key: str) -> Press | None:
        """The live press ``token`` stands for, pressed in ``location_key``; None once expired."""
        entry = self._tokens.get(token)
        menu = self._menus.get(entry.menu_id) if entry is not None else None
        if entry is None or menu is None or entry.kind != kind or menu.location_key != location_key:
            return None
        if self.clock() - menu.created > MENU_TTL_S:
            self._drop(menu.id)
            return None
        return Press(menu, entry.kind, entry.key, entry.label)

    def _mint(self, menu: Menu, kind: str, key: str, label: str) -> str:
        token = self._new_key(self._tokens)
        self._tokens[token] = _Token(menu.id, kind, key, label)
        return f"{CALLBACK_PREFIX}{kind}:{token}"

    def _new_key(self, taken: dict[str, Any]) -> str:
        while True:
            key = "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(TOKEN_LENGTH))
            if key not in taken:
                return key

    def _drop(self, menu_id: str) -> None:
        self._menus.pop(menu_id, None)
        self._renders.pop(menu_id, None)
        for token in [t for t, e in self._tokens.items() if e.menu_id == menu_id]:
            del self._tokens[token]

    def _prune(self) -> None:
        now = self.clock()
        for menu in [m for m in self._menus.values() if now - m.created > MENU_TTL_S]:
            self._drop(menu.id)
        while len(self._menus) >= MAX_MENUS:
            self._drop(next(iter(self._menus)))
