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
the menu, so a button works once; a menu dies after MENU_TTL_S.
"""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import quick_menu
from .. import prompt_skills

CALLBACK_PREFIX = "nv6:"
# The usage-limit notice's button: opens a fresh menu for whoever presses it.
OPEN_CALLBACK = "nv6:open"
TOKEN_ALPHABET = quick_menu.TOKEN_ALPHABET
TOKEN_LENGTH = 10
MENU_TTL_S = 600.0
MAX_MENUS = 200
LABEL_MAX = 34
BUTTON_MAX = 60
SWITCH_AGENT = "claude"
DEFAULT_ID = "__default__"
_CALLBACK_RE = re.compile(rf"^nv6:([{TOKEN_ALPHABET}]{{{TOKEN_LENGTH}}})$")
_EMAIL_RE = re.compile(r"([^\s@]{1,3})[^\s@]*@([^\s@]+)")

STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "open": "🔁 切換帳號",
        "title": "🔁 Claude 帳號（目前：{current}）\n按一下切換；每個分格下一次請求就會用新帳號",
        "title_pane": "🔁 Claude 帳號（目前：{current}）\n按一下，只有這一格會換過去",
        "title_group": "🔁 Claude 帳號（目前：{current}）\n群組聊天室不能切換，請私訊 bot 傳 /account",
        "fixed": "有 {count} 個分格固定在帳號自己的資料夾，切換後不會跟著換",
        "signed_out": "尚未登入",
        "default": "Default（內建）",
        "no_reading": "—",
        "api_key": "API 金鑰，依用量計費",
        "cancel": "✖ 取消",
        "cancelled": "已取消切換帳號。",
        "not_owner": "只有開這份選單的人能按。要切換請自己傳 /account。",
        "expired": "這份選單已過期，或目前帳號已經變了。請重傳 /account。",
        "unsupported": "這個分格的 CLI（{agent}）不能從聊天室切換帳號，請到 Navide 視窗操作。",
        "no_accounts": "Claude 只有一個帳號，沒有可以切換的。請到 Navide 視窗的「Add / Manage Accounts…」新增。",
        "no_window": "Navide 視窗沒有回應，沒有切換帳號。",
        "switching": "⏳ 正在把 Claude 切到 {to}…",
        "ok": "✅ Claude 已從 {from} 切到 {to}。",
        "ok_signed_out": "⚠️ Claude 已切到 {to}，但這個帳號沒有可用的登入，Navide 視窗已開始登入流程。",
        "ok_pane": "✅ 這個分格已改用 {to}，其他分格不變。",
        "needs_window": "這次切換需要在 Navide 視窗確認（{code}），沒有切換，請到視窗操作。",
        "confirm_below": "切換到 {to} 之前需要你確認，請看下一則訊息。",
        "failed": "❌ 沒有切換帳號：{error}",
        "audited": "已寫入 Navide Guard 稽核。",
        "list_hint": "回覆 /account <編號> 切換，例如：/account 2",
        "queued": "⏳ 已排入：等 {count} 個分格閒置後，Claude 會切到 {to}，完成後會再通知。",
        "superseded": "↪ 切到 {to} 的請求已被較新的切換取代，沒有執行。",
        "unavailable": "這個版本還沒接上從聊天室切換帳號，請到 Navide 視窗操作。",
        "needs_user": "這次切換需要你到 Navide 視窗處理（{code}），沒有切換。",
        "model_link": "🧠 切換模型",
        "failover_done": "🔄 額度用完，已自動接續：Claude 從 {from} 換到 {to}。",
        "failover_needs_login": "⚠️ 額度用完，Claude 已自動換到 {to}，但這個帳號沒有可用的登入，請到 Navide 視窗登入。",
        "failover_stuck": "⏸ {agent} 額度用完後的自動接續停住了（{reason}），已經 {minutes} 分鐘沒有處理。請到 Navide 視窗切換帳號；{expires} 後會自動結束這次接續。",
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
    },
    "en-US": {
        "open": "🔁 Switch account",
        "title": "🔁 Claude accounts (now: {current})\nTap one to switch; every pane uses it from its next request",
        "title_pane": "🔁 Claude accounts (now: {current})\nTap one to move only this pane",
        "title_group": "🔁 Claude accounts (now: {current})\nA group chat cannot switch; message the bot directly and send /account",
        "fixed": "{count} pane(s) are fixed to an account's own folder and stay put when you switch",
        "signed_out": "Not signed in",
        "default": "Default (built-in)",
        "no_reading": "—",
        "api_key": "API key, billed per use",
        "cancel": "✖ Cancel",
        "cancelled": "Account switch cancelled.",
        "not_owner": "Only the person who opened this menu can use it. Send /account to open your own.",
        "expired": "This menu expired or the active account changed. Send /account again.",
        "unsupported": "This pane's CLI ({agent}) cannot switch accounts from a chat; use the Navide window.",
        "no_accounts": "Claude has only one account, nothing to switch to. Add one under Add / Manage Accounts… in the Navide window.",
        "no_window": "The Navide window did not answer; no account was switched.",
        "switching": "⏳ Switching Claude to {to}…",
        "ok": "✅ Claude switched from {from} to {to}.",
        "ok_signed_out": "⚠️ Claude switched to {to}, but that account has no usable sign-in; the Navide window started one.",
        "ok_pane": "✅ This pane now runs on {to}; other panes stay as they were.",
        "needs_window": "This switch needs a confirmation in the Navide window ({code}); nothing was switched. Use the window.",
        "confirm_below": "Switching to {to} needs your confirmation; see the next message.",
        "failed": "❌ No account was switched: {error}",
        "audited": "Recorded in the Navide Guard audit.",
        "list_hint": "Reply /account <number> to switch, e.g. /account 2",
        "queued": "⏳ Queued: Claude switches to {to} once {count} pane(s) go idle; you will be told when it is done.",
        "superseded": "↪ The switch to {to} was replaced by a newer switch and did not run.",
        "unavailable": "This version cannot switch accounts from a chat yet; use the Navide window.",
        "needs_user": "This switch needs you in the Navide window ({code}); nothing was switched.",
        "model_link": "🧠 Switch model",
        "failover_done": "🔄 Quota ran out, so Navide continued on another account: Claude switched from {from} to {to}.",
        "failover_needs_login": "⚠️ Quota ran out and Claude switched to {to}, but that account has no usable sign-in; sign in from the Navide window.",
        "failover_stuck": "⏸ Automatic continuation for {agent} stopped after the quota ran out ({reason}) and has waited {minutes} min. Switch accounts in the Navide window; this run ends on its own in {expires}.",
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
    },
    "ja-JP": {
        "open": "🔁 アカウント切替",
        "title": "🔁 Claude アカウント（現在：{current}）\nタップで切り替え。各ペインは次のリクエストから使います",
        "title_pane": "🔁 Claude アカウント（現在：{current}）\nタップするとこのペインだけ切り替わります",
        "title_group": "🔁 Claude アカウント（現在：{current}）\nグループでは切り替えできません。bot に直接 /account を送ってください",
        "fixed": "{count} 個のペインはアカウント専用フォルダに固定されており、切り替えても移りません",
        "signed_out": "未ログイン",
        "default": "既定（組み込み）",
        "no_reading": "—",
        "api_key": "API キー（従量課金）",
        "cancel": "✖ キャンセル",
        "cancelled": "アカウントの切り替えをキャンセルしました。",
        "not_owner": "このメニューを開いた人だけが押せます。自分で /account を送ってください。",
        "expired": "このメニューは期限切れか、現在のアカウントが変わりました。/account をもう一度送ってください。",
        "unsupported": "このペインの CLI（{agent}）はチャットからアカウントを切り替えられません。Navide のウィンドウで操作してください。",
        "no_accounts": "Claude のアカウントが 1 つしかなく、切り替え先がありません。Navide の「Add / Manage Accounts…」で追加してください。",
        "no_window": "Navide のウィンドウが応答しません。アカウントは切り替わっていません。",
        "switching": "⏳ Claude を {to} に切り替えています…",
        "ok": "✅ Claude を {from} から {to} に切り替えました。",
        "ok_signed_out": "⚠️ Claude を {to} に切り替えましたが、このアカウントは使えるログインがありません。Navide のウィンドウでログインを始めました。",
        "ok_pane": "✅ このペインは {to} で動くようになりました。ほかのペインはそのままです。",
        "needs_window": "この切り替えは Navide のウィンドウでの確認が必要です（{code}）。切り替えていません。ウィンドウで操作してください。",
        "confirm_below": "{to} に切り替える前に確認が必要です。次のメッセージを見てください。",
        "failed": "❌ アカウントを切り替えられませんでした：{error}",
        "audited": "Navide Guard の監査に記録しました。",
        "list_hint": "/account <番号> で切り替え。例：/account 2",
        "queued": "⏳ 予約しました：{count} 個のペインが待機状態になったら Claude を {to} に切り替え、完了したらお知らせします。",
        "superseded": "↪ {to} への切り替えは新しい切り替えに置き換えられ、実行されませんでした。",
        "unavailable": "このバージョンではまだチャットからアカウントを切り替えられません。Navide のウィンドウで操作してください。",
        "needs_user": "この切り替えは Navide のウィンドウでの操作が必要です（{code}）。切り替えていません。",
        "model_link": "🧠 モデル切替",
        "failover_done": "🔄 クォータが切れたため自動で継続しました：Claude を {from} から {to} に切り替えました。",
        "failover_needs_login": "⚠️ クォータが切れ、Claude は {to} に切り替わりましたが、このアカウントには使えるログインがありません。Navide のウィンドウでログインしてください。",
        "failover_stuck": "⏸ {agent} のクォータ切れ後の自動継続が止まったまま {minutes} 分経過しました（{reason}）。Navide のウィンドウでアカウントを切り替えてください。{expires} 後にこの継続は自動で終了します。",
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
    },
    "zh-CN": {
        "open": "🔁 切换账号",
        "title": "🔁 Claude 账号（当前：{current}）\n点一下切换；每个分格下一次请求就会用新账号",
        "title_pane": "🔁 Claude 账号（当前：{current}）\n按一下，只有这一格会换过去",
        "title_group": "🔁 Claude 账号（当前：{current}）\n群组聊天不能切换，请私聊 bot 发送 /account",
        "fixed": "有 {count} 个分格固定在账号自己的文件夹，切换后不会跟着换",
        "signed_out": "尚未登录",
        "default": "Default（内置）",
        "no_reading": "—",
        "api_key": "API 密钥，按用量计费",
        "cancel": "✖ 取消",
        "cancelled": "已取消切换账号。",
        "not_owner": "只有打开这份菜单的人能按。要切换请自己发 /account。",
        "expired": "这份菜单已过期，或当前账号已经变了。请重新发送 /account。",
        "unsupported": "这个分格的 CLI（{agent}）不能从聊天切换账号，请到 Navide 窗口操作。",
        "no_accounts": "Claude 只有一个账号，没有可以切换的。请在 Navide 窗口的“Add / Manage Accounts…”添加。",
        "no_window": "Navide 窗口没有响应，没有切换账号。",
        "switching": "⏳ 正在把 Claude 切到 {to}…",
        "ok": "✅ Claude 已从 {from} 切到 {to}。",
        "ok_signed_out": "⚠️ Claude 已切到 {to}，但这个账号没有可用的登录，Navide 窗口已开始登录流程。",
        "ok_pane": "✅ 这个分格已改用 {to}，其他分格不变。",
        "needs_window": "这次切换需要在 Navide 窗口确认（{code}），没有切换，请到窗口操作。",
        "confirm_below": "切换到 {to} 之前需要你确认，请看下一条消息。",
        "failed": "❌ 没有切换账号：{error}",
        "audited": "已写入 Navide Guard 审计。",
        "list_hint": "回复 /account <编号> 切换，例如：/account 2",
        "queued": "⏳ 已排入：等 {count} 个分格空闲后，Claude 会切到 {to}，完成后会再通知。",
        "superseded": "↪ 切到 {to} 的请求已被较新的切换取代，没有执行。",
        "unavailable": "这个版本还没接上从聊天切换账号，请到 Navide 窗口操作。",
        "needs_user": "这次切换需要你到 Navide 窗口处理（{code}），没有切换。",
        "model_link": "🧠 切换模型",
        "failover_done": "🔄 额度用完，已自动接续：Claude 从 {from} 换到 {to}。",
        "failover_needs_login": "⚠️ 额度用完，Claude 已自动换到 {to}，但这个账号没有可用的登录，请到 Navide 窗口登录。",
        "failover_stuck": "⏸ {agent} 额度用完后的自动接续停住了（{reason}），已经 {minutes} 分钟没有处理。请到 Navide 窗口切换账号；{expires} 后会自动结束这次接续。",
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
    },
    "ko-KR": {
        "open": "🔁 계정 전환",
        "title": "🔁 Claude 계정 (현재: {current})\n눌러서 전환하면 모든 창이 다음 요청부터 사용해요",
        "title_pane": "🔁 Claude 계정 (현재: {current})\n누르면 이 창만 바뀌어요",
        "title_group": "🔁 Claude 계정 (현재: {current})\n그룹 채팅에서는 전환할 수 없어요. bot에게 직접 /account를 보내 주세요",
        "fixed": "{count}개 창은 계정 전용 폴더에 고정되어 있어 전환해도 그대로예요",
        "signed_out": "로그인 안 됨",
        "default": "기본값(기본 제공)",
        "no_reading": "—",
        "api_key": "API 키, 사용량 과금",
        "cancel": "✖ 취소",
        "cancelled": "계정 전환을 취소했어요.",
        "not_owner": "이 메뉴를 연 사람만 누를 수 있어요. 직접 /account를 보내 주세요.",
        "expired": "메뉴가 만료되었거나 현재 계정이 바뀌었어요. /account를 다시 보내 주세요.",
        "unsupported": "이 창의 CLI({agent})는 채팅에서 계정을 전환할 수 없어요. Navide 창에서 해 주세요.",
        "no_accounts": "Claude 계정이 하나뿐이라 전환할 곳이 없어요. Navide 창의 Add / Manage Accounts…에서 추가하세요.",
        "no_window": "Navide 창이 응답하지 않아 계정을 전환하지 않았어요.",
        "switching": "⏳ Claude를 {to}(으)로 전환하는 중…",
        "ok": "✅ Claude를 {from}에서 {to}(으)로 전환했어요.",
        "ok_signed_out": "⚠️ Claude를 {to}(으)로 전환했지만 이 계정에 사용할 수 있는 로그인이 없어 Navide 창에서 로그인을 시작했어요.",
        "ok_pane": "✅ 이 창은 이제 {to}(으)로 실행돼요. 다른 창은 그대로예요.",
        "needs_window": "이 전환은 Navide 창에서 확인이 필요해요({code}). 전환하지 않았어요. 창에서 해 주세요.",
        "confirm_below": "{to}(으)로 전환하기 전에 확인이 필요해요. 다음 메시지를 확인하세요.",
        "failed": "❌ 계정을 전환하지 못했어요: {error}",
        "audited": "Navide Guard 감사 기록에 남겼어요.",
        "list_hint": "/account <번호>로 답하면 전환돼요. 예: /account 2",
        "queued": "⏳ 예약됨: {count}개 창이 유휴 상태가 되면 Claude를 {to}(으)로 전환하고, 끝나면 알려 드려요.",
        "superseded": "↪ {to}(으)로의 전환은 더 새로운 전환으로 대체되어 실행되지 않았어요.",
        "unavailable": "이 버전은 아직 채팅에서 계정을 전환할 수 없어요. Navide 창에서 해 주세요.",
        "needs_user": "이 전환은 Navide 창에서 처리해야 해요({code}). 전환하지 않았어요.",
        "model_link": "🧠 모델 전환",
        "failover_done": "🔄 할당량이 소진되어 자동으로 이어갑니다: Claude를 {from}에서 {to}(으)로 전환했습니다.",
        "failover_needs_login": "⚠️ 할당량이 소진되어 Claude가 {to}(으)로 전환됐지만 이 계정에 사용할 수 있는 로그인이 없습니다. Navide 창에서 로그인하세요.",
        "failover_stuck": "⏸ {agent} 할당량 소진 후 자동 이어가기가 멈춘 지 {minutes}분이 지났습니다({reason}). Navide 창에서 계정을 전환하세요. {expires} 후 이번 이어가기는 자동으로 종료됩니다.",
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
    },
    "es-ES": {
        "open": "🔁 Cambiar cuenta",
        "title": "🔁 Cuentas de Claude (ahora: {current})\nToca una para cambiar; cada panel la usa desde su siguiente petición",
        "title_pane": "🔁 Cuentas de Claude (ahora: {current})\nToca una para cambiar solo este panel",
        "title_group": "🔁 Cuentas de Claude (ahora: {current})\nUn grupo no puede cambiar; escribe al bot en privado y envía /account",
        "fixed": "{count} panel(es) están fijados a la carpeta propia de una cuenta y no cambian",
        "signed_out": "Sin sesión iniciada",
        "default": "Predeterminada (integrada)",
        "no_reading": "—",
        "api_key": "clave de API, pago por uso",
        "cancel": "✖ Cancelar",
        "cancelled": "Cambio de cuenta cancelado.",
        "not_owner": "Solo quien abrió este menú puede usarlo. Envía /account para abrir el tuyo.",
        "expired": "Este menú caducó o la cuenta activa cambió. Envía /account de nuevo.",
        "unsupported": "La CLI de este panel ({agent}) no puede cambiar de cuenta desde un chat; usa la ventana de Navide.",
        "no_accounts": "Claude solo tiene una cuenta; no hay a cuál cambiar. Añade una en Add / Manage Accounts… en la ventana de Navide.",
        "no_window": "La ventana de Navide no respondió; no se cambió de cuenta.",
        "switching": "⏳ Cambiando Claude a {to}…",
        "ok": "✅ Claude cambió de {from} a {to}.",
        "ok_signed_out": "⚠️ Claude cambió a {to}, pero esa cuenta no tiene una sesión válida; la ventana de Navide inició una.",
        "ok_pane": "✅ Este panel ahora usa {to}; los demás paneles no cambian.",
        "needs_window": "Este cambio necesita confirmarse en la ventana de Navide ({code}); no se cambió nada. Usa la ventana.",
        "confirm_below": "Cambiar a {to} necesita tu confirmación; mira el siguiente mensaje.",
        "failed": "❌ No se cambió de cuenta: {error}",
        "audited": "Registrado en la auditoría de Navide Guard.",
        "list_hint": "Responde /account <número> para cambiar, p. ej. /account 2",
        "queued": "⏳ En cola: Claude cambiará a {to} cuando {count} panel(es) queden inactivos; te avisaremos al terminar.",
        "superseded": "↪ El cambio a {to} fue reemplazado por uno más reciente y no se hizo.",
        "unavailable": "Esta versión aún no puede cambiar de cuenta desde un chat; usa la ventana de Navide.",
        "needs_user": "Este cambio necesita que vayas a la ventana de Navide ({code}); no se cambió nada.",
        "model_link": "🧠 Cambiar modelo",
        "failover_done": "🔄 Se agotó la cuota y Navide siguió con otra cuenta: Claude cambió de {from} a {to}.",
        "failover_needs_login": "⚠️ Se agotó la cuota y Claude cambió a {to}, pero esa cuenta no tiene un inicio de sesión válido; inicia sesión en la ventana de Navide.",
        "failover_stuck": "⏸ La continuación automática de {agent} se detuvo al agotarse la cuota ({reason}) y lleva {minutes} min esperando. Cambia de cuenta en la ventana de Navide; este intento termina solo en {expires}.",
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
    },
    "fr-FR": {
        "open": "🔁 Changer de compte",
        "title": "🔁 Comptes Claude (actuel : {current})\nTouchez-en un pour changer ; chaque panneau l’utilise dès sa prochaine requête",
        "title_pane": "🔁 Comptes Claude (actuel : {current})\nTouchez-en un pour changer seulement ce panneau",
        "title_group": "🔁 Comptes Claude (actuel : {current})\nUn groupe ne peut pas changer ; écrivez au bot en privé et envoyez /account",
        "fixed": "{count} panneau(x) fixé(s) au dossier propre d’un compte ne suivent pas le changement",
        "signed_out": "Non connecté",
        "default": "Par défaut (intégré)",
        "no_reading": "—",
        "api_key": "clé d’API, facturée à l’usage",
        "cancel": "✖ Annuler",
        "cancelled": "Changement de compte annulé.",
        "not_owner": "Seule la personne qui a ouvert ce menu peut s’en servir. Envoyez /account pour ouvrir le vôtre.",
        "expired": "Ce menu a expiré ou le compte actif a changé. Renvoyez /account.",
        "unsupported": "La CLI de ce panneau ({agent}) ne peut pas changer de compte depuis un chat ; utilisez la fenêtre Navide.",
        "no_accounts": "Claude n’a qu’un compte, rien vers quoi changer. Ajoutez-en un via Add / Manage Accounts… dans la fenêtre Navide.",
        "no_window": "La fenêtre Navide n’a pas répondu ; aucun compte n’a été changé.",
        "switching": "⏳ Passage de Claude à {to}…",
        "ok": "✅ Claude est passé de {from} à {to}.",
        "ok_signed_out": "⚠️ Claude est passé à {to}, mais ce compte n’a pas de connexion utilisable ; la fenêtre Navide en a lancé une.",
        "ok_pane": "✅ Ce panneau utilise maintenant {to}. Les autres panneaux ne changent pas.",
        "needs_window": "Ce changement doit être confirmé dans la fenêtre Navide ({code}) ; rien n’a été changé. Utilisez la fenêtre.",
        "confirm_below": "Passer à {to} demande votre confirmation\u00a0; voyez le message suivant.",
        "failed": "❌ Aucun compte n’a été changé : {error}",
        "audited": "Consigné dans l’audit Navide Guard.",
        "list_hint": "Répondez /account <numéro> pour changer, par ex. /account 2",
        "queued": "⏳ En file : Claude passera à {to} quand {count} panneau(x) seront inactifs ; vous serez prévenu à la fin.",
        "superseded": "↪ Le passage à {to} a été remplacé par un changement plus récent et n’a pas eu lieu.",
        "unavailable": "Cette version ne peut pas encore changer de compte depuis un chat ; utilisez la fenêtre Navide.",
        "needs_user": "Ce changement demande votre intervention dans la fenêtre Navide ({code}) ; rien n’a été changé.",
        "model_link": "🧠 Changer de modèle",
        "failover_done": "🔄 Quota épuisé, Navide a continué sur un autre compte : Claude est passé de {from} à {to}.",
        "failover_needs_login": "⚠️ Quota épuisé et Claude est passé à {to}, mais ce compte n'a pas de connexion utilisable ; connectez-vous depuis la fenêtre Navide.",
        "failover_stuck": "⏸ La reprise automatique de {agent} s'est arrêtée après l'épuisement du quota ({reason}) et attend depuis {minutes} min. Changez de compte dans la fenêtre Navide ; cette tentative se termine seule dans {expires}.",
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
    },
    "de-DE": {
        "open": "🔁 Konto wechseln",
        "title": "🔁 Claude-Konten (aktuell: {current})\nTippe eines an, um zu wechseln; jeder Bereich nutzt es ab seiner nächsten Anfrage",
        "title_pane": "🔁 Claude-Konten (aktuell: {current})\nTippe auf eines, um nur diesen Bereich zu wechseln",
        "title_group": "🔁 Claude-Konten (aktuell: {current})\nIn einer Gruppe kann nicht gewechselt werden; schreib dem Bot direkt und sende /account",
        "fixed": "{count} Bereich(e) sind an den eigenen Ordner eines Kontos gebunden und wechseln nicht mit",
        "signed_out": "Nicht angemeldet",
        "default": "Standard (integriert)",
        "no_reading": "—",
        "api_key": "API-Schlüssel, nutzungsbasiert abgerechnet",
        "cancel": "✖ Abbrechen",
        "cancelled": "Kontowechsel abgebrochen.",
        "not_owner": "Nur wer dieses Menü geöffnet hat, kann es benutzen. Sende /account für ein eigenes.",
        "expired": "Dieses Menü ist abgelaufen oder das aktive Konto hat sich geändert. Sende /account erneut.",
        "unsupported": "Die CLI dieses Bereichs ({agent}) kann das Konto nicht aus einem Chat wechseln; nutze das Navide-Fenster.",
        "no_accounts": "Claude hat nur ein Konto, es gibt nichts zu wechseln. Füge eines über Add / Manage Accounts… im Navide-Fenster hinzu.",
        "no_window": "Das Navide-Fenster hat nicht geantwortet; kein Konto wurde gewechselt.",
        "switching": "⏳ Claude wird zu {to} gewechselt…",
        "ok": "✅ Claude wurde von {from} zu {to} gewechselt.",
        "ok_signed_out": "⚠️ Claude wurde zu {to} gewechselt, aber dieses Konto hat keine nutzbare Anmeldung; das Navide-Fenster hat eine gestartet.",
        "ok_pane": "✅ Dieser Bereich läuft jetzt mit {to}; die anderen Bereiche bleiben unverändert.",
        "needs_window": "Dieser Wechsel muss im Navide-Fenster bestätigt werden ({code}); nichts wurde gewechselt. Nutze das Fenster.",
        "confirm_below": "Der Wechsel zu {to} braucht deine Bestätigung; siehe die nächste Nachricht.",
        "failed": "❌ Kein Konto gewechselt: {error}",
        "audited": "Im Navide-Guard-Protokoll vermerkt.",
        "list_hint": "Antworte /account <Nummer> zum Wechseln, z. B. /account 2",
        "queued": "⏳ Eingereiht: Claude wechselt zu {to}, sobald {count} Bereich(e) untätig sind; du bekommst danach Bescheid.",
        "superseded": "↪ Der Wechsel zu {to} wurde durch einen neueren ersetzt und nicht ausgeführt.",
        "unavailable": "Diese Version kann das Konto noch nicht aus einem Chat wechseln; nutze das Navide-Fenster.",
        "needs_user": "Dieser Wechsel braucht dich im Navide-Fenster ({code}); nichts wurde gewechselt.",
        "model_link": "🧠 Modell wechseln",
        "failover_done": "🔄 Kontingent aufgebraucht, Navide macht mit einem anderen Konto weiter: Claude wechselte von {from} zu {to}.",
        "failover_needs_login": "⚠️ Kontingent aufgebraucht und Claude wechselte zu {to}, aber dieses Konto hat keine gültige Anmeldung; melde dich im Navide-Fenster an.",
        "failover_stuck": "⏸ Die automatische Fortsetzung für {agent} ist nach dem aufgebrauchten Kontingent stehen geblieben ({reason}) und wartet seit {minutes} Min. Wechsle das Konto im Navide-Fenster; dieser Versuch endet von selbst in {expires}.",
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
    },
    "pt-BR": {
        "open": "🔁 Trocar conta",
        "title": "🔁 Contas do Claude (agora: {current})\nToque em uma para trocar; cada painel a usa a partir da próxima requisição",
        "title_pane": "🔁 Contas do Claude (agora: {current})\nToque em uma para trocar só este painel",
        "title_group": "🔁 Contas do Claude (agora: {current})\nUm grupo não pode trocar; fale com o bot no privado e envie /account",
        "fixed": "{count} painel(is) estão fixos na pasta própria de uma conta e não trocam",
        "signed_out": "Sem login",
        "default": "Padrão (integrada)",
        "no_reading": "—",
        "api_key": "chave de API, cobrança por uso",
        "cancel": "✖ Cancelar",
        "cancelled": "Troca de conta cancelada.",
        "not_owner": "Só quem abriu este menu pode usá-lo. Envie /account para abrir o seu.",
        "expired": "Este menu expirou ou a conta ativa mudou. Envie /account de novo.",
        "unsupported": "A CLI deste painel ({agent}) não pode trocar de conta por um chat; use a janela do Navide.",
        "no_accounts": "O Claude só tem uma conta; não há para qual trocar. Adicione uma em Add / Manage Accounts… na janela do Navide.",
        "no_window": "A janela do Navide não respondeu; nenhuma conta foi trocada.",
        "switching": "⏳ Trocando o Claude para {to}…",
        "ok": "✅ O Claude trocou de {from} para {to}.",
        "ok_signed_out": "⚠️ O Claude trocou para {to}, mas essa conta não tem login utilizável; a janela do Navide iniciou um.",
        "ok_pane": "✅ Este painel agora usa {to}; os outros painéis não mudam.",
        "needs_window": "Esta troca precisa de confirmação na janela do Navide ({code}); nada foi trocado. Use a janela.",
        "confirm_below": "Trocar para {to} precisa da sua confirmação; veja a próxima mensagem.",
        "failed": "❌ Nenhuma conta foi trocada: {error}",
        "audited": "Registrado na auditoria do Navide Guard.",
        "list_hint": "Responda /account <número> para trocar, por exemplo /account 2",
        "queued": "⏳ Na fila: o Claude troca para {to} quando {count} painel(is) ficarem ociosos; você será avisado ao terminar.",
        "superseded": "↪ A troca para {to} foi substituída por uma mais recente e não aconteceu.",
        "unavailable": "Esta versão ainda não troca de conta por um chat; use a janela do Navide.",
        "needs_user": "Esta troca precisa de você na janela do Navide ({code}); nada foi trocado.",
        "model_link": "🧠 Trocar modelo",
        "failover_done": "🔄 A cota acabou e o Navide continuou em outra conta: o Claude trocou de {from} para {to}.",
        "failover_needs_login": "⚠️ A cota acabou e o Claude trocou para {to}, mas essa conta não tem um login válido; entre pela janela do Navide.",
        "failover_stuck": "⏸ A continuação automática do {agent} parou depois que a cota acabou ({reason}) e está esperando há {minutes} min. Troque de conta na janela do Navide; esta tentativa termina sozinha em {expires}.",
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
    },
    "ru-RU": {
        "open": "🔁 Сменить аккаунт",
        "title": "🔁 Аккаунты Claude (сейчас: {current})\nНажмите, чтобы переключить; каждая панель использует его со следующего запроса",
        "title_pane": "🔁 Аккаунты Claude (сейчас: {current})\nНажмите, чтобы переключить только эту панель",
        "title_group": "🔁 Аккаунты Claude (сейчас: {current})\nВ группе переключать нельзя; напишите боту лично и отправьте /account",
        "fixed": "Панелей, закреплённых за папкой аккаунта: {count}; при переключении они не меняются",
        "signed_out": "Вход не выполнен",
        "default": "По умолчанию (встроенный)",
        "no_reading": "—",
        "api_key": "API-ключ, оплата по использованию",
        "cancel": "✖ Отмена",
        "cancelled": "Смена аккаунта отменена.",
        "not_owner": "Пользоваться меню может только тот, кто его открыл. Отправьте /account, чтобы открыть своё.",
        "expired": "Меню устарело или активный аккаунт сменился. Отправьте /account ещё раз.",
        "unsupported": "CLI этой панели ({agent}) не может сменить аккаунт из чата; используйте окно Navide.",
        "no_accounts": "У Claude только один аккаунт, переключаться не на что. Добавьте аккаунт через Add / Manage Accounts… в окне Navide.",
        "no_window": "Окно Navide не ответило; аккаунт не сменён.",
        "switching": "⏳ Переключаю Claude на {to}…",
        "ok": "✅ Claude переключён с {from} на {to}.",
        "ok_signed_out": "⚠️ Claude переключён на {to}, но у этого аккаунта нет рабочего входа; окно Navide начало вход.",
        "ok_pane": "✅ Эта панель теперь работает на {to}; остальные панели не изменились.",
        "needs_window": "Это переключение нужно подтвердить в окне Navide ({code}); ничего не изменено. Используйте окно.",
        "confirm_below": "Переход на {to} нужно подтвердить; см. следующее сообщение.",
        "failed": "❌ Аккаунт не сменён: {error}",
        "audited": "Записано в аудит Navide Guard.",
        "list_hint": "Ответьте /account <номер>, например /account 2",
        "queued": "⏳ В очереди: Claude переключится на {to}, когда освободятся панели ({count}); по завершении придёт уведомление.",
        "superseded": "↪ Переключение на {to} заменено более новым и не выполнено.",
        "unavailable": "Эта версия пока не умеет менять аккаунт из чата; используйте окно Navide.",
        "needs_user": "Для этого переключения нужно ваше действие в окне Navide ({code}); ничего не изменено.",
        "model_link": "🧠 Сменить модель",
        "failover_done": "🔄 Квота закончилась, Navide продолжил на другом аккаунте: Claude переключён с {from} на {to}.",
        "failover_needs_login": "⚠️ Квота закончилась, Claude переключён на {to}, но у этого аккаунта нет рабочего входа; войдите в окне Navide.",
        "failover_stuck": "⏸ Автоматическое продолжение для {agent} остановилось после исчерпания квоты ({reason}) и ждёт уже {minutes} мин. Переключите аккаунт в окне Navide; эта попытка завершится сама через {expires}.",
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
    },
    "vi-VN": {
        "open": "🔁 Đổi tài khoản",
        "title": "🔁 Tài khoản Claude (hiện tại: {current})\nBấm để đổi; mọi pane dùng nó từ yêu cầu kế tiếp",
        "title_pane": "🔁 Tài khoản Claude (hiện tại: {current})\nChạm để chỉ đổi pane này",
        "title_group": "🔁 Tài khoản Claude (hiện tại: {current})\nNhóm không đổi được; hãy nhắn riêng cho bot và gửi /account",
        "fixed": "{count} pane được gắn vào thư mục riêng của một tài khoản và không đổi theo",
        "signed_out": "Chưa đăng nhập",
        "default": "Mặc định (tích hợp sẵn)",
        "no_reading": "—",
        "api_key": "Khóa API, tính phí theo mức dùng",
        "cancel": "✖ Hủy",
        "cancelled": "Đã hủy đổi tài khoản.",
        "not_owner": "Chỉ người mở menu này mới bấm được. Hãy gửi /account để mở menu của bạn.",
        "expired": "Menu đã hết hạn hoặc tài khoản đang dùng đã đổi. Hãy gửi lại /account.",
        "unsupported": "CLI của pane này ({agent}) không đổi tài khoản từ chat được; hãy dùng cửa sổ Navide.",
        "no_accounts": "Claude chỉ có một tài khoản, không có gì để đổi. Thêm tài khoản ở Add / Manage Accounts… trong cửa sổ Navide.",
        "no_window": "Cửa sổ Navide không phản hồi; chưa đổi tài khoản.",
        "switching": "⏳ Đang đổi Claude sang {to}…",
        "ok": "✅ Claude đã đổi từ {from} sang {to}.",
        "ok_signed_out": "⚠️ Claude đã đổi sang {to}, nhưng tài khoản này chưa có đăng nhập dùng được; cửa sổ Navide đã bắt đầu đăng nhập.",
        "ok_pane": "✅ Pane này giờ chạy trên {to}; các pane khác giữ nguyên.",
        "needs_window": "Lần đổi này cần xác nhận trong cửa sổ Navide ({code}); chưa đổi gì. Hãy dùng cửa sổ.",
        "confirm_below": "Cần bạn xác nhận trước khi đổi sang {to}; xem tin nhắn tiếp theo.",
        "failed": "❌ Chưa đổi tài khoản: {error}",
        "audited": "Đã ghi vào nhật ký Navide Guard.",
        "list_hint": "Trả lời /account <số> để đổi, ví dụ /account 2",
        "queued": "⏳ Đã xếp hàng: Claude sẽ đổi sang {to} khi {count} pane rảnh; sẽ báo khi xong.",
        "superseded": "↪ Yêu cầu đổi sang {to} đã được thay bằng yêu cầu mới hơn và không chạy.",
        "unavailable": "Phiên bản này chưa đổi tài khoản từ chat được; hãy dùng cửa sổ Navide.",
        "needs_user": "Lần đổi này cần bạn xử lý trong cửa sổ Navide ({code}); chưa đổi gì.",
        "model_link": "🧠 Đổi mô hình",
        "failover_done": "🔄 Hết hạn mức, Navide đã tiếp tục bằng tài khoản khác: Claude đổi từ {from} sang {to}.",
        "failover_needs_login": "⚠️ Hết hạn mức và Claude đã đổi sang {to}, nhưng tài khoản này chưa có đăng nhập dùng được; hãy đăng nhập trong cửa sổ Navide.",
        "failover_stuck": "⏸ Việc tự động tiếp tục cho {agent} đã dừng sau khi hết hạn mức ({reason}) và đã chờ {minutes} phút. Hãy đổi tài khoản trong cửa sổ Navide; lượt này sẽ tự kết thúc sau {expires}.",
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
    },
}


def text(lang: str, key: str, **kw: Any) -> str:
    table = STRINGS.get(lang) or STRINGS[prompt_skills.DEFAULT_LANGUAGE]
    template = table.get(key) or STRINGS[prompt_skills.DEFAULT_LANGUAGE][key]
    return template.format(**kw) if kw else template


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
        )

    def name(self, lang: str, *, group: bool = False) -> str:
        if group and self.group_label is not None:
            return self.group_label or text(lang, "default")
        return text(lang, "default") if self.builtin else self.label

    def shown(self, lang: str, *, group: bool = False) -> str:
        if self.api_key:
            figure = text(lang, "api_key")
        elif self.signed_out:
            figure = text(lang, "signed_out")
        elif self.remaining is None:
            figure = text(lang, "no_reading")
        else:
            figure = ("~" if self.stale else "") + f"{round(self.remaining)}%"
        return f"{'✓ ' if self.active else ''}{_label(self.name(lang, group=group))} · {figure}"


def parse_callback(data: str) -> str | None:
    """The token of a menu button, or None (OPEN_CALLBACK is not a token)."""
    m = _CALLBACK_RE.match(data or "")
    return m.group(1) if m else None


def parse_command(body: str) -> int | None | bool:
    """``/account [n]`` (``body`` already stripped of an @mention): the 1-based row to
    switch to, None to open the menu, False when it is not /account."""
    parts = (body or "").strip().split()
    if not parts:
        return False
    head = parts[0].lower()
    if "@" in head:
        head = head.split("@", 1)[0]
    if head not in ("/account", "/accounts") or len(parts) > 2:
        return False
    if len(parts) == 1:
        return None
    return int(parts[1]) if parts[1].isdigit() else False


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
               active_id: str, rows: list[AccountRow], fixed_count: int = 0) -> Menu:
        self._prune()
        while len(self._menus) >= MAX_MENUS:
            self.close(next(iter(self._menus.values())))
        menu = Menu(id=secrets.token_hex(6), location_key=location_key, sender_id=sender_id, lang=lang,
                    agent_key=agent_key, active_id=active_id, rows=rows, created=self._clock(),
                    fixed_count=fixed_count)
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

    def body(self, menu: Menu, *, group: bool = False, numbered: bool = False) -> str:
        """The menu's text. A group chat gets the numbered list and no way to switch; a
        chat without buttons gets the numbered list and how to switch by typing."""
        lang = menu.lang
        only_pane = bool(menu.pane_name) and menu.scope == "pane" and not group and not numbered
        title = "title_group" if group else "title_pane" if only_pane else "title"
        lines = [text(lang, title, current=_label(menu.current_label(group=group)))]
        if menu.fixed_count:
            lines.append(text(lang, "fixed", count=menu.fixed_count))
        if menu.pane_name and not group and not numbered:
            lines.append(text(lang, "scope_pane", pane=_label(menu.pane_name)) if menu.scope == "pane"
                         else text(lang, "scope_all"))
        if group or numbered:
            lines.extend(f"{i}. {r.shown(lang, group=group)}" for i, r in enumerate(menu.rows, 1))
        if numbered and not group:
            lines.append(text(lang, "list_hint"))
        return "\n".join(lines)

    def render(self, menu: Menu) -> tuple[str, list[list[tuple[str, str]]]]:
        """The menu's body and one button per account it switches to, on fresh tokens; with a
        bound pane, the scope toggle too (and "follow again" for a fixed pane)."""
        self.freeze(menu)
        rows = [[self._button(menu, r.shown(menu.lang), "switch", r.id)] for r in menu.targets()]
        if menu.pane_name and menu.scope == "pane":
            if menu.pane_fixed:
                rows.append([self._button(menu, text(menu.lang, "follow"), "follow")])
            rows.append([self._button(menu, text(menu.lang, "to_all"), "scope", "all")])
        elif menu.pane_name:
            rows.append([self._button(menu, text(menu.lang, "to_pane", pane=_label(menu.pane_name)), "scope", "pane")])
        return self.body(menu), [*rows, [self._button(menu, text(menu.lang, "cancel"), "cancel")]]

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
        cutoff = self._clock() - MENU_TTL_S
        for menu in [m for m in self._menus.values() if m.created < cutoff]:
            self.close(menu)
