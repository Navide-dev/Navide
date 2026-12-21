"""/account in a chat: switch the CLI account the bound pane runs on (0.2.42).

Opened by /account, or by the "switch account" button a usage-limit notice
carries (OPEN_CALLBACK, handled as a typed /account, so whoever presses it
opens a menu of their own). One row per account of the bound pane's CLI with
its remaining quota, the active one ticked; a press switches at once. The
switch is the window's own (ui.accounts.switchFromChannel): the press is the
user's consent, and anything the window would still ask the person at it is
refused and sent there instead.

Reuse (e.g. a one-button "switch back" offer after an automatic switch): call
``AccountMenus.create`` with the rows and the active id, then ``render`` it, or
``render_single`` for one target; a press comes back through ``press`` and is
re-checked against the live active account before anything switches.

Only claude (a hot swap: nothing restarts) and only a direct chat may switch;
a group chat gets the list without buttons. A Telegram client can send any
callback data, so a button carries a random token and nothing else; it counts
only from the chat it was sent to and from the person who opened the menu.
Every render mints fresh tokens and kills the last ones, and a press freezes
the menu, so a button works once; a menu dies after MENU_TTL_S (an offer made
with a ``ttl`` of its own, after that).
"""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import quick_menu
from .text import TEXT_LIMITS
from .. import prompt_skills

CALLBACK_PREFIX = "nv6:"
# The usage-limit notice's button: opens a fresh menu for whoever presses it.
OPEN_CALLBACK = "nv6:open"
WORDS = {"/account", "/accounts"}
TOKEN_ALPHABET = quick_menu.TOKEN_ALPHABET
TOKEN_LENGTH = 10
MENU_TTL_S = 600.0
MAX_MENUS = 200
LABEL_MAX = 34
# A button that also carries a reset time cuts the name shorter, so the time is never cut.
BUTTON_LABEL_MAX = 18
BUTTON_MAX = 60
SWITCH_AGENT = "claude"
DEFAULT_ID = "__default__"
_CALLBACK_RE = re.compile(rf"^nv6:([{TOKEN_ALPHABET}]{{{TOKEN_LENGTH}}})$")
_EMAIL_RE = re.compile(r"([^\s@]{1,3})[^\s@]*@([^\s@]+)")
# The menu's text stays within one Telegram message (4096, less the headroom text.py keeps).
BODY_MAX = TEXT_LIMITS["telegram"]

# When a weekly window resets, in each chat language's own date and time order: the
# pattern and the weekday names Monday first. Fields: mo/d (month, day), HH/MM (24-hour,
# zero-padded), h/ap (12-hour clock), wd (weekday).
_DATE_FORMATS: dict[str, tuple[str, tuple[str, ...]]] = {
    "zh-TW": ("{mo}/{d}（週{wd}）{HH}:{MM}", tuple("一二三四五六日")),
    "zh-CN": ("{mo}/{d}（周{wd}）{HH}:{MM}", tuple("一二三四五六日")),
    "ja-JP": ("{mo}/{d}（{wd}）{HH}:{MM}", tuple("月火水木金土日")),
    "ko-KR": ("{mo}/{d}({wd}) {HH}:{MM}", tuple("월화수목금토일")),
    "en-US": ("{wd} {mo}/{d}, {h}:{MM} {ap}", ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")),
    "es-ES": ("{wd} {d}/{mo}, {HH}:{MM}", ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")),
    "fr-FR": ("{wd} {d}/{mo} à {HH}:{MM}", ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")),
    "de-DE": ("{wd}, {d}.{mo}., {HH}:{MM}", ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")),
    "pt-BR": ("{wd}, {d}/{mo}, {HH}:{MM}", ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")),
    "ru-RU": ("{wd}, {d}.{mo2}, {HH}:{MM}", ("пн", "вт", "ср", "чт", "пт", "сб", "вс")),
    "vi-VN": ("{wd}, {d}/{mo}, {HH}:{MM}", ("T2", "T3", "T4", "T5", "T6", "T7", "CN")),
}
# The short reset time on an account button: (date, clock); the date only when it is not today.
_BUTTON_TIME: dict[str, tuple[str, str]] = {
    "zh-TW": ("{mo}/{d}", "{HH}:{MM}"),
    "zh-CN": ("{mo}/{d}", "{HH}:{MM}"),
    "ja-JP": ("{mo}/{d}", "{HH}:{MM}"),
    "ko-KR": ("{mo}/{d}", "{HH}:{MM}"),
    "en-US": ("{mo}/{d}", "{h}:{MM} {ap}"),
    "es-ES": ("{d}/{mo}", "{HH}:{MM}"),
    "fr-FR": ("{d}/{mo}", "{HH}:{MM}"),
    "de-DE": ("{d}.{mo}.", "{HH}:{MM}"),
    "pt-BR": ("{d}/{mo}", "{HH}:{MM}"),
    "ru-RU": ("{d}.{mo2}", "{HH}:{MM}"),
    "vi-VN": ("{d}/{mo}", "{HH}:{MM}"),
}

STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "open": "🔁 切換帳號",
        "title": "🔁 {agent} 帳號（目前：{current}）\n按一下切換；每個分格下一次請求就會用新帳號",
        "title_pane": "🔁 {agent} 帳號（目前：{current}）\n按一下，只有這一格會換過去",
        "title_group": "🔁 {agent} 帳號（目前：{current}）\n群組聊天室不能切換，請私訊 bot 傳 {cmd}",
        "fixed": "有 {count} 個分格固定在帳號自己的資料夾，切換後不會跟著換",
        "signed_out": "尚未登入",
        "default": "Default（內建）",
        "no_reading": "—",
        "api_key": "API 金鑰，依用量計費",
        "cancel": "✖ 取消",
        "cancelled": "已取消切換帳號。",
        "not_owner": "只有開這份選單的人能按。要切換請自己傳 {cmd}。",
        "expired": "這份選單已過期，或目前帳號已經變了。請重傳 {cmd}。",
        "unsupported": "{agent} 不支援切換帳號。",
        "no_accounts": "{agent} 只有一個帳號，沒有可以切換的。請到 Navide 視窗的「Add / Manage Accounts…」新增。",
        "loading": "{agent} 的帳號清單還在載入，請稍後再試。",
        "no_window": "Navide 視窗沒有回應，沒有切換帳號。",
        "switching": "⏳ 正在把 {agent} 切到 {to}…",
        "ok": "✅ {agent} 已從 {from} 切到 {to}。",
        "ok_signed_out": "⚠️ {agent} 已切到 {to}，但這個帳號沒有可用的登入，Navide 視窗已開始登入流程。",
        "ok_pane": "✅ 這個分格已改用 {to}，其他分格不變。",
        "needs_window": "這次切換需要在 Navide 視窗確認（{code}），沒有切換，請到視窗操作。",
        "confirm_below": "切換到 {to} 之前需要你確認，請看下一則訊息。",
        "failed": "❌ 沒有切換帳號：{error}",
        "audited": "已寫入 Navide Guard 稽核。",
        "list_hint": "回覆 {cmd} <編號> 切換，例如：{cmd} 2",
        "queued": "⏳ 已排入：等 {count} 個分格閒置後，{agent} 會切到 {to}，完成後會再通知。",
        "superseded": "↪ 切到 {to} 的請求已被較新的切換取代，沒有執行。",
        "unavailable": "這個版本還沒接上從聊天室切換帳號，請到 Navide 視窗操作。",
        "needs_user": "這次切換需要你到 Navide 視窗處理（{code}），沒有切換。",
        "model_link": "🧠 切換模型",
        "failover_done": "🔄 額度用完，已自動接續：Claude 從 {from} 換到 {to}。",
        "failover_carry_on": "🔄 已換到另一個帳號，繼續處理。",
        "failover_needs_login": "⚠️ 額度用完，Claude 已自動換到 {to}，但這個帳號沒有可用的登入，請到 Navide 視窗登入。",
        "failover_stuck": "⏸ {agent} 額度用完後的自動接續停住了（{reason}），已經 {minutes} 分鐘沒有處理。請到 Navide 視窗切換帳號；{expires} 後會自動結束這次接續。",
        "failover_stuck_awaiting": "⏸ {agent} 額度用完後的自動接續停住了：分格「{pane}」在等你回答，已經 {minutes} 分鐘。請到那個分格回答，或到 Navide 視窗切換帳號；{expires} 後會自動結束這次接續。",
        "failover_held_unanswered": "⏸ 分格「{pane}」一直沒有回答，已停止等待，留在原帳號。回答後請到 Navide 視窗切換帳號。",
        "failover_held_no_account": "⏸ 沒有可以換過去的帳號，分格「{pane}」留在原帳號。",
        "failover_held_failed": "⚠️ 換號失敗，分格「{pane}」留在原帳號，請到 Navide 視窗手動切換帳號。",
        "failover_stuck_expired": "⌛ {agent} 停住的自動接續已到期結束（{reason}）。下次額度用完時會重新嘗試自動接續。",
        "switch_back": "↩ 改回 {to}",
        "switch_interrupted": "⚠️ 切換帳號時，分格「{pane}」正在進行的那一輪被中斷了。分格已換到 {to} 並接回原本的對話；按下方「繼續」接著做。",
        "switch_interrupted_window": "⚠️ 切換帳號時，分格「{pane}」正在進行的那一輪被中斷了。分格已換到 {to} 並接回原本的對話，請到 Navide 視窗確認要不要繼續。",
        "continue_button": "▶️ 繼續",
        "continue_text": "繼續",
        "scope_all": "範圍：全部分格",
        "scope_pane": "範圍：只換「{pane}」，其他分格不變",
        "to_pane": "📌 改成只換「{pane}」",
        "to_all": "🔁 改成全部分格一起換",
        "follow": "↩ 這一格恢復跟著全部切換",
        "ok_pane_named": "✅ 「{pane}」已改用 {to}，其他分格不變。",
        "ok_follow": "✅ 「{pane}」已恢復跟著全部分格切換。",
        "queued_pane": "⏳ 「{pane}」正在工作，做完這一段就換成 {to}；換好會再通知。",
        "pane_needs_login": "「{to}」還不能只給單一分格使用，需要先在 Navide 視窗登入一次；沒有切換。",
        "q_session": "5 小時剩 {pct}",
        "q_session_reset": "5 小時剩 {pct}（{reset}後重置）",
        "q_weekly": "每週剩 {pct}",
        "q_weekly_reset": "每週剩 {pct}（{when} 重置）",
        "q_model": "{model} 每週剩 {pct}",
        "b_reset": "{when} 重置",
        "b_reset_due": "已重置，待更新",
        "q_unknown": "額度未知",
        "q_in_hm": "{hours} 小時 {minutes} 分",
        "q_in_m": "{minutes} 分",
        "q_sep": "・",
        "q_more": "還有 {count} 個帳號",
    },
    "en-US": {
        "open": "🔁 Switch account",
        "title": "🔁 {agent} accounts (now: {current})\nTap one to switch; every pane uses it from its next request",
        "title_pane": "🔁 {agent} accounts (now: {current})\nTap one to move only this pane",
        "title_group": "🔁 {agent} accounts (now: {current})\nA group chat cannot switch; message the bot directly and send {cmd}",
        "fixed": "{count} pane(s) are fixed to an account's own folder and stay put when you switch",
        "signed_out": "Not signed in",
        "default": "Default (built-in)",
        "no_reading": "—",
        "api_key": "API key, billed per use",
        "cancel": "✖ Cancel",
        "cancelled": "Account switch cancelled.",
        "not_owner": "Only the person who opened this menu can use it. Send {cmd} to open your own.",
        "expired": "This menu expired or the active account changed. Send {cmd} again.",
        "unsupported": "{agent} does not support switching accounts.",
        "no_accounts": "{agent} has only one account, nothing to switch to. Add one under Add / Manage Accounts… in the Navide window.",
        "loading": "{agent}'s account list is still loading; please try again in a moment.",
        "no_window": "The Navide window did not answer; no account was switched.",
        "switching": "⏳ Switching {agent} to {to}…",
        "ok": "✅ {agent} switched from {from} to {to}.",
        "ok_signed_out": "⚠️ {agent} switched to {to}, but that account has no usable sign-in; the Navide window started one.",
        "ok_pane": "✅ This pane now runs on {to}; other panes stay as they were.",
        "needs_window": "This switch needs a confirmation in the Navide window ({code}); nothing was switched. Use the window.",
        "confirm_below": "Switching to {to} needs your confirmation; see the next message.",
        "failed": "❌ No account was switched: {error}",
        "audited": "Recorded in the Navide Guard audit.",
        "list_hint": "Reply {cmd} <number> to switch, e.g. {cmd} 2",
        "queued": "⏳ Queued: {agent} switches to {to} once {count} pane(s) go idle; you will be told when it is done.",
        "superseded": "↪ The switch to {to} was replaced by a newer switch and did not run.",
        "unavailable": "This version cannot switch accounts from a chat yet; use the Navide window.",
        "needs_user": "This switch needs you in the Navide window ({code}); nothing was switched.",
        "model_link": "🧠 Switch model",
        "failover_done": "🔄 Quota ran out, so Navide continued on another account: Claude switched from {from} to {to}.",
        "failover_carry_on": "🔄 Switched to another account; carrying on.",
        "failover_needs_login": "⚠️ Quota ran out and Claude switched to {to}, but that account has no usable sign-in; sign in from the Navide window.",
        "failover_stuck": "⏸ Automatic continuation for {agent} stopped after the quota ran out ({reason}) and has waited {minutes} min. Switch accounts in the Navide window; this run ends on its own in {expires}.",
        "failover_stuck_awaiting": "⏸ Automatic continuation for {agent} is on hold: pane \"{pane}\" is waiting for your answer. It has waited {minutes} min. Answer it in that pane, or switch accounts in the Navide window; this run ends on its own in {expires}.",
        "failover_held_unanswered": "⏸ Pane \"{pane}\" was never answered, so Navide stopped waiting and it stays on its account. After you answer it, switch accounts in the Navide window.",
        "failover_held_no_account": "⏸ No account is available to switch to, so pane \"{pane}\" stays on its account.",
        "failover_held_failed": "⚠️ The account switch failed, so pane \"{pane}\" stays on its account. Switch accounts by hand in the Navide window.",
        "failover_stuck_expired": "⌛ The stopped continuation for {agent} expired ({reason}). The next time the quota runs out, Navide tries to continue automatically again.",
        "switch_back": "↩ Switch back to {to}",
        "switch_interrupted": "⚠️ Switching accounts interrupted the turn pane \"{pane}\" was running. The pane now runs on {to} and resumed its conversation; tap Continue below to pick up where it left off.",
        "switch_interrupted_window": "⚠️ Switching accounts interrupted the turn pane \"{pane}\" was running. The pane now runs on {to} and resumed its conversation; check it in the Navide window and continue if needed.",
        "continue_button": "▶️ Continue",
        "continue_text": "continue",
        "scope_all": "Scope: every pane",
        "scope_pane": "Scope: only \"{pane}\"; other panes stay as they are",
        "to_pane": "📌 Switch only \"{pane}\" instead",
        "to_all": "🔁 Switch every pane instead",
        "follow": "↩ Make this pane follow every switch again",
        "ok_pane_named": "✅ \"{pane}\" now runs on {to}; other panes stay as they were.",
        "ok_follow": "✅ \"{pane}\" follows every account switch again.",
        "queued_pane": "⏳ \"{pane}\" is working; it moves to {to} once this turn ends. You will be told when it is done.",
        "pane_needs_login": "\"{to}\" cannot run a single pane yet: sign it in once in the Navide window. Nothing was switched.",
        "q_session": "5-hour {pct} left",
        "q_session_reset": "5-hour {pct} left (resets in {reset})",
        "q_weekly": "weekly {pct} left",
        "q_weekly_reset": "weekly {pct} left (resets {when})",
        "q_model": "{model} weekly {pct} left",
        "b_reset": "resets {when}",
        "b_reset_due": "reset, awaiting update",
        "q_unknown": "quota unknown",
        "q_in_hm": "{hours} h {minutes} min",
        "q_in_m": "{minutes} min",
        "q_sep": " · ",
        "q_more": "{count} more account(s)",
    },
    "ja-JP": {
        "open": "🔁 アカウント切替",
        "title": "🔁 {agent} アカウント（現在：{current}）\nタップで切り替え。各ペインは次のリクエストから使います",
        "title_pane": "🔁 {agent} アカウント（現在：{current}）\nタップするとこのペインだけ切り替わります",
        "title_group": "🔁 {agent} アカウント（現在：{current}）\nグループでは切り替えできません。bot に直接 {cmd} を送ってください",
        "fixed": "{count} 個のペインはアカウント専用フォルダに固定されており、切り替えても移りません",
        "signed_out": "未ログイン",
        "default": "既定（組み込み）",
        "no_reading": "—",
        "api_key": "API キー（従量課金）",
        "cancel": "✖ キャンセル",
        "cancelled": "アカウントの切り替えをキャンセルしました。",
        "not_owner": "このメニューを開いた人だけが押せます。自分で {cmd} を送ってください。",
        "expired": "このメニューは期限切れか、現在のアカウントが変わりました。{cmd} をもう一度送ってください。",
        "unsupported": "{agent} はアカウントの切り替えに対応していません。",
        "no_accounts": "{agent} のアカウントが 1 つしかなく、切り替え先がありません。Navide の「Add / Manage Accounts…」で追加してください。",
        "loading": "{agent} のアカウント一覧を読み込み中です。少し待ってからもう一度お試しください。",
        "no_window": "Navide のウィンドウが応答しません。アカウントは切り替わっていません。",
        "switching": "⏳ {agent} を {to} に切り替えています…",
        "ok": "✅ {agent} を {from} から {to} に切り替えました。",
        "ok_signed_out": "⚠️ {agent} を {to} に切り替えましたが、このアカウントは使えるログインがありません。Navide のウィンドウでログインを始めました。",
        "ok_pane": "✅ このペインは {to} で動くようになりました。ほかのペインはそのままです。",
        "needs_window": "この切り替えは Navide のウィンドウでの確認が必要です（{code}）。切り替えていません。ウィンドウで操作してください。",
        "confirm_below": "{to} に切り替える前に確認が必要です。次のメッセージを見てください。",
        "failed": "❌ アカウントを切り替えられませんでした：{error}",
        "audited": "Navide Guard の監査に記録しました。",
        "list_hint": "{cmd} <番号> で切り替え。例：{cmd} 2",
        "queued": "⏳ 予約しました：{count} 個のペインが待機状態になったら {agent} を {to} に切り替え、完了したらお知らせします。",
        "superseded": "↪ {to} への切り替えは新しい切り替えに置き換えられ、実行されませんでした。",
        "unavailable": "このバージョンではまだチャットからアカウントを切り替えられません。Navide のウィンドウで操作してください。",
        "needs_user": "この切り替えは Navide のウィンドウでの操作が必要です（{code}）。切り替えていません。",
        "model_link": "🧠 モデル切替",
        "failover_done": "🔄 クォータが切れたため自動で継続しました：Claude を {from} から {to} に切り替えました。",
        "failover_carry_on": "🔄 別のアカウントに切り替えました。続けて処理します。",
        "failover_needs_login": "⚠️ クォータが切れ、Claude は {to} に切り替わりましたが、このアカウントには使えるログインがありません。Navide のウィンドウでログインしてください。",
        "failover_stuck": "⏸ {agent} のクォータ切れ後の自動継続が止まったまま {minutes} 分経過しました（{reason}）。Navide のウィンドウでアカウントを切り替えてください。{expires} 後にこの継続は自動で終了します。",
        "failover_stuck_awaiting": "⏸ {agent} の自動継続が止まっています。ペイン「{pane}」があなたの回答を待っていて、{minutes} 分経過しました。そのペインで回答するか、Navide のウィンドウでアカウントを切り替えてください。{expires} 後にこの継続は自動で終了します。",
        "failover_held_unanswered": "⏸ ペイン「{pane}」に回答がなかったため待機を終了し、元のアカウントのままにしました。回答したら Navide のウィンドウでアカウントを切り替えてください。",
        "failover_held_no_account": "⏸ 切り替えられるアカウントがないため、ペイン「{pane}」は元のアカウントのままです。",
        "failover_held_failed": "⚠️ アカウントの切り替えに失敗したため、ペイン「{pane}」は元のアカウントのままです。Navide のウィンドウで手動で切り替えてください。",
        "failover_stuck_expired": "⌛ 止まっていた {agent} の自動継続は期限切れで終了しました（{reason}）。次にクォータが切れたときは、改めて自動継続を試みます。",
        "switch_back": "↩ {to} に戻す",
        "switch_interrupted": "⚠️ アカウントの切り替えで、ペイン「{pane}」で実行中だったターンが中断されました。ペインは {to} に切り替わり、元の会話を再開しています。下の「続ける」を押すと作業を再開します。",
        "switch_interrupted_window": "⚠️ アカウントの切り替えで、ペイン「{pane}」で実行中だったターンが中断されました。ペインは {to} に切り替わり、元の会話を再開しています。Navide のウィンドウで確認し、必要なら続けてください。",
        "continue_button": "▶️ 続ける",
        "continue_text": "続けて",
        "scope_all": "対象：すべてのペイン",
        "scope_pane": "対象：「{pane}」だけ（ほかのペインはそのまま）",
        "to_pane": "📌 「{pane}」だけ切り替える",
        "to_all": "🔁 すべてのペインを切り替える",
        "follow": "↩ このペインを全体の切り替えに戻す",
        "ok_pane_named": "✅ 「{pane}」は {to} で動くようになりました。ほかのペインはそのままです。",
        "ok_follow": "✅ 「{pane}」は再び全体の切り替えに従います。",
        "queued_pane": "⏳ 「{pane}」は作業中です。このターンが終わると {to} に切り替わり、終わったらお知らせします。",
        "pane_needs_login": "「{to}」はまだ一つのペインだけでは使えません。Navide ウィンドウで一度サインインしてください。切り替えていません。",
        "q_session": "5 時間 残り {pct}",
        "q_session_reset": "5 時間 残り {pct}（{reset}後にリセット）",
        "q_weekly": "週間 残り {pct}",
        "q_weekly_reset": "週間 残り {pct}（{when} にリセット）",
        "q_model": "{model} 週間 残り {pct}",
        "b_reset": "{when} リセット",
        "b_reset_due": "リセット済み・更新待ち",
        "q_unknown": "残量不明",
        "q_in_hm": "{hours} 時間 {minutes} 分",
        "q_in_m": "{minutes} 分",
        "q_sep": "・",
        "q_more": "ほかに {count} 個のアカウント",
    },
    "zh-CN": {
        "open": "🔁 切换账号",
        "title": "🔁 {agent} 账号（当前：{current}）\n点一下切换；每个分格下一次请求就会用新账号",
        "title_pane": "🔁 {agent} 账号（当前：{current}）\n按一下，只有这一格会换过去",
        "title_group": "🔁 {agent} 账号（当前：{current}）\n群组聊天不能切换，请私聊 bot 发送 {cmd}",
        "fixed": "有 {count} 个分格固定在账号自己的文件夹，切换后不会跟着换",
        "signed_out": "尚未登录",
        "default": "Default（内置）",
        "no_reading": "—",
        "api_key": "API 密钥，按用量计费",
        "cancel": "✖ 取消",
        "cancelled": "已取消切换账号。",
        "not_owner": "只有打开这份菜单的人能按。要切换请自己发 {cmd}。",
        "expired": "这份菜单已过期，或当前账号已经变了。请重新发送 {cmd}。",
        "unsupported": "{agent} 不支持切换账号。",
        "no_accounts": "{agent} 只有一个账号，没有可以切换的。请在 Navide 窗口的“Add / Manage Accounts…”添加。",
        "loading": "{agent} 的账号列表还在加载，请稍后再试。",
        "no_window": "Navide 窗口没有响应，没有切换账号。",
        "switching": "⏳ 正在把 {agent} 切到 {to}…",
        "ok": "✅ {agent} 已从 {from} 切到 {to}。",
        "ok_signed_out": "⚠️ {agent} 已切到 {to}，但这个账号没有可用的登录，Navide 窗口已开始登录流程。",
        "ok_pane": "✅ 这个分格已改用 {to}，其他分格不变。",
        "needs_window": "这次切换需要在 Navide 窗口确认（{code}），没有切换，请到窗口操作。",
        "confirm_below": "切换到 {to} 之前需要你确认，请看下一条消息。",
        "failed": "❌ 没有切换账号：{error}",
        "audited": "已写入 Navide Guard 审计。",
        "list_hint": "回复 {cmd} <编号> 切换，例如：{cmd} 2",
        "queued": "⏳ 已排入：等 {count} 个分格空闲后，{agent} 会切到 {to}，完成后会再通知。",
        "superseded": "↪ 切到 {to} 的请求已被较新的切换取代，没有执行。",
        "unavailable": "这个版本还没接上从聊天切换账号，请到 Navide 窗口操作。",
        "needs_user": "这次切换需要你到 Navide 窗口处理（{code}），没有切换。",
        "model_link": "🧠 切换模型",
        "failover_done": "🔄 额度用完，已自动接续：Claude 从 {from} 换到 {to}。",
        "failover_carry_on": "🔄 已换到另一个账号，继续处理。",
        "failover_needs_login": "⚠️ 额度用完，Claude 已自动换到 {to}，但这个账号没有可用的登录，请到 Navide 窗口登录。",
        "failover_stuck": "⏸ {agent} 额度用完后的自动接续停住了（{reason}），已经 {minutes} 分钟没有处理。请到 Navide 窗口切换账号；{expires} 后会自动结束这次接续。",
        "failover_stuck_awaiting": "⏸ {agent} 额度用完后的自动接续停住了：分格「{pane}」在等你回答，已经 {minutes} 分钟。请到那个分格回答，或到 Navide 窗口切换账号；{expires} 后会自动结束这次接续。",
        "failover_held_unanswered": "⏸ 分格「{pane}」一直没有回答，已停止等待，留在原账号。回答后请到 Navide 窗口切换账号。",
        "failover_held_no_account": "⏸ 没有可以换过去的账号，分格「{pane}」留在原账号。",
        "failover_held_failed": "⚠️ 换号失败，分格「{pane}」留在原账号，请到 Navide 窗口手动切换账号。",
        "failover_stuck_expired": "⌛ {agent} 停住的自动接续已到期结束（{reason}）。下次额度用完时会重新尝试自动接续。",
        "switch_back": "↩ 改回 {to}",
        "switch_interrupted": "⚠️ 切换账号时，窗格「{pane}」正在进行的那一轮被中断了。窗格已换到 {to} 并接回原来的对话；点下方「继续」接着做。",
        "switch_interrupted_window": "⚠️ 切换账号时，窗格「{pane}」正在进行的那一轮被中断了。窗格已换到 {to} 并接回原来的对话，请到 Navide 窗口确认是否继续。",
        "continue_button": "▶️ 继续",
        "continue_text": "继续",
        "scope_all": "范围：全部分格",
        "scope_pane": "范围：只换“{pane}”，其他分格不变",
        "to_pane": "📌 改成只换“{pane}”",
        "to_all": "🔁 改成全部分格一起换",
        "follow": "↩ 这一格恢复跟着全部切换",
        "ok_pane_named": "✅ “{pane}”已改用 {to}，其他分格不变。",
        "ok_follow": "✅ “{pane}”已恢复跟着全部分格切换。",
        "queued_pane": "⏳ “{pane}”正在工作，做完这一段就换成 {to}；换好会再通知。",
        "pane_needs_login": "“{to}”还不能只给单一分格使用，需要先在 Navide 窗口登录一次；没有切换。",
        "q_session": "5 小时剩 {pct}",
        "q_session_reset": "5 小时剩 {pct}（{reset}后重置）",
        "q_weekly": "每周剩 {pct}",
        "q_weekly_reset": "每周剩 {pct}（{when} 重置）",
        "q_model": "{model} 每周剩 {pct}",
        "b_reset": "{when} 重置",
        "b_reset_due": "已重置，待更新",
        "q_unknown": "额度未知",
        "q_in_hm": "{hours} 小时 {minutes} 分",
        "q_in_m": "{minutes} 分",
        "q_sep": "・",
        "q_more": "还有 {count} 个账号",
    },
    "ko-KR": {
        "open": "🔁 계정 전환",
        "title": "🔁 {agent} 계정 (현재: {current})\n눌러서 전환하면 모든 창이 다음 요청부터 사용해요",
        "title_pane": "🔁 {agent} 계정 (현재: {current})\n누르면 이 창만 바뀌어요",
        "title_group": "🔁 {agent} 계정 (현재: {current})\n그룹 채팅에서는 전환할 수 없어요. bot에게 직접 {cmd}를 보내 주세요",
        "fixed": "{count}개 창은 계정 전용 폴더에 고정되어 있어 전환해도 그대로예요",
        "signed_out": "로그인 안 됨",
        "default": "기본값(기본 제공)",
        "no_reading": "—",
        "api_key": "API 키, 사용량 과금",
        "cancel": "✖ 취소",
        "cancelled": "계정 전환을 취소했어요.",
        "not_owner": "이 메뉴를 연 사람만 누를 수 있어요. 직접 {cmd}를 보내 주세요.",
        "expired": "메뉴가 만료되었거나 현재 계정이 바뀌었어요. {cmd}를 다시 보내 주세요.",
        "unsupported": "{agent}은(는) 계정 전환을 지원하지 않아요.",
        "no_accounts": "{agent} 계정이 하나뿐이라 전환할 곳이 없어요. Navide 창의 Add / Manage Accounts…에서 추가하세요.",
        "loading": "{agent} 계정 목록을 아직 불러오는 중이에요. 잠시 후 다시 시도하세요.",
        "no_window": "Navide 창이 응답하지 않아 계정을 전환하지 않았어요.",
        "switching": "⏳ {agent}를 {to}(으)로 전환하는 중…",
        "ok": "✅ {agent}를 {from}에서 {to}(으)로 전환했어요.",
        "ok_signed_out": "⚠️ {agent}를 {to}(으)로 전환했지만 이 계정에 사용할 수 있는 로그인이 없어 Navide 창에서 로그인을 시작했어요.",
        "ok_pane": "✅ 이 창은 이제 {to}(으)로 실행돼요. 다른 창은 그대로예요.",
        "needs_window": "이 전환은 Navide 창에서 확인이 필요해요({code}). 전환하지 않았어요. 창에서 해 주세요.",
        "confirm_below": "{to}(으)로 전환하기 전에 확인이 필요해요. 다음 메시지를 확인하세요.",
        "failed": "❌ 계정을 전환하지 못했어요: {error}",
        "audited": "Navide Guard 감사 기록에 남겼어요.",
        "list_hint": "{cmd} <번호>로 답하면 전환돼요. 예: {cmd} 2",
        "queued": "⏳ 예약됨: {count}개 창이 유휴 상태가 되면 {agent}를 {to}(으)로 전환하고, 끝나면 알려 드려요.",
        "superseded": "↪ {to}(으)로의 전환은 더 새로운 전환으로 대체되어 실행되지 않았어요.",
        "unavailable": "이 버전은 아직 채팅에서 계정을 전환할 수 없어요. Navide 창에서 해 주세요.",
        "needs_user": "이 전환은 Navide 창에서 처리해야 해요({code}). 전환하지 않았어요.",
        "model_link": "🧠 모델 전환",
        "failover_done": "🔄 할당량이 소진되어 자동으로 이어갑니다: Claude를 {from}에서 {to}(으)로 전환했습니다.",
        "failover_carry_on": "🔄 다른 계정으로 전환했어요. 계속 진행할게요.",
        "failover_needs_login": "⚠️ 할당량이 소진되어 Claude가 {to}(으)로 전환됐지만 이 계정에 사용할 수 있는 로그인이 없습니다. Navide 창에서 로그인하세요.",
        "failover_stuck": "⏸ {agent} 할당량 소진 후 자동 이어가기가 멈춘 지 {minutes}분이 지났습니다({reason}). Navide 창에서 계정을 전환하세요. {expires} 후 이번 이어가기는 자동으로 종료됩니다.",
        "failover_stuck_awaiting": "⏸ {agent} 자동 이어가기가 멈췄어요. pane \"{pane}\"이(가) 답변을 기다린 지 {minutes}분이 지났어요. 그 pane에서 답하거나 Navide 창에서 계정을 전환하세요. {expires} 후에는 이번 이어가기가 자동으로 끝나요.",
        "failover_held_unanswered": "⏸ pane \"{pane}\"에 답이 없어 기다리기를 멈췄고, 원래 계정에 그대로 두었어요. 답한 뒤 Navide 창에서 계정을 전환하세요.",
        "failover_held_no_account": "⏸ 전환할 수 있는 계정이 없어 pane \"{pane}\"은(는) 원래 계정에 그대로 있어요.",
        "failover_held_failed": "⚠️ 계정 전환에 실패해 pane \"{pane}\"은(는) 원래 계정에 그대로 있어요. Navide 창에서 직접 계정을 전환하세요.",
        "failover_stuck_expired": "⌛ 멈춰 있던 {agent} 자동 이어가기가 만료되어 종료됐습니다({reason}). 다음에 할당량이 소진되면 다시 자동으로 이어가기를 시도합니다.",
        "switch_back": "↩ {to}(으)로 되돌리기",
        "switch_interrupted": "⚠️ 계정을 전환하면서 pane \"{pane}\"에서 진행 중이던 턴이 중단됐습니다. pane은 {to}(으)로 바뀌어 원래 대화를 이어받았습니다. 아래 \"계속\"을 누르면 이어서 진행해요.",
        "switch_interrupted_window": "⚠️ 계정을 전환하면서 pane \"{pane}\"에서 진행 중이던 턴이 중단됐습니다. pane은 {to}(으)로 바뀌어 원래 대화를 이어받았습니다. Navide 창에서 확인하고 필요하면 계속하세요.",
        "continue_button": "▶️ 계속",
        "continue_text": "계속해",
        "scope_all": "범위: 모든 창",
        "scope_pane": "범위: \"{pane}\"만 (다른 창은 그대로)",
        "to_pane": "📌 \"{pane}\"만 바꾸기",
        "to_all": "🔁 모든 창 한꺼번에 바꾸기",
        "follow": "↩ 이 창도 다시 전체 전환을 따르기",
        "ok_pane_named": "✅ \"{pane}\"은(는) 이제 {to}(으)로 실행돼요. 다른 창은 그대로예요.",
        "ok_follow": "✅ \"{pane}\"은(는) 다시 전체 계정 전환을 따라가요.",
        "queued_pane": "⏳ \"{pane}\"이(가) 작업 중이에요. 이번 차례가 끝나면 {to}(으)로 바뀌고, 끝나면 알려 드릴게요.",
        "pane_needs_login": "\"{to}\"은(는) 아직 한 창에만 쓸 수 없어요. Navide 창에서 한 번 로그인해 주세요. 전환하지 않았어요.",
        "q_session": "5시간 {pct} 남음",
        "q_session_reset": "5시간 {pct} 남음({reset} 후 초기화)",
        "q_weekly": "주간 {pct} 남음",
        "q_weekly_reset": "주간 {pct} 남음({when} 초기화)",
        "q_model": "{model} 주간 {pct} 남음",
        "b_reset": "{when} 초기화",
        "b_reset_due": "초기화됨, 업데이트 대기",
        "q_unknown": "할당량 알 수 없음",
        "q_in_hm": "{hours}시간 {minutes}분",
        "q_in_m": "{minutes}분",
        "q_sep": " · ",
        "q_more": "계정 {count}개 더 있음",
    },
    "es-ES": {
        "open": "🔁 Cambiar cuenta",
        "title": "🔁 Cuentas de {agent} (ahora: {current})\nToca una para cambiar; cada panel la usa desde su siguiente petición",
        "title_pane": "🔁 Cuentas de {agent} (ahora: {current})\nToca una para cambiar solo este panel",
        "title_group": "🔁 Cuentas de {agent} (ahora: {current})\nUn grupo no puede cambiar; escribe al bot en privado y envía {cmd}",
        "fixed": "{count} panel(es) están fijados a la carpeta propia de una cuenta y no cambian",
        "signed_out": "Sin sesión iniciada",
        "default": "Predeterminada (integrada)",
        "no_reading": "—",
        "api_key": "clave de API, pago por uso",
        "cancel": "✖ Cancelar",
        "cancelled": "Cambio de cuenta cancelado.",
        "not_owner": "Solo quien abrió este menú puede usarlo. Envía {cmd} para abrir el tuyo.",
        "expired": "Este menú caducó o la cuenta activa cambió. Envía {cmd} de nuevo.",
        "unsupported": "{agent} no permite cambiar de cuenta.",
        "no_accounts": "{agent} solo tiene una cuenta; no hay a cuál cambiar. Añade una en Add / Manage Accounts… en la ventana de Navide.",
        "loading": "La lista de cuentas de {agent} todavía se está cargando. Inténtalo de nuevo en un momento.",
        "no_window": "La ventana de Navide no respondió; no se cambió de cuenta.",
        "switching": "⏳ Cambiando {agent} a {to}…",
        "ok": "✅ {agent} cambió de {from} a {to}.",
        "ok_signed_out": "⚠️ {agent} cambió a {to}, pero esa cuenta no tiene una sesión válida; la ventana de Navide inició una.",
        "ok_pane": "✅ Este panel ahora usa {to}; los demás paneles no cambian.",
        "needs_window": "Este cambio necesita confirmarse en la ventana de Navide ({code}); no se cambió nada. Usa la ventana.",
        "confirm_below": "Cambiar a {to} necesita tu confirmación; mira el siguiente mensaje.",
        "failed": "❌ No se cambió de cuenta: {error}",
        "audited": "Registrado en la auditoría de Navide Guard.",
        "list_hint": "Responde {cmd} <número> para cambiar, p. ej. {cmd} 2",
        "queued": "⏳ En cola: {agent} cambiará a {to} cuando {count} panel(es) queden inactivos; te avisaremos al terminar.",
        "superseded": "↪ El cambio a {to} fue reemplazado por uno más reciente y no se hizo.",
        "unavailable": "Esta versión aún no puede cambiar de cuenta desde un chat; usa la ventana de Navide.",
        "needs_user": "Este cambio necesita que vayas a la ventana de Navide ({code}); no se cambió nada.",
        "model_link": "🧠 Cambiar modelo",
        "failover_done": "🔄 Se agotó la cuota y Navide siguió con otra cuenta: Claude cambió de {from} a {to}.",
        "failover_carry_on": "🔄 Cambiado a otra cuenta; sigo con la tarea.",
        "failover_needs_login": "⚠️ Se agotó la cuota y Claude cambió a {to}, pero esa cuenta no tiene un inicio de sesión válido; inicia sesión en la ventana de Navide.",
        "failover_stuck": "⏸ La continuación automática de {agent} se detuvo al agotarse la cuota ({reason}) y lleva {minutes} min esperando. Cambia de cuenta en la ventana de Navide; este intento termina solo en {expires}.",
        "failover_stuck_awaiting": "⏸ La continuación automática de {agent} está en espera: el pane «{pane}» lleva {minutes} min esperando tu respuesta. Responde en ese pane o cambia de cuenta en la ventana de Navide; esta ejecución termina sola en {expires}.",
        "failover_held_unanswered": "⏸ El pane «{pane}» no recibió respuesta, así que Navide dejó de esperar y sigue en su cuenta. Cuando respondas, cambia de cuenta en la ventana de Navide.",
        "failover_held_no_account": "⏸ No hay ninguna cuenta a la que cambiar, así que el pane «{pane}» sigue en su cuenta.",
        "failover_held_failed": "⚠️ No se pudo cambiar de cuenta, así que el pane «{pane}» sigue en su cuenta. Cambia de cuenta a mano en la ventana de Navide.",
        "failover_stuck_expired": "⌛ La continuación detenida de {agent} caducó ({reason}). La próxima vez que se agote la cuota, Navide volverá a intentar continuar automáticamente.",
        "switch_back": "↩ Volver a {to}",
        "switch_interrupted": "⚠️ El cambio de cuenta interrumpió el turno que ejecutaba el panel \"{pane}\". El panel ahora usa {to} y retomó su conversación; toca Continuar abajo para seguir.",
        "switch_interrupted_window": "⚠️ El cambio de cuenta interrumpió el turno que ejecutaba el panel \"{pane}\". El panel ahora usa {to} y retomó su conversación; revísalo en la ventana de Navide y continúa si hace falta.",
        "continue_button": "▶️ Continuar",
        "continue_text": "continúa",
        "scope_all": "Alcance: todos los paneles",
        "scope_pane": "Alcance: solo «{pane}»; los demás paneles no cambian",
        "to_pane": "📌 Cambiar solo «{pane}»",
        "to_all": "🔁 Cambiar todos los paneles",
        "follow": "↩ Que este panel vuelva a seguir cada cambio",
        "ok_pane_named": "✅ «{pane}» ahora usa {to}; los demás paneles no cambian.",
        "ok_follow": "✅ «{pane}» vuelve a seguir cada cambio de cuenta.",
        "queued_pane": "⏳ «{pane}» está trabajando; pasará a {to} cuando termine este turno. Te avisaremos al terminar.",
        "pane_needs_login": "«{to}» aún no puede usarse en un solo panel: inicia sesión una vez en la ventana de Navide. No se cambió nada.",
        "q_session": "5 horas: queda {pct}",
        "q_session_reset": "5 horas: queda {pct} (se restablece dentro de {reset})",
        "q_weekly": "semanal: queda {pct}",
        "q_weekly_reset": "semanal: queda {pct} (se restablece el {when})",
        "q_model": "{model} semanal: queda {pct}",
        "b_reset": "se restablece {when}",
        "b_reset_due": "restablecido, pendiente de actualizar",
        "q_unknown": "cuota desconocida",
        "q_in_hm": "{hours} h {minutes} min",
        "q_in_m": "{minutes} min",
        "q_sep": " · ",
        "q_more": "{count} cuenta(s) más",
    },
    "fr-FR": {
        "open": "🔁 Changer de compte",
        "title": "🔁 Comptes {agent} (actuel : {current})\nTouchez-en un pour changer ; chaque panneau l’utilise dès sa prochaine requête",
        "title_pane": "🔁 Comptes {agent} (actuel : {current})\nTouchez-en un pour changer seulement ce panneau",
        "title_group": "🔁 Comptes {agent} (actuel : {current})\nUn groupe ne peut pas changer ; écrivez au bot en privé et envoyez {cmd}",
        "fixed": "{count} panneau(x) fixé(s) au dossier propre d’un compte ne suivent pas le changement",
        "signed_out": "Non connecté",
        "default": "Par défaut (intégré)",
        "no_reading": "—",
        "api_key": "clé d’API, facturée à l’usage",
        "cancel": "✖ Annuler",
        "cancelled": "Changement de compte annulé.",
        "not_owner": "Seule la personne qui a ouvert ce menu peut s’en servir. Envoyez {cmd} pour ouvrir le vôtre.",
        "expired": "Ce menu a expiré ou le compte actif a changé. Renvoyez {cmd}.",
        "unsupported": "{agent} ne permet pas de changer de compte.",
        "no_accounts": "{agent} n’a qu’un compte, rien vers quoi changer. Ajoutez-en un via Add / Manage Accounts… dans la fenêtre Navide.",
        "loading": "La liste des comptes {agent} est encore en cours de chargement. Réessayez dans un instant.",
        "no_window": "La fenêtre Navide n’a pas répondu ; aucun compte n’a été changé.",
        "switching": "⏳ Passage de {agent} à {to}…",
        "ok": "✅ {agent} est passé de {from} à {to}.",
        "ok_signed_out": "⚠️ {agent} est passé à {to}, mais ce compte n’a pas de connexion utilisable ; la fenêtre Navide en a lancé une.",
        "ok_pane": "✅ Ce panneau utilise maintenant {to}. Les autres panneaux ne changent pas.",
        "needs_window": "Ce changement doit être confirmé dans la fenêtre Navide ({code}) ; rien n’a été changé. Utilisez la fenêtre.",
        "confirm_below": "Passer à {to} demande votre confirmation\u00a0; voyez le message suivant.",
        "failed": "❌ Aucun compte n’a été changé : {error}",
        "audited": "Consigné dans l’audit Navide Guard.",
        "list_hint": "Répondez {cmd} <numéro> pour changer, par ex. {cmd} 2",
        "queued": "⏳ En file : {agent} passera à {to} quand {count} panneau(x) seront inactifs ; vous serez prévenu à la fin.",
        "superseded": "↪ Le passage à {to} a été remplacé par un changement plus récent et n’a pas eu lieu.",
        "unavailable": "Cette version ne peut pas encore changer de compte depuis un chat ; utilisez la fenêtre Navide.",
        "needs_user": "Ce changement demande votre intervention dans la fenêtre Navide ({code}) ; rien n’a été changé.",
        "model_link": "🧠 Changer de modèle",
        "failover_done": "🔄 Quota épuisé, Navide a continué sur un autre compte : Claude est passé de {from} à {to}.",
        "failover_carry_on": "🔄 Passé à un autre compte, la tâche continue.",
        "failover_needs_login": "⚠️ Quota épuisé et Claude est passé à {to}, mais ce compte n'a pas de connexion utilisable ; connectez-vous depuis la fenêtre Navide.",
        "failover_stuck": "⏸ La reprise automatique de {agent} s'est arrêtée après l'épuisement du quota ({reason}) et attend depuis {minutes} min. Changez de compte dans la fenêtre Navide ; cette tentative se termine seule dans {expires}.",
        "failover_stuck_awaiting": "⏸ La reprise automatique de {agent} est en attente. Le pane « {pane} » attend votre réponse depuis {minutes} min. Répondez dans ce pane ou changez de compte dans la fenêtre Navide. Cette reprise se termine d’elle-même dans {expires}.",
        "failover_held_unanswered": "⏸ Le pane « {pane} » n’a pas reçu de réponse, Navide a donc cessé d’attendre et il reste sur son compte. Après avoir répondu, changez de compte dans la fenêtre Navide.",
        "failover_held_no_account": "⏸ Aucun compte n’est disponible, le pane « {pane} » reste donc sur son compte.",
        "failover_held_failed": "⚠️ Le changement de compte a échoué, le pane « {pane} » reste donc sur son compte. Changez de compte manuellement dans la fenêtre Navide.",
        "failover_stuck_expired": "⌛ La reprise arrêtée de {agent} a expiré ({reason}). La prochaine fois que le quota sera épuisé, Navide réessaiera de reprendre automatiquement.",
        "switch_back": "↩ Revenir à {to}",
        "switch_interrupted": "⚠️ Le changement de compte a interrompu le tour en cours du volet « {pane} ». Le volet utilise maintenant {to} et a repris sa conversation ; touchez Continuer ci-dessous pour reprendre.",
        "switch_interrupted_window": "⚠️ Le changement de compte a interrompu le tour en cours du volet « {pane} ». Le volet utilise maintenant {to} et a repris sa conversation ; vérifiez-le dans la fenêtre Navide et continuez si besoin.",
        "continue_button": "▶️ Continuer",
        "continue_text": "continuez",
        "scope_all": "Portée : tous les panneaux",
        "scope_pane": "Portée : seulement « {pane} » ; les autres panneaux ne changent pas",
        "to_pane": "📌 Changer seulement « {pane} »",
        "to_all": "🔁 Changer tous les panneaux",
        "follow": "↩ Ce panneau suit de nouveau chaque changement",
        "ok_pane_named": "✅ « {pane} » utilise maintenant {to}. Les autres panneaux ne changent pas.",
        "ok_follow": "✅ « {pane} » suit de nouveau chaque changement de compte.",
        "queued_pane": "⏳ « {pane} » travaille ; il passera à {to} à la fin de ce tour. Vous serez prévenu une fois terminé.",
        "pane_needs_login": "« {to} » ne peut pas encore servir à un seul panneau : connectez-le une fois dans la fenêtre Navide. Rien n’a été changé.",
        "q_session": "5 heures\u00a0: reste {pct}",
        "q_session_reset": "5 heures\u00a0: reste {pct} (réinitialisé dans {reset})",
        "q_weekly": "semaine\u00a0: reste {pct}",
        "q_weekly_reset": "semaine\u00a0: reste {pct} (réinitialisé le {when})",
        "q_model": "{model} semaine\u00a0: reste {pct}",
        "b_reset": "réinit. {when}",
        "b_reset_due": "réinitialisé, mise à jour en attente",
        "q_unknown": "quota inconnu",
        "q_in_hm": "{hours} h {minutes} min",
        "q_in_m": "{minutes} min",
        "q_sep": " · ",
        "q_more": "{count} compte(s) de plus",
    },
    "de-DE": {
        "open": "🔁 Konto wechseln",
        "title": "🔁 {agent}-Konten (aktuell: {current})\nTippe eines an, um zu wechseln; jeder Bereich nutzt es ab seiner nächsten Anfrage",
        "title_pane": "🔁 {agent}-Konten (aktuell: {current})\nTippe auf eines, um nur diesen Bereich zu wechseln",
        "title_group": "🔁 {agent}-Konten (aktuell: {current})\nIn einer Gruppe kann nicht gewechselt werden; schreib dem Bot direkt und sende {cmd}",
        "fixed": "{count} Bereich(e) sind an den eigenen Ordner eines Kontos gebunden und wechseln nicht mit",
        "signed_out": "Nicht angemeldet",
        "default": "Standard (integriert)",
        "no_reading": "—",
        "api_key": "API-Schlüssel, nutzungsbasiert abgerechnet",
        "cancel": "✖ Abbrechen",
        "cancelled": "Kontowechsel abgebrochen.",
        "not_owner": "Nur wer dieses Menü geöffnet hat, kann es benutzen. Sende {cmd} für ein eigenes.",
        "expired": "Dieses Menü ist abgelaufen oder das aktive Konto hat sich geändert. Sende {cmd} erneut.",
        "unsupported": "{agent} unterstützt keinen Kontowechsel.",
        "no_accounts": "{agent} hat nur ein Konto, es gibt nichts zu wechseln. Füge eines über Add / Manage Accounts… im Navide-Fenster hinzu.",
        "loading": "Die Kontoliste von {agent} wird noch geladen. Versuche es gleich noch einmal.",
        "no_window": "Das Navide-Fenster hat nicht geantwortet; kein Konto wurde gewechselt.",
        "switching": "⏳ {agent} wird zu {to} gewechselt…",
        "ok": "✅ {agent} wurde von {from} zu {to} gewechselt.",
        "ok_signed_out": "⚠️ {agent} wurde zu {to} gewechselt, aber dieses Konto hat keine nutzbare Anmeldung; das Navide-Fenster hat eine gestartet.",
        "ok_pane": "✅ Dieser Bereich läuft jetzt mit {to}; die anderen Bereiche bleiben unverändert.",
        "needs_window": "Dieser Wechsel muss im Navide-Fenster bestätigt werden ({code}); nichts wurde gewechselt. Nutze das Fenster.",
        "confirm_below": "Der Wechsel zu {to} braucht deine Bestätigung; siehe die nächste Nachricht.",
        "failed": "❌ Kein Konto gewechselt: {error}",
        "audited": "Im Navide-Guard-Protokoll vermerkt.",
        "list_hint": "Antworte {cmd} <Nummer> zum Wechseln, z. B. {cmd} 2",
        "queued": "⏳ Eingereiht: {agent} wechselt zu {to}, sobald {count} Bereich(e) untätig sind; du bekommst danach Bescheid.",
        "superseded": "↪ Der Wechsel zu {to} wurde durch einen neueren ersetzt und nicht ausgeführt.",
        "unavailable": "Diese Version kann das Konto noch nicht aus einem Chat wechseln; nutze das Navide-Fenster.",
        "needs_user": "Dieser Wechsel braucht dich im Navide-Fenster ({code}); nichts wurde gewechselt.",
        "model_link": "🧠 Modell wechseln",
        "failover_done": "🔄 Kontingent aufgebraucht, Navide macht mit einem anderen Konto weiter: Claude wechselte von {from} zu {to}.",
        "failover_carry_on": "🔄 Zu einem anderen Konto gewechselt; es geht weiter.",
        "failover_needs_login": "⚠️ Kontingent aufgebraucht und Claude wechselte zu {to}, aber dieses Konto hat keine gültige Anmeldung; melde dich im Navide-Fenster an.",
        "failover_stuck": "⏸ Die automatische Fortsetzung für {agent} ist nach dem aufgebrauchten Kontingent stehen geblieben ({reason}) und wartet seit {minutes} Min. Wechsle das Konto im Navide-Fenster; dieser Versuch endet von selbst in {expires}.",
        "failover_stuck_awaiting": "⏸ Die automatische Fortsetzung für {agent} wartet: Der Bereich „{pane}“ wartet seit {minutes} Min. auf deine Antwort. Antworte dort oder wechsle das Konto im Navide-Fenster; dieser Lauf endet von selbst in {expires}.",
        "failover_held_unanswered": "⏸ Der Bereich „{pane}“ wurde nicht beantwortet. Navide wartet nicht mehr, er bleibt bei seinem Konto. Wechsle nach deiner Antwort das Konto im Navide-Fenster.",
        "failover_held_no_account": "⏸ Es gibt kein Konto, zu dem gewechselt werden kann. Der Bereich „{pane}“ bleibt bei seinem Konto.",
        "failover_held_failed": "⚠️ Der Kontowechsel ist fehlgeschlagen. Der Bereich „{pane}“ bleibt bei seinem Konto. Wechsle das Konto von Hand im Navide-Fenster.",
        "failover_stuck_expired": "⌛ Die stehengebliebene Fortsetzung für {agent} ist abgelaufen ({reason}). Wenn das Kontingent das nächste Mal aufgebraucht ist, versucht Navide wieder automatisch fortzusetzen.",
        "switch_back": "↩ Zurück zu {to}",
        "switch_interrupted": "⚠️ Der Kontowechsel hat den laufenden Durchgang im Bereich „{pane}“ unterbrochen. Der Bereich läuft jetzt mit {to} und hat sein Gespräch fortgesetzt; tippe unten auf Weiter, um fortzufahren.",
        "switch_interrupted_window": "⚠️ Der Kontowechsel hat den laufenden Durchgang im Bereich „{pane}“ unterbrochen. Der Bereich läuft jetzt mit {to} und hat sein Gespräch fortgesetzt; prüfe ihn im Navide-Fenster und mach bei Bedarf weiter.",
        "continue_button": "▶️ Weiter",
        "continue_text": "mach weiter",
        "scope_all": "Umfang: alle Bereiche",
        "scope_pane": "Umfang: nur „{pane}“, die anderen Bereiche bleiben unverändert",
        "to_pane": "📌 Nur „{pane}“ wechseln",
        "to_all": "🔁 Alle Bereiche wechseln",
        "follow": "↩ Diesen Bereich wieder jedem Wechsel folgen lassen",
        "ok_pane_named": "✅ „{pane}“ läuft jetzt mit {to}; die anderen Bereiche bleiben unverändert.",
        "ok_follow": "✅ „{pane}“ folgt wieder jedem Kontowechsel.",
        "queued_pane": "⏳ „{pane}“ arbeitet gerade; nach diesem Durchgang wechselt es zu {to}. Du bekommst Bescheid, wenn es fertig ist.",
        "pane_needs_login": "„{to}“ lässt sich noch nicht für einen einzelnen Bereich nutzen: Melde es einmal im Navide-Fenster an. Es wurde nichts gewechselt.",
        "q_session": "5 Std. noch {pct}",
        "q_session_reset": "5 Std. noch {pct} (wird in {reset} zurückgesetzt)",
        "q_weekly": "Woche noch {pct}",
        "q_weekly_reset": "Woche noch {pct} (wird am {when} zurückgesetzt)",
        "q_model": "{model} Woche noch {pct}",
        "b_reset": "neu ab {when}",
        "b_reset_due": "zurückgesetzt, Aktualisierung ausstehend",
        "q_unknown": "Kontingent unbekannt",
        "q_in_hm": "{hours} Std. {minutes} Min.",
        "q_in_m": "{minutes} Min.",
        "q_sep": " · ",
        "q_more": "{count} weitere Konten",
    },
    "pt-BR": {
        "open": "🔁 Trocar conta",
        "title": "🔁 Contas do {agent} (agora: {current})\nToque em uma para trocar; cada painel a usa a partir da próxima requisição",
        "title_pane": "🔁 Contas do {agent} (agora: {current})\nToque em uma para trocar só este painel",
        "title_group": "🔁 Contas do {agent} (agora: {current})\nUm grupo não pode trocar; fale com o bot no privado e envie {cmd}",
        "fixed": "{count} painel(is) estão fixos na pasta própria de uma conta e não trocam",
        "signed_out": "Sem login",
        "default": "Padrão (integrada)",
        "no_reading": "—",
        "api_key": "chave de API, cobrança por uso",
        "cancel": "✖ Cancelar",
        "cancelled": "Troca de conta cancelada.",
        "not_owner": "Só quem abriu este menu pode usá-lo. Envie {cmd} para abrir o seu.",
        "expired": "Este menu expirou ou a conta ativa mudou. Envie {cmd} de novo.",
        "unsupported": "{agent} não permite trocar de conta.",
        "no_accounts": "O {agent} só tem uma conta; não há para qual trocar. Adicione uma em Add / Manage Accounts… na janela do Navide.",
        "loading": "A lista de contas do {agent} ainda está carregando. Tente novamente em instantes.",
        "no_window": "A janela do Navide não respondeu; nenhuma conta foi trocada.",
        "switching": "⏳ Trocando o {agent} para {to}…",
        "ok": "✅ O {agent} trocou de {from} para {to}.",
        "ok_signed_out": "⚠️ O {agent} trocou para {to}, mas essa conta não tem login utilizável; a janela do Navide iniciou um.",
        "ok_pane": "✅ Este painel agora usa {to}; os outros painéis não mudam.",
        "needs_window": "Esta troca precisa de confirmação na janela do Navide ({code}); nada foi trocado. Use a janela.",
        "confirm_below": "Trocar para {to} precisa da sua confirmação; veja a próxima mensagem.",
        "failed": "❌ Nenhuma conta foi trocada: {error}",
        "audited": "Registrado na auditoria do Navide Guard.",
        "list_hint": "Responda {cmd} <número> para trocar, por exemplo {cmd} 2",
        "queued": "⏳ Na fila: o {agent} troca para {to} quando {count} painel(is) ficarem ociosos; você será avisado ao terminar.",
        "superseded": "↪ A troca para {to} foi substituída por uma mais recente e não aconteceu.",
        "unavailable": "Esta versão ainda não troca de conta por um chat; use a janela do Navide.",
        "needs_user": "Esta troca precisa de você na janela do Navide ({code}); nada foi trocado.",
        "model_link": "🧠 Trocar modelo",
        "failover_done": "🔄 A cota acabou e o Navide continuou em outra conta: o Claude trocou de {from} para {to}.",
        "failover_carry_on": "🔄 Trocado para outra conta; continuando.",
        "failover_needs_login": "⚠️ A cota acabou e o Claude trocou para {to}, mas essa conta não tem um login válido; entre pela janela do Navide.",
        "failover_stuck": "⏸ A continuação automática do {agent} parou depois que a cota acabou ({reason}) e está esperando há {minutes} min. Troque de conta na janela do Navide; esta tentativa termina sozinha em {expires}.",
        "failover_stuck_awaiting": "⏸ A continuação automática do {agent} está em espera: o pane \"{pane}\" está aguardando sua resposta há {minutes} min. Responda nesse pane ou troque de conta na janela do Navide; esta execução termina sozinha em {expires}.",
        "failover_held_unanswered": "⏸ O pane \"{pane}\" não recebeu resposta, então o Navide parou de esperar e ele continua na conta dele. Depois de responder, troque de conta na janela do Navide.",
        "failover_held_no_account": "⏸ Não há nenhuma conta para onde trocar, então o pane \"{pane}\" continua na conta dele.",
        "failover_held_failed": "⚠️ A troca de conta falhou, então o pane \"{pane}\" continua na conta dele. Troque de conta manualmente na janela do Navide.",
        "failover_stuck_expired": "⌛ A continuação parada do {agent} expirou ({reason}). Na próxima vez que a cota acabar, o Navide tentará continuar automaticamente de novo.",
        "switch_back": "↩ Voltar para {to}",
        "switch_interrupted": "⚠️ A troca de conta interrompeu o turno que o painel \"{pane}\" estava executando. O painel agora usa {to} e retomou a conversa; toque em Continuar abaixo para seguir.",
        "switch_interrupted_window": "⚠️ A troca de conta interrompeu o turno que o painel \"{pane}\" estava executando. O painel agora usa {to} e retomou a conversa; confira na janela do Navide e continue se precisar.",
        "continue_button": "▶️ Continuar",
        "continue_text": "prossiga",
        "scope_all": "Alcance: todos os painéis",
        "scope_pane": "Alcance: só \"{pane}\"; os outros painéis não mudam",
        "to_pane": "📌 Trocar só \"{pane}\"",
        "to_all": "🔁 Trocar todos os painéis",
        "follow": "↩ Fazer este painel seguir cada troca de novo",
        "ok_pane_named": "✅ \"{pane}\" agora usa {to}; os outros painéis não mudam.",
        "ok_follow": "✅ \"{pane}\" volta a seguir cada troca de conta.",
        "queued_pane": "⏳ \"{pane}\" está trabalhando; passa para {to} quando este turno terminar. Você será avisado ao concluir.",
        "pane_needs_login": "\"{to}\" ainda não pode ser usada em um único painel: entre nela uma vez na janela do Navide. Nada foi trocado.",
        "q_session": "5 horas: resta {pct}",
        "q_session_reset": "5 horas: resta {pct} (redefine em {reset})",
        "q_weekly": "semanal: resta {pct}",
        "q_weekly_reset": "semanal: resta {pct} (redefine em {when})",
        "q_model": "{model} semanal: resta {pct}",
        "b_reset": "redefine {when}",
        "b_reset_due": "redefinido, aguardando atualização",
        "q_unknown": "cota desconhecida",
        "q_in_hm": "{hours} h {minutes} min",
        "q_in_m": "{minutes} min",
        "q_sep": " · ",
        "q_more": "mais {count} conta(s)",
    },
    "ru-RU": {
        "open": "🔁 Сменить аккаунт",
        "title": "🔁 Аккаунты {agent} (сейчас: {current})\nНажмите, чтобы переключить; каждая панель использует его со следующего запроса",
        "title_pane": "🔁 Аккаунты {agent} (сейчас: {current})\nНажмите, чтобы переключить только эту панель",
        "title_group": "🔁 Аккаунты {agent} (сейчас: {current})\nВ группе переключать нельзя; напишите боту лично и отправьте {cmd}",
        "fixed": "Панелей, закреплённых за папкой аккаунта: {count}; при переключении они не меняются",
        "signed_out": "Вход не выполнен",
        "default": "По умолчанию (встроенный)",
        "no_reading": "—",
        "api_key": "API-ключ, оплата по использованию",
        "cancel": "✖ Отмена",
        "cancelled": "Смена аккаунта отменена.",
        "not_owner": "Пользоваться меню может только тот, кто его открыл. Отправьте {cmd}, чтобы открыть своё.",
        "expired": "Меню устарело или активный аккаунт сменился. Отправьте {cmd} ещё раз.",
        "unsupported": "{agent} не поддерживает смену аккаунта.",
        "no_accounts": "У {agent} только один аккаунт, переключаться не на что. Добавьте аккаунт через Add / Manage Accounts… в окне Navide.",
        "loading": "Список аккаунтов {agent} ещё загружается. Попробуйте чуть позже.",
        "no_window": "Окно Navide не ответило; аккаунт не сменён.",
        "switching": "⏳ Переключаю {agent} на {to}…",
        "ok": "✅ {agent} переключён с {from} на {to}.",
        "ok_signed_out": "⚠️ {agent} переключён на {to}, но у этого аккаунта нет рабочего входа; окно Navide начало вход.",
        "ok_pane": "✅ Эта панель теперь работает на {to}; остальные панели не изменились.",
        "needs_window": "Это переключение нужно подтвердить в окне Navide ({code}); ничего не изменено. Используйте окно.",
        "confirm_below": "Переход на {to} нужно подтвердить; см. следующее сообщение.",
        "failed": "❌ Аккаунт не сменён: {error}",
        "audited": "Записано в аудит Navide Guard.",
        "list_hint": "Ответьте {cmd} <номер>, например {cmd} 2",
        "queued": "⏳ В очереди: {agent} переключится на {to}, когда освободятся панели ({count}); по завершении придёт уведомление.",
        "superseded": "↪ Переключение на {to} заменено более новым и не выполнено.",
        "unavailable": "Эта версия пока не умеет менять аккаунт из чата; используйте окно Navide.",
        "needs_user": "Для этого переключения нужно ваше действие в окне Navide ({code}); ничего не изменено.",
        "model_link": "🧠 Сменить модель",
        "failover_done": "🔄 Квота закончилась, Navide продолжил на другом аккаунте: Claude переключён с {from} на {to}.",
        "failover_carry_on": "🔄 Переключено на другой аккаунт, продолжаю.",
        "failover_needs_login": "⚠️ Квота закончилась, Claude переключён на {to}, но у этого аккаунта нет рабочего входа; войдите в окне Navide.",
        "failover_stuck": "⏸ Автоматическое продолжение для {agent} остановилось после исчерпания квоты ({reason}) и ждёт уже {minutes} мин. Переключите аккаунт в окне Navide; эта попытка завершится сама через {expires}.",
        "failover_stuck_awaiting": "⏸ Автоматическое продолжение для {agent} приостановлено: панель «{pane}» ждёт вашего ответа уже {minutes} мин. Ответьте в этой панели или переключите аккаунт в окне Navide; это продолжение завершится само через {expires}.",
        "failover_held_unanswered": "⏸ Панель «{pane}» так и не получила ответа: Navide перестал ждать, и она осталась на своём аккаунте. Ответив, переключите аккаунт в окне Navide.",
        "failover_held_no_account": "⏸ Нет аккаунта, на который можно переключиться, поэтому панель «{pane}» осталась на своём аккаунте.",
        "failover_held_failed": "⚠️ Не удалось переключить аккаунт, поэтому панель «{pane}» осталась на своём аккаунте. Переключите аккаунт вручную в окне Navide.",
        "failover_stuck_expired": "⌛ Остановленное продолжение для {agent} истекло ({reason}). Когда квота закончится в следующий раз, Navide снова попробует продолжить автоматически.",
        "switch_back": "↩ Вернуть {to}",
        "switch_interrupted": "⚠️ Переключение аккаунта прервало ход, который выполняла панель «{pane}». Панель теперь работает на {to} и продолжила свой разговор; нажмите «Продолжить» ниже, чтобы продолжить работу.",
        "switch_interrupted_window": "⚠️ Переключение аккаунта прервало ход, который выполняла панель «{pane}». Панель теперь работает на {to} и продолжила свой разговор; проверьте её в окне Navide и продолжите при необходимости.",
        "continue_button": "▶️ Продолжить",
        "continue_text": "продолжай",
        "scope_all": "Охват: все панели",
        "scope_pane": "Охват: только «{pane}», остальные панели не меняются",
        "to_pane": "📌 Переключить только «{pane}»",
        "to_all": "🔁 Переключить все панели",
        "follow": "↩ Снова переключать эту панель вместе со всеми",
        "ok_pane_named": "✅ «{pane}» теперь работает на {to}; остальные панели не изменились.",
        "ok_follow": "✅ «{pane}» снова переключается вместе со всеми.",
        "queued_pane": "⏳ «{pane}» сейчас работает; перейдёт на {to}, когда закончит этот ход. Мы сообщим, когда всё будет готово.",
        "pane_needs_login": "«{to}» пока нельзя использовать для одной панели: один раз войдите в него в окне Navide. Ничего не переключено.",
        "q_session": "5 часов: осталось {pct}",
        "q_session_reset": "5 часов: осталось {pct} (сброс через {reset})",
        "q_weekly": "неделя: осталось {pct}",
        "q_weekly_reset": "неделя: осталось {pct} (сброс {when})",
        "q_model": "{model} неделя: осталось {pct}",
        "b_reset": "сброс {when}",
        "b_reset_due": "сброшено, ждёт обновления",
        "q_unknown": "квота неизвестна",
        "q_in_hm": "{hours} ч {minutes} мин",
        "q_in_m": "{minutes} мин",
        "q_sep": " · ",
        "q_more": "Ещё аккаунтов: {count}",
    },
    "vi-VN": {
        "open": "🔁 Đổi tài khoản",
        "title": "🔁 Tài khoản {agent} (hiện tại: {current})\nBấm để đổi; mọi pane dùng nó từ yêu cầu kế tiếp",
        "title_pane": "🔁 Tài khoản {agent} (hiện tại: {current})\nChạm để chỉ đổi pane này",
        "title_group": "🔁 Tài khoản {agent} (hiện tại: {current})\nNhóm không đổi được; hãy nhắn riêng cho bot và gửi {cmd}",
        "fixed": "{count} pane được gắn vào thư mục riêng của một tài khoản và không đổi theo",
        "signed_out": "Chưa đăng nhập",
        "default": "Mặc định (tích hợp sẵn)",
        "no_reading": "—",
        "api_key": "Khóa API, tính phí theo mức dùng",
        "cancel": "✖ Hủy",
        "cancelled": "Đã hủy đổi tài khoản.",
        "not_owner": "Chỉ người mở menu này mới bấm được. Hãy gửi {cmd} để mở menu của bạn.",
        "expired": "Menu đã hết hạn hoặc tài khoản đang dùng đã đổi. Hãy gửi lại {cmd}.",
        "unsupported": "{agent} không hỗ trợ đổi tài khoản.",
        "no_accounts": "{agent} chỉ có một tài khoản, không có gì để đổi. Thêm tài khoản ở Add / Manage Accounts… trong cửa sổ Navide.",
        "loading": "Danh sách tài khoản {agent} vẫn đang tải. Vui lòng thử lại sau giây lát.",
        "no_window": "Cửa sổ Navide không phản hồi; chưa đổi tài khoản.",
        "switching": "⏳ Đang đổi {agent} sang {to}…",
        "ok": "✅ {agent} đã đổi từ {from} sang {to}.",
        "ok_signed_out": "⚠️ {agent} đã đổi sang {to}, nhưng tài khoản này chưa có đăng nhập dùng được; cửa sổ Navide đã bắt đầu đăng nhập.",
        "ok_pane": "✅ Pane này giờ chạy trên {to}; các pane khác giữ nguyên.",
        "needs_window": "Lần đổi này cần xác nhận trong cửa sổ Navide ({code}); chưa đổi gì. Hãy dùng cửa sổ.",
        "confirm_below": "Cần bạn xác nhận trước khi đổi sang {to}; xem tin nhắn tiếp theo.",
        "failed": "❌ Chưa đổi tài khoản: {error}",
        "audited": "Đã ghi vào nhật ký Navide Guard.",
        "list_hint": "Trả lời {cmd} <số> để đổi, ví dụ {cmd} 2",
        "queued": "⏳ Đã xếp hàng: {agent} sẽ đổi sang {to} khi {count} pane rảnh; sẽ báo khi xong.",
        "superseded": "↪ Yêu cầu đổi sang {to} đã được thay bằng yêu cầu mới hơn và không chạy.",
        "unavailable": "Phiên bản này chưa đổi tài khoản từ chat được; hãy dùng cửa sổ Navide.",
        "needs_user": "Lần đổi này cần bạn xử lý trong cửa sổ Navide ({code}); chưa đổi gì.",
        "model_link": "🧠 Đổi mô hình",
        "failover_done": "🔄 Hết hạn mức, Navide đã tiếp tục bằng tài khoản khác: Claude đổi từ {from} sang {to}.",
        "failover_carry_on": "🔄 Đã chuyển sang tài khoản khác, tiếp tục xử lý.",
        "failover_needs_login": "⚠️ Hết hạn mức và Claude đã đổi sang {to}, nhưng tài khoản này chưa có đăng nhập dùng được; hãy đăng nhập trong cửa sổ Navide.",
        "failover_stuck": "⏸ Việc tự động tiếp tục cho {agent} đã dừng sau khi hết hạn mức ({reason}) và đã chờ {minutes} phút. Hãy đổi tài khoản trong cửa sổ Navide; lượt này sẽ tự kết thúc sau {expires}.",
        "failover_stuck_awaiting": "⏸ Việc tự động tiếp tục cho {agent} đang tạm dừng: pane \"{pane}\" đang chờ bạn trả lời đã {minutes} phút. Hãy trả lời trong pane đó hoặc đổi tài khoản trong cửa sổ Navide; lần tiếp tục này tự kết thúc sau {expires}.",
        "failover_held_unanswered": "⏸ Pane \"{pane}\" chưa được trả lời nên Navide đã ngừng chờ và giữ nó ở tài khoản cũ. Sau khi trả lời, hãy đổi tài khoản trong cửa sổ Navide.",
        "failover_held_no_account": "⏸ Không có tài khoản nào để chuyển sang, nên pane \"{pane}\" vẫn ở tài khoản cũ.",
        "failover_held_failed": "⚠️ Đổi tài khoản không thành công, nên pane \"{pane}\" vẫn ở tài khoản cũ. Hãy đổi tài khoản thủ công trong cửa sổ Navide.",
        "failover_stuck_expired": "⌛ Lượt tiếp tục bị dừng của {agent} đã hết hạn ({reason}). Lần tới khi hết hạn mức, Navide sẽ thử tự động tiếp tục lại.",
        "switch_back": "↩ Đổi lại {to}",
        "switch_interrupted": "⚠️ Việc chuyển tài khoản đã làm gián đoạn lượt đang chạy trong pane \"{pane}\". Pane giờ chạy trên {to} và đã tiếp tục cuộc trò chuyện cũ; bấm Tiếp tục bên dưới để làm tiếp.",
        "switch_interrupted_window": "⚠️ Việc chuyển tài khoản đã làm gián đoạn lượt đang chạy trong pane \"{pane}\". Pane giờ chạy trên {to} và đã tiếp tục cuộc trò chuyện cũ; hãy kiểm tra trong cửa sổ Navide và tiếp tục nếu cần.",
        "continue_button": "▶️ Tiếp tục",
        "continue_text": "tiếp tục",
        "scope_all": "Phạm vi: tất cả pane",
        "scope_pane": "Phạm vi: chỉ \"{pane}\", các pane khác giữ nguyên",
        "to_pane": "📌 Chỉ đổi \"{pane}\"",
        "to_all": "🔁 Đổi tất cả pane",
        "follow": "↩ Cho pane này theo lại mỗi lần chuyển",
        "ok_pane_named": "✅ \"{pane}\" giờ chạy trên {to}; các pane khác giữ nguyên.",
        "ok_follow": "✅ \"{pane}\" lại theo mỗi lần chuyển tài khoản.",
        "queued_pane": "⏳ \"{pane}\" đang làm việc; sẽ chuyển sang {to} khi xong lượt này. Bạn sẽ được báo khi hoàn tất.",
        "pane_needs_login": "\"{to}\" chưa dùng riêng cho một pane được: hãy đăng nhập một lần trong cửa sổ Navide. Chưa chuyển gì.",
        "q_session": "5 giờ còn {pct}",
        "q_session_reset": "5 giờ còn {pct} (đặt lại sau {reset})",
        "q_weekly": "hằng tuần còn {pct}",
        "q_weekly_reset": "hằng tuần còn {pct} (đặt lại lúc {when})",
        "q_model": "{model} hằng tuần còn {pct}",
        "b_reset": "đặt lại {when}",
        "b_reset_due": "đã đặt lại, chờ cập nhật",
        "q_unknown": "chưa rõ hạn mức",
        "q_in_hm": "{hours} giờ {minutes} phút",
        "q_in_m": "{minutes} phút",
        "q_sep": " · ",
        "q_more": "còn {count} tài khoản nữa",
    },
}


def text(lang: str, key: str, **kw: Any) -> str:
    table = STRINGS.get(lang) or STRINGS[prompt_skills.DEFAULT_LANGUAGE]
    template = table.get(key) or STRINGS[prompt_skills.DEFAULT_LANGUAGE][key]
    if "{cmd}" in template:
        kw.setdefault("cmd", "/account")
    return template.format(**kw) if kw else template


def _now() -> datetime:
    """The local time a menu is worded at (tests replace it)."""
    return datetime.now().astimezone()


def _parse_time(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        t = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def _in(lang: str, until: datetime, now: datetime) -> str:
    """How long until ``until``, in hours and minutes (whole minutes, rounded down)."""
    minutes = max(0, int((until - now).total_seconds() // 60))
    hours, minutes = divmod(minutes, 60)
    return text(lang, "q_in_hm", hours=hours, minutes=minutes) if hours else text(lang, "q_in_m", minutes=minutes)


def _date(lang: str, when: datetime, now: datetime) -> str:
    pattern, weekdays = _DATE_FORMATS.get(lang) or _DATE_FORMATS[prompt_skills.DEFAULT_LANGUAGE]
    t = when.astimezone(now.tzinfo)
    return pattern.format(mo=t.month, mo2=f"{t.month:02d}", d=t.day, HH=f"{t.hour:02d}", MM=f"{t.minute:02d}",
                          h=(t.hour % 12) or 12, ap="AM" if t.hour < 12 else "PM", wd=weekdays[t.weekday()])


def _short_time(lang: str, when: datetime, now: datetime) -> str:
    """A button's reset time: the clock alone today, the date and the clock otherwise."""
    day, clock = _BUTTON_TIME.get(lang) or _BUTTON_TIME[prompt_skills.DEFAULT_LANGUAGE]
    t = when.astimezone(now.tzinfo)
    f = {"mo": t.month, "mo2": f"{t.month:02d}", "d": t.day, "HH": f"{t.hour:02d}", "MM": f"{t.minute:02d}",
         "h": (t.hour % 12) or 12, "ap": "AM" if t.hour < 12 else "PM"}
    out = clock.format(**f)
    return out if t.date() == now.astimezone(now.tzinfo).date() else f"{day.format(**f)} {out}"


@dataclass
class QuotaWindow:
    """One window of an account's reading, as the usage card shows it."""

    kind: str  # session | weekly | weekly-model
    remaining: float
    resets_at: datetime | None = None
    label: str = ""  # weekly-model: the model it counts

    @classmethod
    def from_window(cls, raw: Any) -> QuotaWindow | None:
        if not isinstance(raw, dict) or raw.get("kind") not in ("session", "weekly", "weekly-model"):
            return None
        rem = raw.get("remaining")
        if not isinstance(rem, (int, float)) or isinstance(rem, bool):
            return None
        return cls(kind=str(raw["kind"]), remaining=float(rem), resets_at=_parse_time(raw.get("resetsAt")),
                   label=str(raw.get("label") or ""))


def mask_email(label: str) -> str:
    """An account Navide added on its own is named after its email: keep the first
    characters and the domain, enough to tell accounts apart in a chat."""
    return _EMAIL_RE.sub(lambda m: f"{m.group(1)}…@{m.group(2)}", label)


@dataclass
class AccountRow:
    """One account the menu offers, as the window read it when the menu opened."""

    id: str  # DEFAULT_ID for the built-in Default
    label: str
    remaining: float | None = None
    stale: bool = False
    signed_out: bool = False
    active: bool = False
    # The built-in Default with no alias or email: worded as the desktop switcher words it.
    builtin: bool = False
    # What a group chat shows (others read it): the alias or the given name, never an
    # email's local part. None = the same as label; "" = the generic Default.
    group_label: str | None = None
    # An API key the user lets agents use: billed per use, and a switch moves only the
    # bound pane onto it.
    api_key: bool = False
    # The five-hour, weekly and per-model weekly windows of the reading ([] = none).
    windows: list[QuotaWindow] = field(default_factory=list)

    @classmethod
    def from_window(cls, raw: dict[str, Any]) -> AccountRow:
        rem = raw.get("remaining")
        return cls(
            id=str(raw.get("id") or DEFAULT_ID),
            label=mask_email(str(raw.get("label") or raw.get("id") or "")),
            remaining=float(rem) if isinstance(rem, (int, float)) and not isinstance(rem, bool) else None,
            stale=raw.get("stale") is True, signed_out=raw.get("signedOut") is True,
            active=raw.get("active") is True, builtin=raw.get("builtin") is True,
            group_label=mask_email(str(raw["groupLabel"])) if isinstance(raw.get("groupLabel"), str) else None,
            api_key=raw.get("apiKey") is True,
            windows=[w for w in map(QuotaWindow.from_window, raw.get("windows") or []) if w is not None],
        )

    def name(self, lang: str, *, group: bool = False) -> str:
        if group and self.group_label is not None:
            return self.group_label or text(lang, "default")
        return text(lang, "default") if self.builtin else self.label

    def binding(self) -> QuotaWindow | None:
        """The five-hour or weekly window that decides when the account can run again: the
        one with the least left, the later reset on a tie; None when none has a reset time."""
        timed = [w for w in self.windows if w.kind in ("session", "weekly") and w.resets_at is not None]
        return min(timed, key=lambda w: (w.remaining, -w.resets_at.timestamp())) if timed else None

    def shown(self, lang: str, *, group: bool = False, now: datetime | None = None) -> str:
        """The button: name and remaining %; with a reset time, the % and the reset of the
        window that decides (a passed reset is marked as waiting for a fresh reading)."""
        w = None if self.api_key or self.signed_out else self.binding()
        if w is not None:
            now = now or _now()
            due = w.resets_at <= now
            when = text(lang, "b_reset_due") if due else text(lang, "b_reset", when=_short_time(lang, w.resets_at, now))
            figure = ("~" if self.stale or due else "") + f"{round(w.remaining)}% · {when}"
            name = self.name(lang, group=group)
            name = name if len(name) <= BUTTON_LABEL_MAX else name[: BUTTON_LABEL_MAX - 1] + "…"
            return f"{'✓ ' if self.active else ''}{name} · {figure}"
        if self.api_key:
            figure = text(lang, "api_key")
        elif self.signed_out:
            figure = text(lang, "signed_out")
        elif self.remaining is None:
            figure = text(lang, "no_reading")
        else:
            figure = ("~" if self.stale else "") + f"{round(self.remaining)}%"
        return f"{'✓ ' if self.active else ''}{_label(self.name(lang, group=group))} · {figure}"

    def detail(self, lang: str, now: datetime, *, group: bool = False) -> str:
        """The account's line in the menu's text: each window's remaining % with when it
        resets (five-hour: how long until; weekly: the local date and time), per-model
        weekly windows only when the reading has them; "~" on a stale reading. A reading
        with neither window keeps the badge's figure; none at all says the quota is unknown."""
        head = f"{'✓ ' if self.active else ''}{_label(self.name(lang, group=group))} · "
        if self.api_key:
            return head + text(lang, "api_key")
        if self.signed_out:
            return head + text(lang, "signed_out")
        mark = "~" if self.stale else ""
        parts: list[str] = []
        for kind in ("session", "weekly"):
            w = next((w for w in self.windows if w.kind == kind), None)
            if w is None:
                continue
            pct = f"{mark}{round(w.remaining)}%"
            if w.resets_at is None:
                parts.append(text(lang, f"q_{kind}", pct=pct))
            elif kind == "session":
                parts.append(text(lang, "q_session_reset", pct=pct, reset=_in(lang, w.resets_at, now)))
            else:
                parts.append(text(lang, "q_weekly_reset", pct=pct, when=_date(lang, w.resets_at, now)))
        if not parts:  # a CLI whose reading has neither window: the badge's figure, if any
            figure = text(lang, "q_unknown") if self.remaining is None else f"{mark}{round(self.remaining)}%"
            return head + figure
        parts.extend(text(lang, "q_model", model=_label(w.label), pct=f"{mark}{round(w.remaining)}%")
                     for w in self.windows if w.kind == "weekly-model" and w.label)
        return head + text(lang, "q_sep").join(parts)


def parse_callback(data: str) -> str | None:
    """The token of a menu button, or None (OPEN_CALLBACK is not a token)."""
    m = _CALLBACK_RE.match(data or "")
    return m.group(1) if m else None


def parse_command(body: str, words: set[str] = WORDS) -> int | None | bool:
    """``/account [n]`` (``body`` already stripped of an @mention): the 1-based row to
    switch to, None to open the menu, False when it is not /account. ``words`` may add
    the bare word (Mattermost)."""
    parts = (body or "").strip().split()
    if not parts:
        return False
    head = parts[0].lower()
    if "@" in head:
        head = head.split("@", 1)[0]
    if head not in words or len(parts) > 2:
        return False
    if len(parts) == 1:
        return None
    return int(parts[1]) if parts[1].isdigit() else False


def _units(s: str) -> int:
    """Length as Telegram counts it (UTF-16 code units)."""
    return len(s.encode("utf-16-le")) // 2


def _label(s: str) -> str:
    return s if len(s) <= LABEL_MAX else s[: LABEL_MAX - 1] + "…"


@dataclass
class Menu:
    id: str
    location_key: str
    sender_id: str
    lang: str
    agent_key: str
    active_id: str
    rows: list[AccountRow]
    created: float
    fixed_count: int = 0
    message_id: str = ""
    tokens: list[str] = field(default_factory=list)
    # The chat's bound pane as the window reported it (plan tg_6e9f17): its name is
    # what the "switch only this pane" toggle offers; "" = no toggle.
    pane_name: str = ""
    pane_fixed: bool = False  # runs in an account's own folder, not on the live login
    pane_profile: str = ""  # the account it runs on now when fixed
    scope: str = "all"  # all | pane: what an account button switches
    agent_label: str = "Claude"  # the CLI's name as the menu says it
    ttl: float = MENU_TTL_S  # how long its buttons work
    offline_workspace: str = ""  # opened for an offline pane: its workspace, the switch is by CLI

    def current_label(self, *, group: bool = False) -> str:
        return self.label_of(self.active_id, group=group)

    def label_of(self, account_id: str, *, group: bool = False) -> str:
        """The name the menu shows for an account, or its id when the menu has no such row."""
        return next((r.name(self.lang, group=group) for r in self.rows if r.id == account_id), account_id)

    def targets(self) -> list[AccountRow]:
        """The accounts an account button switches to in the menu's scope. Every pane: all
        but the active one. Only the pane: all but the one it runs on now, and never the
        built-in Default, which a single pane is not fixed to (it follows instead)."""
        if self.scope != "pane":
            return [r for r in self.rows if not r.active]
        on = self.pane_profile if self.pane_fixed else self.active_id
        return [r for r in self.rows if r.id not in (on, DEFAULT_ID)]


@dataclass
class Press:
    menu: Menu
    action: str  # switch | cancel | scope | follow
    value: str = ""  # the account id for "switch", the new scope for "scope"


class AccountMenus:
    """The open /account menus and the tokens of their live buttons."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._menus: dict[str, Menu] = {}
        self._tokens: dict[str, tuple[str, str, str]] = {}  # token -> (menu id, action, value)

    def create(self, *, location_key: str, sender_id: str, lang: str, agent_key: str,
               active_id: str, rows: list[AccountRow], fixed_count: int = 0, ttl: float = MENU_TTL_S) -> Menu:
        self._prune()
        while len(self._menus) >= MAX_MENUS:
            self.close(next(iter(self._menus.values())))
        menu = Menu(id=secrets.token_hex(6), location_key=location_key, sender_id=sender_id, lang=lang,
                    agent_key=agent_key, active_id=active_id, rows=rows, created=self._clock(),
                    fixed_count=fixed_count, ttl=ttl)
        self._menus[menu.id] = menu
        return menu

    def press(self, token: str, location_key: str, sender_id: str) -> tuple[Press | None, str]:
        """(press, "") for a live button pressed by the menu's owner in its own chat, else
        (None, "expired" | "not_owner")."""
        self._prune()
        hit = self._tokens.get(token)
        menu = self._menus.get(hit[0]) if hit else None
        if hit is None or menu is None or menu.location_key != location_key:
            return None, "expired"
        if menu.sender_id != sender_id:
            return None, "not_owner"
        return Press(menu, hit[1], hit[2]), ""

    def freeze(self, menu: Menu) -> None:
        """Kill every button the menu shows."""
        for t in menu.tokens:
            self._tokens.pop(t, None)
        menu.tokens = []

    def close(self, menu: Menu) -> None:
        self.freeze(menu)
        self._menus.pop(menu.id, None)

    def body(self, menu: Menu, *, group: bool = False, numbered: bool = False,
             now: datetime | None = None, cmd: str = "/account") -> str:
        """The menu's text: every account's quota line (the current one too). A group chat
        gets the lines numbered and no way to switch; a chat without buttons gets them
        numbered and how to switch by typing. Cut to BODY_MAX with a "N more" line, never
        cutting the current account."""
        lang = menu.lang
        now = now or _now()
        only_pane = bool(menu.pane_name) and menu.scope == "pane" and not group and not numbered
        title = "title_group" if group else "title_pane" if only_pane else "title"
        lines = [text(lang, title, current=_label(menu.current_label(group=group)), agent=menu.agent_label,
                      cmd=cmd)]
        if menu.fixed_count:
            lines.append(text(lang, "fixed", count=menu.fixed_count))
        if menu.pane_name and not group and not numbered:
            lines.append(text(lang, "scope_pane", pane=_label(menu.pane_name)) if menu.scope == "pane"
                         else text(lang, "scope_all"))
        accounts = [(f"{i}. " if group or numbered else "") + r.detail(lang, now, group=group)
                    for i, r in enumerate(menu.rows, 1)]
        tail = [text(lang, "list_hint", cmd=cmd)] if numbered and not group else []
        keep = list(range(len(accounts)))
        while True:
            more = [text(lang, "q_more", count=len(accounts) - len(keep))] if len(keep) < len(accounts) else []
            out = "\n".join([*lines, *(accounts[i] for i in keep), *more, *tail])
            if _units(out) <= BODY_MAX:
                return out
            cut = next((i for i in reversed(keep) if not menu.rows[i].active), None)
            if cut is None:
                return out
            keep.remove(cut)

    def render(self, menu: Menu, now: datetime | None = None) -> tuple[str, list[list[tuple[str, str]]]]:
        """The menu's body and one button per account it switches to, on fresh tokens; with a
        bound pane, the scope toggle too (and "follow again" for a fixed pane)."""
        self.freeze(menu)
        now = now or _now()
        rows = [[self._button(menu, r.shown(menu.lang, now=now), "switch", r.id)] for r in menu.targets()]
        if menu.pane_name and menu.scope == "pane":
            if menu.pane_fixed:
                rows.append([self._button(menu, text(menu.lang, "follow"), "follow")])
            rows.append([self._button(menu, text(menu.lang, "to_all"), "scope", "all")])
        elif menu.pane_name:
            rows.append([self._button(menu, text(menu.lang, "to_pane", pane=_label(menu.pane_name)), "scope", "pane")])
        return self.body(menu, now=now), [*rows, [self._button(menu, text(menu.lang, "cancel"), "cancel")]]

    def render_single(self, menu: Menu, target_id: str, label: str) -> list[list[tuple[str, str]]]:
        """One button switching to ``target_id`` plus cancel: for an offer such as
        "switch back" after an automatic switch."""
        self.freeze(menu)
        return [[self._button(menu, label, "switch", target_id)],
                [self._button(menu, text(menu.lang, "cancel"), "cancel")]]

    def _button(self, menu: Menu, label: str, action: str, value: str = "") -> tuple[str, str]:
        token = "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(TOKEN_LENGTH))
        self._tokens[token] = (menu.id, action, value)
        menu.tokens.append(token)
        return label[:BUTTON_MAX], f"{CALLBACK_PREFIX}{token}"

    def _prune(self) -> None:
        now = self._clock()
        for menu in [m for m in self._menus.values() if now - m.created > m.ttl]:
            self.close(menu)
