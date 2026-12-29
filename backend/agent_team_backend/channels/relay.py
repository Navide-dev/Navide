"""Permission / question relay (Phase F): answer a pane's awaiting prompt from chat.

Always on for every configured platform; Navide Guard screens each approval. A request id is 5
letters a-z without ``l`` (Claude Code channels format) and is single-use: it
expires when answered, when the pane leaves awaiting, or after 30 minutes.

Answers: ``yes <id>`` / ``no <id>`` (also ``y`` / ``n``) for a permission,
``<n> <id>`` for a question option, ``<n>,<m> <id>`` for the boxes of a
multi-select question, ``<n> <id> <text>`` for a free-text row ("Type
something", alone or among the boxes), or a button whose callback data is
``nv1:<id>:<choice>`` (choice ``y`` / ``n`` / ``1``..``9``, well under
Telegram's 64-byte limit). Where the buttons can be redrawn in place, a private
chat's permission card keeps its permanent-allow rows behind ``more`` (更多選項),
which swaps the buttons to those rows and ``back``; the rows keep their numbers. A multi-select question's buttons tick and untick its
boxes (``t1``..``t9``) on a platform that can redraw them, and ``s`` sends the
boxes ticked; the ticks live on the request, so they go with it. The text is typed into the pane's own text box and
nowhere else; the keys that do it are fixed (src/renderer/src/lib/paneAnswerKeys.ts).

A permanent-allow option ("don't ask again", "always allow", "for this session" …)
is offered and accepted only in a private chat, from an allowlisted sender, and only
where the CLI's own menu has it: each gets a button named for its scope. A group
chat never presses one.
"""

from __future__ import annotations

import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..paid_option import paid_menu_rows
from .base import Location
from .quick_menu import strip_mention

ID_ALPHABET = "abcdefghijkmnopqrstuvwxyz"
ID_LENGTH = 5
REQUEST_TTL_S = 1800.0
MAX_BUTTON_OPTIONS = 9
CALLBACK_PREFIX = "nv1:"

_CHOICE = r"yes|y|no|n|[1-9](?:\s*[,，、]\s*[1-9])*"
_TEXT_ANSWER_RE = re.compile(
    rf"^\s*({_CHOICE})\s+([{ID_ALPHABET}]{{{ID_LENGTH}}})(?:\s+(.+?))?\s*$", re.IGNORECASE | re.DOTALL)
_CALLBACK_RE = re.compile(rf"^nv1:([{ID_ALPHABET}]{{{ID_LENGTH}}}):(y|n|[1-9]|t[1-9]|s|more|back)$")
#: The buttons that swap a card's buttons in place (``more`` / ``back``).
_SWAP_RE = re.compile(rf"^nv1:[{ID_ALPHABET}]{{{ID_LENGTH}}}:(?:more|back)$")
_BARE_ANSWER_RE = re.compile(rf"^\s*({_CHOICE})(?:\s+(.+?))?\s*$", re.IGNORECASE | re.DOTALL)

# Vendors whose prompts Navide can answer with keys. Keep in sync with MENU_VENDORS,
# LINE_PROMPT_VENDORS, HOTKEY_VENDORS, CURSOR_MENU_VENDORS, CHOICE_ROW_VENDORS,
# SELECT_VENDORS, HINTED_MENU_VENDORS, BOXED_ROW_VENDORS, NUMBERED_MENU_VENDORS and
# ARROW_MENU_VENDORS in src/renderer/src/lib/paneAnswerKeys.ts.
ANSWERABLE_AGENTS = frozenset({
    "claude", "codex", "aider", "grok", "antigravity", "goose", "copilot", "qwen", "opencode",
    "kilo", "cursor", "droid", "kimi", "muse", "mcode", "pi",
})

# Vendors that ask only through a menu, so a screen with no menu on it holds
# nothing to answer. Keep in sync with MENU_VENDORS, CURSOR_MENU_VENDORS,
# HINTED_MENU_VENDORS, BOXED_ROW_VENDORS, NUMBERED_MENU_VENDORS and ARROW_MENU_VENDORS
# in paneAnswerKeys.ts.
MENU_AGENTS = frozenset({
    "claude", "codex", "antigravity", "copilot", "qwen", "cursor", "droid", "kimi", "muse",
    "mcode", "pi",
})

# Vendors whose multi-select menus and free-text rows Navide can fill in:
# claude's (TEXT_MENU_VENDORS), kimi's question dialog (questionTabKeys) and
# mcode's Ask pages (mcodeMultiKeys), in src/renderer/src/lib/paneAnswerKeys.ts.
TEXT_MENU_AGENTS = frozenset({"claude", "kimi", "mcode"})

# Vendors whose free-text rows Navide can type into: claude's, agy's
# "Write-in..." row (writeInKeys), kimi's "Other" (questionTabKeys) and mcode's
# "Other…" (typedOther), in src/renderer/src/lib/paneAnswerKeys.ts.
FREE_TEXT_AGENTS = frozenset({"claude", "antigravity", "kimi", "mcode"})

# Vendors whose one answerable prompt grants for good: Grok Build keeps a
# trusted folder in its trust store, which grok.folder-trust shares with every
# Grok pane. Its "allow" is a permanent allow, only the user's to give (#442's
# rule); Navide's own acceptance of a pane's workspace at launch is separate.
# Keep in sync with PERMANENT_ALLOW_VENDORS in src/renderer/src/lib/paneAnswerKeys.ts.
PERMANENT_ALLOW_AGENTS = frozenset({"grok"})

# Copilot's folder-trust box: its "Yes" trusts the folder, only the user's to
# give, as Grok's. Keep in sync with COPILOT_FOLDER_TRUST in
# src/renderer/src/lib/paneAnswerKeys.ts.
# Read with the box frame and line breaks collapsed to one space: a narrow pane
# wraps the question across the frame, and the title alone says what it is.
_COPILOT_FOLDER_TRUST_RE = re.compile(
    r"do\s+you\s+trust\s+the\s+files\s+in\s+this\s+folder|confirm\s+folder\s+trust", re.IGNORECASE)
_TRUST_RE = re.compile(r"\btrust", re.IGNORECASE)
# Claude Code's folder-trust dialog, by its "Yes" row (CLAUDE_TRUST_YES in
# src/renderer/src/lib/startupPrompts.ts); its rows come in either order.
_CLAUDE_TRUST_RE = re.compile(r"^\s*yes,\s*i\s+trust\b", re.IGNORECASE)
_BOX_RE = re.compile(r"[\u2500-\u257f\u2594]")
_YES_RE = re.compile(r"^\s*yes\b", re.IGNORECASE)

# Keep in sync with PERMANENT_ALLOW in src/renderer/src/lib/paneAnswerKeys.ts.
_PERMANENT_ALLOW_RE = re.compile(
    r"\bdon['’]?t ask (?:me )?again\b|\bdo not ask (?:me )?again\b|\balways\b|\b(?:this|the) session\b"
    r"|\bauto[- ]?accept|\bauto mode\b|\ballow all\b|\bpermanent|\bremember (?:this|the) folder\b"
    r"|不再詢問|不再询问|一律允許|一律允许|自動核准|自动批准|總是允許|总是允许|始終允許|始终允许"
    r"|本次工作階段|此工作階段|本次会话|此会话"
    r"|今後|以降|常に許可|次回から|このセッション",
    re.IGNORECASE,
)


# A checkbox row of a multi-select menu ("[ ] Lint", "[✔] Tests", "☐ Docs"), and a
# row that opens a free-text answer (after its box, in a multi-select menu).
# Keep in sync with CHECKBOX and FREE_TEXT in src/renderer/src/lib/paneAnswerKeys.ts.
_MULTI_SELECT_RE = re.compile(r"^\s*(?:\[[^\]]?\]|[☐☑☒□■◻◼✓✔✗])")
_CHECKED_RE = re.compile(r"^\s*(?:\[[^\s\]]\]|[☑☒■◼✓✔✗])")
_FREE_TEXT_RE = re.compile(
    r"^\s*(?:type something|type here|something else|other\b|write-in\b|自行輸入|自由輸入|其他)", re.IGNORECASE)
# What cli_answer_prompt says of a menu it cannot answer (the chat relay can).
COMPUTER_ONLY = "這題需要在電腦上操作（多選／自由輸入）"

# What a relay prompt and its answers say in the chat, in every Navide UI language.
# "yes" / "no" stay as typed: they are what parse_answer reads.
STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "allow": "允許", "deny": "拒絕", "option": "選項 {n}", "labeled": "{option}「{label}」", "sep": "、",
        "with_free": "（含自由輸入）", "free": "（自由輸入）",
        "invalid_hint": "⚠️ 請回覆有效的選項編號：{hint}", "invalid": "⚠️ 請回覆有效的選項編號",
        "prompt_head": "⏸ 分格需要確認（{kind}）",
        "reply_yes_no": "回覆 yes {id} / no {id}",
        "reply_no_local": "回覆 no {id}（這個聊天只能拒絕）",
        "confirm_in_dm": "到私訊確認",
        "reply_dm_confirm": "回覆 yes {id} / no {id}（yes 會送到你的私訊確認）",
        "reply_no_permanent": "回覆 no {id}（允許會永久放行，這個聊天沒辦法確認是你本人，請改在 Telegram 等私訊確認）",
        "hint_multi": "可複選，回覆 <編號,編號> {id}（例如 {example} {id}）",
        "hint_example": "（例如 {example} {id}）",
        "hint_multi_free": "；自由輸入：回覆 {free} {id} <你的文字>（可與其他編號並列，如 1,{free}）",
        "hint_single": "回覆 <選項編號> {id}",
        "hint_single_free": "；自由輸入：回覆 {free} {id} <你的文字>",
        "hint_no_computer": "回覆 no {id}（這個聊天只能拒絕）",
        "submit": "送出",
        "risk_critical": "‼️ 極高風險：{what}",
        "risk_high": "⚠️ 高風險：{what}",
        "risk_unknown": "⚠️ 無法判斷完整風險",
        "risk_codex_update": "⚠️ 會更新這台電腦上的 Codex",
        "risk_user_deny": "符合你設定的禁止規則",
        "risk_user_deny_blocked": "符合你設定的禁止規則，已擋下",
        "paid_option": "這個選項會另外收費，請到電腦上操作。",
        "paid_screen": "畫面上有會另外收費的選項，請到電腦上操作。",
        "cut": "✂️ 指令太長，開頭看不到，以下是看得到的部分。",
        "held_clipped": "✂️ 指令被截掉了，這裡只顯示開頭，完整內容在上面的確認卡。",
        "tainted": "🌐 這個分格讀過外部內容",
        "scope_once": "只允許這次",
        "scope_session": "這次工作階段不再問",
        "scope_project": "這個專案不再問這類指令",
        "scope_all_edits": "這次工作階段允許所有編輯",
        "scope_auto_mode": "切換成自動模式",
        "scope_trust_folder": "信任這個資料夾（之後不再問）",
        "scope_always": "永遠允許",
        "scope_always_row": "永遠允許：{option}",
        "question_step": "第 {n}／{m} 題",
        "more_options": "更多選項", "back": "‹ 返回",
    },
    "en-US": {
        "allow": "Allow", "deny": "Deny", "option": "Option {n}", "labeled": "{option} \"{label}\"", "sep": ", ",
        "with_free": " (with free text)", "free": " (free text)",
        "invalid_hint": "⚠️ Reply with a valid option number: {hint}", "invalid": "⚠️ Reply with a valid option number",
        "prompt_head": "⏸ The pane needs a confirmation ({kind})",
        "reply_yes_no": "Reply yes {id} / no {id}",
        "reply_no_local": "Reply no {id} (this chat can only deny it)",
        "confirm_in_dm": "Confirm in private chat",
        "reply_dm_confirm": "Reply yes {id} / no {id} (yes sends it to your private chat to confirm)",
        "reply_no_permanent": "Reply no {id} (allowing lasts for good, and this chat can't confirm it's you; confirm it in a private chat such as Telegram)",
        "hint_multi": "Several allowed: reply <number,number> {id} (e.g. {example} {id})",
        "hint_example": " (e.g. {example} {id})",
        "hint_multi_free": "; free text: reply {free} {id} <your text> (can go with other numbers, e.g. 1,{free})",
        "hint_single": "Reply <option number> {id}",
        "hint_single_free": "; free text: reply {free} {id} <your text>",
        "hint_no_computer": "Reply no {id} (this chat can only deny it)",
        "submit": "Submit",
        "risk_critical": "‼️ Critical risk: {what}",
        "risk_high": "⚠️ High risk: {what}",
        "risk_unknown": "⚠️ The full risk cannot be judged",
        "risk_codex_update": "⚠️ Updates Codex on this computer",
        "risk_user_deny": "Matches a block rule you set",
        "risk_user_deny_blocked": "Matches a block rule you set and was blocked",
        "paid_option": "This option costs extra. Please choose it on your computer.",
        "paid_screen": "This screen has an option that costs extra. Please continue on your computer.",
        "cut": "✂️ The start of this command is cut off; this is the part that shows.",
        "held_clipped": "✂️ The command is cut off here; the whole of it is on the card above.",
        "tainted": "🌐 This pane has read outside content",
        "scope_once": "Allow once",
        "scope_session": "Don't ask again this session",
        "scope_project": "Don't ask again for these in this project",
        "scope_all_edits": "Allow all edits this session",
        "scope_auto_mode": "Switch to auto mode",
        "scope_trust_folder": "Trust this folder (won't ask again)",
        "scope_always": "Always allow",
        "scope_always_row": "Always allow: {option}",
        "question_step": "Question {n} of {m}",
        "more_options": "More options", "back": "‹ Back",
    },
    "ja-JP": {
        "allow": "許可", "deny": "拒否", "option": "選択肢 {n}", "labeled": "{option}「{label}」", "sep": "、",
        "with_free": "（自由入力あり）", "free": "（自由入力）",
        "invalid_hint": "⚠️ 有効な選択肢の番号で返信してください：{hint}", "invalid": "⚠️ 有効な選択肢の番号で返信してください",
        "prompt_head": "⏸ pane が確認を求めています（{kind}）",
        "reply_yes_no": "返信 yes {id} / no {id}",
        "reply_no_local": "返信 no {id}（このチャットでは拒否のみできます）",
        "confirm_in_dm": "個別チャットで確認",
        "reply_dm_confirm": "返信 yes {id} / no {id}（yes で個別チャットに確認を送ります）",
        "reply_no_permanent": "返信 no {id}（許可すると永続的に通ります。このチャットでは本人確認ができないため、Telegram などの個別チャットで確認してください）",
        "hint_multi": "複数選択可：返信 <番号,番号> {id}（例：{example} {id}）",
        "hint_example": "（例：{example} {id}）",
        "hint_multi_free": "。自由入力：返信 {free} {id} <テキスト>（ほかの番号と並べられます。例：1,{free}）",
        "hint_single": "返信 <選択肢の番号> {id}",
        "hint_single_free": "。自由入力：返信 {free} {id} <テキスト>",
        "hint_no_computer": "返信 no {id}（このチャットでは拒否のみできます）",
        "submit": "送信",
        "risk_critical": "‼️ 極めて高いリスク：{what}",
        "risk_high": "⚠️ 高リスク：{what}",
        "risk_unknown": "⚠️ リスクを完全には判断できません",
        "risk_codex_update": "⚠️ このコンピューターの Codex を更新します",
        "risk_user_deny": "あなたが設定した禁止ルールに一致",
        "risk_user_deny_blocked": "あなたが設定した禁止ルールに一致したため、ブロックしました",
        "paid_option": "この選択肢は別途料金がかかります。パソコンで操作してください。",
        "paid_screen": "画面に別途料金がかかる選択肢があります。パソコンで操作してください。",
        "cut": "✂️ コマンドが長く、先頭が見えません。以下は見えている部分です。",
        "held_clipped": "✂️ コマンドはここでは途中までです。全文は上の確認カードにあります。",
        "tainted": "🌐 この pane は外部の内容を読み込んでいます",
        "scope_once": "今回だけ許可",
        "scope_session": "このセッション中は確認しない",
        "scope_project": "このプロジェクトでは同種のコマンドを確認しない",
        "scope_all_edits": "このセッション中はすべての編集を許可",
        "scope_auto_mode": "自動モードに切り替え",
        "scope_trust_folder": "このフォルダーを信頼（以後確認しない）",
        "scope_always": "常に許可",
        "scope_always_row": "常に許可：{option}",
        "question_step": "{m} 問中 {n} 問目",
        "more_options": "その他のオプション", "back": "‹ 戻る",
    },
    "zh-CN": {
        "allow": "允许", "deny": "拒绝", "option": "选项 {n}", "labeled": "{option}“{label}”", "sep": "、",
        "with_free": "（含自由输入）", "free": "（自由输入）",
        "invalid_hint": "⚠️ 请回复有效的选项编号：{hint}", "invalid": "⚠️ 请回复有效的选项编号",
        "prompt_head": "⏸ 分格需要确认（{kind}）",
        "reply_yes_no": "回复 yes {id} / no {id}",
        "reply_no_local": "回复 no {id}（这个聊天只能拒绝）",
        "confirm_in_dm": "到私信确认",
        "reply_dm_confirm": "回复 yes {id} / no {id}（yes 会发送到你的私信确认）",
        "reply_no_permanent": "回复 no {id}（允许会永久放行，这个聊天无法确认是你本人，请改在 Telegram 等私信中确认）",
        "hint_multi": "可多选，回复 <编号,编号> {id}（例如 {example} {id}）",
        "hint_example": "（例如 {example} {id}）",
        "hint_multi_free": "；自由输入：回复 {free} {id} <你的文字>（可与其他编号并列，如 1,{free}）",
        "hint_single": "回复 <选项编号> {id}",
        "hint_single_free": "；自由输入：回复 {free} {id} <你的文字>",
        "hint_no_computer": "回复 no {id}（这个聊天只能拒绝）",
        "submit": "发送",
        "risk_critical": "‼️ 极高风险：{what}",
        "risk_high": "⚠️ 高风险：{what}",
        "risk_unknown": "⚠️ 无法判断完整风险",
        "risk_codex_update": "⚠️ 会更新这台电脑上的 Codex",
        "risk_user_deny": "符合你设置的禁止规则",
        "risk_user_deny_blocked": "符合你设置的禁止规则，已拦下",
        "paid_option": "这个选项会另外收费，请到电脑上操作。",
        "paid_screen": "画面上有会另外收费的选项，请到电脑上操作。",
        "cut": "✂️ 命令太长，开头看不到，以下是看得到的部分。",
        "held_clipped": "✂️ 命令在这里被截断，完整内容在上面的确认卡。",
        "tainted": "🌐 这个分格读过外部内容",
        "scope_once": "只允许这次",
        "scope_session": "本次会话不再询问",
        "scope_project": "这个项目不再询问这类命令",
        "scope_all_edits": "本次会话允许所有编辑",
        "scope_auto_mode": "切换为自动模式",
        "scope_trust_folder": "信任这个文件夹（之后不再询问）",
        "scope_always": "始终允许",
        "scope_always_row": "始终允许：{option}",
        "question_step": "第 {n}／{m} 题",
        "more_options": "更多选项", "back": "‹ 返回",
    },
    "ko-KR": {
        "allow": "허용", "deny": "거부", "option": "옵션 {n}", "labeled": "{option} \"{label}\"", "sep": ", ",
        "with_free": " (직접 입력 포함)", "free": " (직접 입력)",
        "invalid_hint": "⚠️ 유효한 옵션 번호로 답해 주세요: {hint}", "invalid": "⚠️ 유효한 옵션 번호로 답해 주세요",
        "prompt_head": "⏸ pane이 확인을 기다려요 ({kind})",
        "reply_yes_no": "답장 yes {id} / no {id}",
        "reply_no_local": "답장 no {id} (이 채팅에서는 거부만 할 수 있어요)",
        "confirm_in_dm": "개인 채팅에서 확인",
        "reply_dm_confirm": "답장 yes {id} / no {id} (yes는 개인 채팅으로 확인 요청을 보내요)",
        "reply_no_permanent": "답장 no {id} (허용하면 영구적으로 통과돼요. 이 채팅에서는 본인 확인이 안 되니 Telegram 같은 개인 채팅에서 확인해 주세요)",
        "hint_multi": "여러 개 선택 가능: 답장 <번호,번호> {id} (예: {example} {id})",
        "hint_example": " (예: {example} {id})",
        "hint_multi_free": "; 직접 입력: 답장 {free} {id} <내용> (다른 번호와 함께 쓸 수 있어요. 예: 1,{free})",
        "hint_single": "답장 <옵션 번호> {id}",
        "hint_single_free": "; 직접 입력: 답장 {free} {id} <내용>",
        "hint_no_computer": "답장 no {id} (이 채팅에서는 거부만 할 수 있어요)",
        "submit": "보내기",
        "risk_critical": "‼️ 매우 높은 위험: {what}",
        "risk_high": "⚠️ 높은 위험: {what}",
        "risk_unknown": "⚠️ 전체 위험을 판단할 수 없어요",
        "risk_codex_update": "⚠️ 이 컴퓨터의 Codex를 업데이트해요",
        "risk_user_deny": "직접 설정한 차단 규칙과 일치",
        "risk_user_deny_blocked": "직접 설정한 차단 규칙과 일치해 차단했습니다",
        "paid_option": "이 옵션은 별도 요금이 발생해요. 컴퓨터에서 진행해 주세요.",
        "paid_screen": "화면에 별도 요금이 발생하는 옵션이 있어요. 컴퓨터에서 진행해 주세요.",
        "cut": "✂️ 명령이 길어 앞부분이 잘렸어요. 아래는 보이는 부분이에요.",
        "held_clipped": "✂️ 명령이 여기서는 잘려 있어요. 전체 내용은 위의 확인 카드에 있어요.",
        "tainted": "🌐 이 패널은 외부 콘텐츠를 읽었어요",
        "scope_once": "이번만 허용",
        "scope_session": "이번 세션에서는 다시 묻지 않기",
        "scope_project": "이 프로젝트에서는 이런 명령을 다시 묻지 않기",
        "scope_all_edits": "이번 세션 동안 모든 편집 허용",
        "scope_auto_mode": "자동 모드로 전환",
        "scope_trust_folder": "이 폴더 신뢰(다시 묻지 않음)",
        "scope_always": "항상 허용",
        "scope_always_row": "항상 허용: {option}",
        "question_step": "{m}문항 중 {n}번째",
        "more_options": "추가 옵션", "back": "‹ 뒤로",
    },
    "es-ES": {
        "allow": "Permitir", "deny": "Rechazar", "option": "Opción {n}", "labeled": "{option} «{label}»", "sep": ", ",
        "with_free": " (con texto libre)", "free": " (texto libre)",
        "invalid_hint": "⚠️ Responde con un número de opción válido: {hint}", "invalid": "⚠️ Responde con un número de opción válido",
        "prompt_head": "⏸ El pane necesita una confirmación ({kind})",
        "reply_yes_no": "Responde yes {id} / no {id}",
        "reply_no_local": "Responde no {id} (en este chat solo se puede rechazar)",
        "confirm_in_dm": "Confirmar en chat privado",
        "reply_dm_confirm": "Responde yes {id} / no {id} (yes lo envía a tu chat privado para confirmarlo)",
        "reply_no_permanent": "Responde no {id} (permitirlo es permanente y este chat no puede confirmar que eres tú; confírmalo en un chat privado como Telegram)",
        "hint_multi": "Puedes marcar varias: responde <número,número> {id} (p. ej., {example} {id})",
        "hint_example": " (p. ej., {example} {id})",
        "hint_multi_free": "; texto libre: responde {free} {id} <tu texto> (puede ir con otros números, p. ej., 1,{free})",
        "hint_single": "Responde <número de opción> {id}",
        "hint_single_free": "; texto libre: responde {free} {id} <tu texto>",
        "hint_no_computer": "Responde no {id} (en este chat solo se puede rechazar)",
        "submit": "Enviar",
        "risk_critical": "‼️ Riesgo crítico: {what}",
        "risk_high": "⚠️ Riesgo alto: {what}",
        "risk_unknown": "⚠️ No se puede juzgar todo el riesgo",
        "risk_codex_update": "⚠️ Actualiza Codex en este equipo",
        "risk_user_deny": "Coincide con una regla de bloqueo que configuraste",
        "risk_user_deny_blocked": "Coincide con una regla de bloqueo que configuraste y se bloqueó",
        "paid_option": "Esta opción tiene un coste adicional. Elígela en tu ordenador.",
        "paid_screen": "En la pantalla hay una opción con coste adicional. Continúa en tu ordenador.",
        "cut": "✂️ El comando es largo y su inicio no se ve; esta es la parte visible.",
        "held_clipped": "✂️ El comando está cortado aquí; completo está en la tarjeta de arriba.",
        "tainted": "🌐 Este panel ha leído contenido externo",
        "scope_once": "Permitir solo esta vez",
        "scope_session": "No volver a preguntar en esta sesión",
        "scope_project": "No volver a preguntar por estos en este proyecto",
        "scope_all_edits": "Permitir todas las ediciones en esta sesión",
        "scope_auto_mode": "Cambiar al modo automático",
        "scope_trust_folder": "Confiar en esta carpeta (no volverá a preguntar)",
        "scope_always": "Permitir siempre",
        "scope_always_row": "Permitir siempre: {option}",
        "question_step": "Pregunta {n} de {m}",
        "more_options": "Más opciones", "back": "‹ Volver",
    },
    "fr-FR": {
        "allow": "Autoriser", "deny": "Refuser", "option": "Option {n}", "labeled": "{option} « {label} »", "sep": ", ",
        "with_free": " (avec texte libre)", "free": " (texte libre)",
        "invalid_hint": "⚠️ Répondez avec un numéro d’option valide\u00a0: {hint}", "invalid": "⚠️ Répondez avec un numéro d’option valide",
        "prompt_head": "⏸ Le pane demande une confirmation ({kind})",
        "reply_yes_no": "Répondez yes {id} / no {id}",
        "reply_no_local": "Répondez no {id} (ce chat ne peut que refuser)",
        "confirm_in_dm": "Confirmer en privé",
        "reply_dm_confirm": "Répondez yes {id} / no {id} (yes l’envoie dans votre chat privé pour confirmation)",
        "reply_no_permanent": "Répondez no {id} (l’autoriser est permanent et ce chat ne peut pas confirmer que c’est vous ; confirmez dans un chat privé comme Telegram)",
        "hint_multi": "Plusieurs choix possibles\u00a0: répondez <numéro,numéro> {id} (par ex. {example} {id})",
        "hint_example": " (par ex. {example} {id})",
        "hint_multi_free": "\u00a0; texte libre\u00a0: répondez {free} {id} <votre texte> (combinable avec d’autres numéros, par ex. 1,{free})",
        "hint_single": "Répondez <numéro d’option> {id}",
        "hint_single_free": "\u00a0; texte libre\u00a0: répondez {free} {id} <votre texte>",
        "hint_no_computer": "Répondez no {id} (ce chat ne peut que refuser)",
        "submit": "Envoyer",
        "risk_critical": "‼️ Risque critique\xa0: {what}",
        "risk_high": "⚠️ Risque élevé\xa0: {what}",
        "risk_unknown": "⚠️ Le risque complet ne peut pas être évalué",
        "risk_codex_update": "⚠️ Met à jour Codex sur cet ordinateur",
        "risk_user_deny": "Correspond à une règle de blocage que vous avez définie",
        "risk_user_deny_blocked": "Correspond à une règle de blocage que vous avez définie ; bloqué",
        "paid_option": "Cette option entraîne des frais supplémentaires. Choisissez-la sur votre ordinateur.",
        "paid_screen": "L’écran contient une option entraînant des frais supplémentaires. Continuez sur votre ordinateur.",
        "cut": "✂️ Le début de cette commande est coupé\xa0; voici la partie visible.",
        "held_clipped": "✂️ La commande est coupée ici ; elle est complète sur la carte ci-dessus.",
        "tainted": "🌐 Ce volet a lu du contenu externe",
        "scope_once": "Autoriser cette fois",
        "scope_session": "Ne plus demander pendant cette session",
        "scope_project": "Ne plus demander pour ces commandes dans ce projet",
        "scope_all_edits": "Autoriser toutes les modifications pendant cette session",
        "scope_auto_mode": "Passer en mode automatique",
        "scope_trust_folder": "Faire confiance à ce dossier (sans redemander)",
        "scope_always": "Toujours autoriser",
        "scope_always_row": "Toujours autoriser : {option}",
        "question_step": "Question {n} sur {m}",
        "more_options": "Plus d’options", "back": "‹ Retour",
    },
    "de-DE": {
        "allow": "Erlauben", "deny": "Ablehnen", "option": "Option {n}", "labeled": "{option} „{label}“", "sep": ", ",
        "with_free": " (mit Freitext)", "free": " (Freitext)",
        "invalid_hint": "⚠️ Antworte mit einer gültigen Optionsnummer: {hint}", "invalid": "⚠️ Antworte mit einer gültigen Optionsnummer",
        "prompt_head": "⏸ Das pane braucht eine Bestätigung ({kind})",
        "reply_yes_no": "Antworte yes {id} / no {id}",
        "reply_no_local": "Antworte no {id} (in diesem Chat kann nur abgelehnt werden)",
        "confirm_in_dm": "Im Privatchat bestätigen",
        "reply_dm_confirm": "Antworte yes {id} / no {id} (yes schickt es zur Bestätigung an deinen Privatchat)",
        "reply_no_permanent": "Antworte no {id} (Erlauben gilt dauerhaft, und dieser Chat kann nicht bestätigen, dass du es bist; bestätige es in einem Privatchat wie Telegram)",
        "hint_multi": "Mehrfachauswahl: antworte <Nummer,Nummer> {id} (z. B. {example} {id})",
        "hint_example": " (z. B. {example} {id})",
        "hint_multi_free": "; Freitext: antworte {free} {id} <dein Text> (auch zusammen mit anderen Nummern, z. B. 1,{free})",
        "hint_single": "Antworte <Optionsnummer> {id}",
        "hint_single_free": "; Freitext: antworte {free} {id} <dein Text>",
        "hint_no_computer": "Antworte no {id} (in diesem Chat kann nur abgelehnt werden)",
        "submit": "Senden",
        "risk_critical": "‼️ Kritisches Risiko: {what}",
        "risk_high": "⚠️ Hohes Risiko: {what}",
        "risk_unknown": "⚠️ Das volle Risiko lässt sich nicht beurteilen",
        "risk_codex_update": "⚠️ Aktualisiert Codex auf diesem Computer",
        "risk_user_deny": "Entspricht einer von dir festgelegten Sperrregel",
        "risk_user_deny_blocked": "Entspricht einer von dir festgelegten Sperrregel und wurde blockiert",
        "paid_option": "Diese Option kostet extra. Bitte wähle sie an deinem Computer.",
        "paid_screen": "Auf dem Bildschirm steht eine Option, die extra kostet. Bitte mach an deinem Computer weiter.",
        "cut": "✂️ Der Anfang dieses Befehls ist abgeschnitten; das ist der sichtbare Teil.",
        "held_clipped": "✂️ Der Befehl ist hier abgeschnitten; vollständig steht er auf der Karte oben.",
        "tainted": "🌐 Dieser Bereich hat externe Inhalte gelesen",
        "scope_once": "Nur dieses Mal erlauben",
        "scope_session": "In dieser Sitzung nicht mehr fragen",
        "scope_project": "In diesem Projekt bei solchen Befehlen nicht mehr fragen",
        "scope_all_edits": "Alle Änderungen in dieser Sitzung erlauben",
        "scope_auto_mode": "In den automatischen Modus wechseln",
        "scope_trust_folder": "Diesem Ordner vertrauen (nicht mehr fragen)",
        "scope_always": "Immer erlauben",
        "scope_always_row": "Immer erlauben: {option}",
        "question_step": "Frage {n} von {m}",
        "more_options": "Weitere Optionen", "back": "‹ Zurück",
    },
    "pt-BR": {
        "allow": "Permitir", "deny": "Recusar", "option": "Opção {n}", "labeled": "{option} \"{label}\"", "sep": ", ",
        "with_free": " (com texto livre)", "free": " (texto livre)",
        "invalid_hint": "⚠️ Responda com um número de opção válido: {hint}", "invalid": "⚠️ Responda com um número de opção válido",
        "prompt_head": "⏸ O pane precisa de uma confirmação ({kind})",
        "reply_yes_no": "Responda yes {id} / no {id}",
        "reply_no_local": "Responda no {id} (neste chat só é possível recusar)",
        "confirm_in_dm": "Confirmar no chat privado",
        "reply_dm_confirm": "Responda yes {id} / no {id} (yes envia para o seu chat privado para confirmar)",
        "reply_no_permanent": "Responda no {id} (permitir é permanente e este chat não consegue confirmar que é você; confirme em um chat privado como o Telegram)",
        "hint_multi": "Pode marcar várias: responda <número,número> {id} (ex.: {example} {id})",
        "hint_example": " (ex.: {example} {id})",
        "hint_multi_free": "; texto livre: responda {free} {id} <seu texto> (pode ir com outros números, ex.: 1,{free})",
        "hint_single": "Responda <número da opção> {id}",
        "hint_single_free": "; texto livre: responda {free} {id} <seu texto>",
        "hint_no_computer": "Responda no {id} (neste chat só é possível recusar)",
        "submit": "Enviar",
        "risk_critical": "‼️ Risco crítico: {what}",
        "risk_high": "⚠️ Risco alto: {what}",
        "risk_unknown": "⚠️ Não é possível avaliar todo o risco",
        "risk_codex_update": "⚠️ Atualiza o Codex neste computador",
        "risk_user_deny": "Corresponde a uma regra de bloqueio que você definiu",
        "risk_user_deny_blocked": "Corresponde a uma regra de bloqueio que você definiu e foi bloqueado",
        "paid_option": "Esta opção tem custo adicional. Escolha-a no seu computador.",
        "paid_screen": "Há na tela uma opção com custo adicional. Continue no seu computador.",
        "cut": "✂️ O início deste comando foi cortado; esta é a parte visível.",
        "held_clipped": "✂️ O comando está cortado aqui; completo está no cartão acima.",
        "tainted": "🌐 Este painel leu conteúdo externo",
        "scope_once": "Permitir só desta vez",
        "scope_session": "Não perguntar de novo nesta sessão",
        "scope_project": "Não perguntar de novo sobre estes neste projeto",
        "scope_all_edits": "Permitir todas as edições nesta sessão",
        "scope_auto_mode": "Mudar para o modo automático",
        "scope_trust_folder": "Confiar nesta pasta (não pergunta de novo)",
        "scope_always": "Sempre permitir",
        "scope_always_row": "Sempre permitir: {option}",
        "question_step": "Pergunta {n} de {m}",
        "more_options": "Mais opções", "back": "‹ Voltar",
    },
    "ru-RU": {
        "allow": "Разрешить", "deny": "Отклонить", "option": "Вариант {n}", "labeled": "{option} «{label}»", "sep": ", ",
        "with_free": " (со свободным вводом)", "free": " (свободный ввод)",
        "invalid_hint": "⚠️ Ответьте допустимым номером варианта: {hint}", "invalid": "⚠️ Ответьте допустимым номером варианта",
        "prompt_head": "⏸ Pane ждёт подтверждения ({kind})",
        "reply_yes_no": "Ответьте yes {id} / no {id}",
        "reply_no_local": "Ответьте no {id} (в этом чате можно только отклонить)",
        "confirm_in_dm": "Подтвердить в личном чате",
        "reply_dm_confirm": "Ответьте yes {id} / no {id} (yes отправит запрос в ваш личный чат для подтверждения)",
        "reply_no_permanent": "Ответьте no {id} (разрешение действует навсегда, а этот чат не может подтвердить, что это вы; подтвердите в личном чате, например в Telegram)",
        "hint_multi": "Можно выбрать несколько: ответьте <номер,номер> {id} (например, {example} {id})",
        "hint_example": " (например, {example} {id})",
        "hint_multi_free": "; свободный ввод: ответьте {free} {id} <ваш текст> (можно вместе с другими номерами, например 1,{free})",
        "hint_single": "Ответьте <номер варианта> {id}",
        "hint_single_free": "; свободный ввод: ответьте {free} {id} <ваш текст>",
        "hint_no_computer": "Ответьте no {id} (в этом чате можно только отклонить)",
        "submit": "Отправить",
        "risk_critical": "‼️ Критический риск: {what}",
        "risk_high": "⚠️ Высокий риск: {what}",
        "risk_unknown": "⚠️ Полностью оценить риск нельзя",
        "risk_codex_update": "⚠️ Обновит Codex на этом компьютере",
        "risk_user_deny": "Совпадает с заданным вами правилом запрета",
        "risk_user_deny_blocked": "Совпадает с заданным вами правилом запрета, заблокировано",
        "paid_option": "За этот вариант взимается дополнительная плата. Выберите его на компьютере.",
        "paid_screen": "На экране есть вариант с дополнительной платой. Продолжите на компьютере.",
        "cut": "✂️ Начало команды обрезано; ниже видимая часть.",
        "held_clipped": "✂️ Здесь команда обрезана; целиком она в карточке выше.",
        "tainted": "🌐 Эта панель читала внешнее содержимое",
        "scope_once": "Разрешить один раз",
        "scope_session": "Не спрашивать до конца сеанса",
        "scope_project": "Не спрашивать о таких командах в этом проекте",
        "scope_all_edits": "Разрешить все правки до конца сеанса",
        "scope_auto_mode": "Перейти в автоматический режим",
        "scope_trust_folder": "Доверять этой папке (больше не спрашивать)",
        "scope_always": "Всегда разрешать",
        "scope_always_row": "Всегда разрешать: {option}",
        "question_step": "Вопрос {n} из {m}",
        "more_options": "Другие варианты", "back": "‹ Назад",
    },
    "vi-VN": {
        "allow": "Cho phép", "deny": "Từ chối", "option": "Lựa chọn {n}", "labeled": "{option} \"{label}\"", "sep": ", ",
        "with_free": " (kèm nhập tự do)", "free": " (nhập tự do)",
        "invalid_hint": "⚠️ Hãy trả lời bằng số lựa chọn hợp lệ: {hint}", "invalid": "⚠️ Hãy trả lời bằng số lựa chọn hợp lệ",
        "prompt_head": "⏸ Pane cần xác nhận ({kind})",
        "reply_yes_no": "Trả lời yes {id} / no {id}",
        "reply_no_local": "Trả lời no {id} (cuộc trò chuyện này chỉ có thể từ chối)",
        "confirm_in_dm": "Xác nhận trong tin nhắn riêng",
        "reply_dm_confirm": "Trả lời yes {id} / no {id} (yes sẽ gửi vào tin nhắn riêng của bạn để xác nhận)",
        "reply_no_permanent": "Trả lời no {id} (cho phép là vĩnh viễn và cuộc trò chuyện này không xác nhận được là bạn; hãy xác nhận trong tin nhắn riêng như Telegram)",
        "hint_multi": "Có thể chọn nhiều: trả lời <số,số> {id} (ví dụ {example} {id})",
        "hint_example": " (ví dụ {example} {id})",
        "hint_multi_free": "; nhập tự do: trả lời {free} {id} <nội dung> (có thể kèm số khác, như 1,{free})",
        "hint_single": "Trả lời <số lựa chọn> {id}",
        "hint_single_free": "; nhập tự do: trả lời {free} {id} <nội dung>",
        "hint_no_computer": "Trả lời no {id} (cuộc trò chuyện này chỉ có thể từ chối)",
        "submit": "Gửi",
        "risk_critical": "‼️ Rủi ro cực cao: {what}",
        "risk_high": "⚠️ Rủi ro cao: {what}",
        "risk_unknown": "⚠️ Không thể đánh giá đầy đủ rủi ro",
        "risk_codex_update": "⚠️ Sẽ cập nhật Codex trên máy tính này",
        "risk_user_deny": "Khớp với quy tắc chặn bạn đã đặt",
        "risk_user_deny_blocked": "Khớp với quy tắc chặn bạn đã đặt nên đã bị chặn",
        "paid_option": "Lựa chọn này sẽ tính thêm phí. Vui lòng thao tác trên máy tính.",
        "paid_screen": "Trên màn hình có lựa chọn tính thêm phí. Vui lòng thao tác trên máy tính.",
        "cut": "✂️ Lệnh quá dài, không thấy phần đầu; dưới đây là phần nhìn thấy được.",
        "held_clipped": "✂️ Lệnh bị cắt ở đây; nội dung đầy đủ nằm ở thẻ xác nhận bên trên.",
        "tainted": "🌐 Ô này đã đọc nội dung bên ngoài",
        "scope_once": "Chỉ cho phép lần này",
        "scope_session": "Không hỏi lại trong phiên này",
        "scope_project": "Không hỏi lại các lệnh này trong dự án này",
        "scope_all_edits": "Cho phép mọi chỉnh sửa trong phiên này",
        "scope_auto_mode": "Chuyển sang chế độ tự động",
        "scope_trust_folder": "Tin cậy thư mục này (không hỏi lại)",
        "scope_always": "Luôn cho phép",
        "scope_always_row": "Luôn cho phép: {option}",
        "question_step": "Câu {n}/{m}",
        "more_options": "Thêm tùy chọn", "back": "‹ Quay lại",
    },
}
DEFAULT_LANGUAGE = "zh-TW"


def text(lang: str, key: str, **kw: Any) -> str:
    return STRINGS.get(lang, STRINGS[DEFAULT_LANGUAGE])[key].format(**kw)


def new_request_id() -> str:
    return "".join(secrets.choice(ID_ALPHABET) for _ in range(ID_LENGTH))


@dataclass
class RelayRequest:
    id: str
    pane_id: str
    kind: str  # "permission" | "question"
    options: list[str]
    loc: Location
    created: float = field(default_factory=time.monotonic)
    # The prompt text the request was made for; an answer applies only to it.
    prompt: str = ""
    # The CLI process that asked, as the window names it ("" = not told): a restarted
    # one may ask the same words again, which this request's answer is not for.
    run: str = field(default="", kw_only=True)
    # The chat message carrying the request (its last chunk, where the buttons
    # are) and that message's text, so a request that lapses can settle it.
    message_id: str = ""
    message_text: str = ""
    # The 「正在等確認」 warnings that carried this request's buttons too: (message id, text).
    held: list[tuple[str, str]] = field(default_factory=list)
    # The pane's CLI, where the window reported it.
    agent_key: str = ""
    # A multi-select menu: several boxes are picked in one answer.
    multi: bool = False
    # The boxes ticked with the buttons so far (multi-select); starts as the screen shows them.
    ticked: set[int] = field(default_factory=set)
    # Navide Guard would refuse a chat approval of this prompt: only deny is offered.
    local_only: bool = False
    # Refused in a group chat only: whoever presses confirms it in their private chat.
    confirm_in_dm: bool = False
    # The whole permission box as the card shows it and Guard screens it ("" = the
    # prompt), and whether its start was cut off the screen.
    command: str = ""
    cut: bool = False
    # Sent to a private chat: an allowlisted sender there may allow it at any level.
    direct: bool = False
    # What Guard read in it, for the card's first lines: level ("unknown" when it
    # could not see all of it), the rule the level comes from, outside content.
    level: str = "normal"
    top_rule: str = ""
    tainted: bool = False
    # How long each option lasts, row for row, where the CLI's own spec says
    # ("permanent" | "once" | None; empty: it says nothing). See option_scopes().
    scopes: list[str | None] = field(default_factory=list)
    # What the card says it asks for, in the chat's words (prompt_action.describe);
    # empty: the card words it as before.
    card: dict[str, Any] = field(default_factory=dict)
    # Does not follow a card the chat answered (that one ran out, the prompt changed, there was
    # none, ...): a bare "1" / "yes" may be meant for something older, so one counts only when
    # written after this card (ChannelManager._written_after). ``sent_at``: when it had reached
    # the chat, on the clock of InboundMessage.received_at; 0.0 until then.
    reissued: bool = False
    sent_at: float = 0.0
    # Not known to ask what the card before it asked, and here only because a card that ran out
    # was sent again: a bare answer may still be meant for an older one however late it comes, so
    # only a button or an answer with this card's id counts (ChannelManager._relay_awaiting).
    needs_id: bool = False
    # Sent the moment an answer found that the screen asks something else by now: the next
    # "yes" may still be meant for the question before it, so this card always needs its id.
    replaced: bool = False
    # Quoted once already after messages kept behind it ran out.
    offered: bool = False


@dataclass(frozen=True)
class RelayAnswer:
    request_id: str
    choice: str  # "y" | "n" | "1".."9" | "1,3" (multi-select)
    text: str = ""  # for a free-text row


def parse_answer(text: str, callback_data: str) -> RelayAnswer | None:
    """A relay answer in a chat message or button press, or None for ordinary text."""
    if callback_data:
        m = _CALLBACK_RE.match(callback_data)
        return RelayAnswer(m.group(1), m.group(2)) if m else None
    m = _TEXT_ANSWER_RE.match(text or "")
    choice = _choice(m, 3)
    if not choice:
        return None
    return RelayAnswer(m.group(2).lower(), choice, answer_text(m.group(3) or ""))


def parse_bare(text: str) -> tuple[str, str]:
    """The choice and free text in a bare ``yes`` / ``n`` / ``2`` / ``1,3`` / ``3 <text>``
    with no request id, else ("", "")."""
    m = _BARE_ANSWER_RE.match(text or "")
    choice = _choice(m, 2)
    return (choice, answer_text(m.group(2) or "")) if choice else ("", "")


def only_bare_answers(text: str) -> bool:
    """Whether every line is a bare answer with no text of its own: ``1``, or the two of
    them a quick double send is joined into."""
    lines = [line for line in (text or "").splitlines() if line.strip()]
    return bool(lines) and all(choice and not rest for choice, rest in map(parse_bare, lines))


def _choice(m: re.Match[str] | None, text_group: int) -> str:
    """The normalized choice; "" when there is none, or when text follows yes / no."""
    if not m:
        return ""
    word = m.group(1).lower()
    if word in ("yes", "y", "no", "n"):
        return "" if m.group(text_group) else word[0]
    return ",".join(re.split(r"\s*[,，、]\s*", word))


# Bidi controls and zero-width characters: invisible in the chat, they could make
# the typed text read differently from what lands in the pane.
# Keep in sync with INVISIBLE in src/renderer/src/lib/paneAnswerKeys.ts.
_INVISIBLE_RE = re.compile("[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


def answer_text(text: str) -> str:
    """Free text as it may be typed into a pane: one line (U+2028 / U+2029 too), no
    control or invisible characters. Never shortened: the pane gets all of it."""
    visible = _INVISIBLE_RE.sub("", text)
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", " ", visible).split())


def choice_numbers(choice: str) -> list[int]:
    """The option numbers in ``choice`` (ascending, once each), or [] for yes / no."""
    if not choice or not all(part.isdigit() for part in choice.split(",")):
        return []
    return sorted({int(part) for part in choice.split(",")})


# Vendors whose tool approval opens on an "Allow" row rather than "Yes" (goose's select).
_ALLOW_FIRST_AGENTS = frozenset({"goose"})


def prompt_kind(agent_key: str, options: list[str]) -> str:
    """"permission" for a tool approval menu, else "question", read from its rows:
    a first row "Yes", or "Allow" for a vendor whose approval opens on it."""
    first = options[0].strip().lower() if options else ""
    if first.startswith("yes") or (agent_key in _ALLOW_FIRST_AGENTS and re.match(r"allow\b", first)):
        return "permission"
    return "question"


def is_permanent_allow(option: str) -> bool:
    """True for an option that allows more than this one prompt."""
    return bool(_PERMANENT_ALLOW_RE.search(option or ""))


def is_multi_select(option: str) -> bool:
    return bool(_MULTI_SELECT_RE.match(option or ""))


def is_free_text(option: str) -> bool:
    return bool(_FREE_TEXT_RE.match(_MULTI_SELECT_RE.sub("", option or "", count=1)))


def option_scopes(raw: Any, options: list[str]) -> list[str | None]:
    """The window's ``awaitingOptionScopes`` for ``options``: "permanent" (the row
    lets later prompts through too), "once" (it does not) or None (not known: the
    wording decides) per row. Anything that does not line up with the options
    counts as said for none of them."""
    if not isinstance(raw, list) or len(raw) != len(options):
        return []
    return [s if s in ("permanent", "once") else None for s in raw]


def permanent_row(request: RelayRequest, n: int) -> bool:
    """Option ``n`` (1-based) allows more than this one prompt: when the CLI's own
    scope for it or its wording says so (either is enough)."""
    scope = request.scopes[n - 1] if 0 < n <= len(request.scopes) else None
    return scope == "permanent" or is_permanent_allow(request.options[n - 1])


def refuses_permanent(request: RelayRequest, choice: str, *, permanent_ok: bool = False) -> bool:
    """``choice`` would press a permanent-allow option (``yes`` presses option 1),
    and ``permanent_ok`` (the user's own answer in a private chat) is not set."""
    return not permanent_ok and presses_permanent(request, choice)


def paid_rows(request: RelayRequest) -> list[int]:
    """The rows that spend the user's money: pressed at the computer only."""
    lines = (request.command or request.prompt).split("\n")
    below = {o: next((b for a, b in zip(reversed(lines[:-1]), reversed(lines)) if o in a), "") for o in request.options}
    rows = [(o, "" if re.match(r"\W*\d\.\s", below[o]) else below[o].strip(" │")) for o in request.options]
    return paid_menu_rows(_menu_question(request), rows)


def _menu_question(request: RelayRequest) -> str:
    """The three lines above the menu's first row, in the box and in the prompt (one
    can come without the other's words); all of both when the row is in neither."""
    def label(line: str) -> str:
        return re.sub(r"^[\W_]*(?:1[.)\]]?\s+[\W_]*)?", "", line)

    first = label(request.options[0]) if request.options else ""
    above, found = [], False
    for shown in dict.fromkeys((request.command, request.prompt)):
        lines = [line.strip(" │") for line in shown.split("\n") if line.strip(" │")]
        at = next((i for i in range(len(lines) - 1, -1, -1)
                   if re.match(r"[\W_]*1[.)\]]\s", lines[i]) or label(lines[i]) == first), None)
        found = found or at is not None
        above.append(lines[:at])
    return "\n".join(line for lines in above for line in (lines[-3:] if found else lines))


def presses_paid(request: RelayRequest, choice: str) -> bool:
    """``choice`` presses a paid row. ``yes`` presses option 1 or, on some CLIs'
    menus, the first row that allows."""
    allows = {1, next((n for n, o in enumerate(request.options, 1) if re.match(r"(?i)\s*(?:yes|allow|run)\b", o)), 1)}
    return not (allows if choice == "y" else set(choice_numbers(choice))).isdisjoint(paid_rows(request))


def paid_lines(request: RelayRequest, lang: str = DEFAULT_LANGUAGE, note: str = "paid_option") -> list[str]:
    """The paid rows as the menu words them, then where to pick them (``note``); [] for none."""
    rows = [f"{n}. {option_text(request.options[n - 1])}" for n in paid_rows(request)]
    return [*rows, text(lang, note)] if rows else []


def _claude_trust(request: RelayRequest) -> bool:
    return request.agent_key == "claude" and any(_CLAUDE_TRUST_RE.match(opt) for opt in request.options)


def trusts_folder(request: RelayRequest) -> bool:
    """Its "yes" trusts a folder: Grok's one prompt, Claude's and Copilot's folder-trust box."""
    return request.agent_key in PERMANENT_ALLOW_AGENTS or _claude_trust(request) or (
        request.agent_key == "copilot"
        and bool(_COPILOT_FOLDER_TRUST_RE.search(_BOX_RE.sub(" ", f"{request.prompt}\n{request.command}"))))


def about_trust(request: RelayRequest) -> bool:
    """A box that asks whether to trust something, in any CLI: said by its
    question or a row. Wider than :func:`trusts_folder`, which says what a bare
    "yes" does; this one only keeps a lasting answer the user's."""
    return trusts_folder(request) or any(_TRUST_RE.search(text) for text in (request.prompt, request.command, *request.options))


def picks_trust(request: RelayRequest, choice: str) -> bool:
    """The row ``choice`` presses speaks of trust itself (``yes`` presses option 1)."""
    return any(_TRUST_RE.search(request.options[n - 1]) for n in choice_numbers(choice) or [1] if n <= len(request.options))


def presses_permanent(request: RelayRequest, choice: str) -> bool:
    """``choice`` presses a permanent-allow option (``yes`` presses option 1), or
    a "yes" that trusts a folder."""
    if request.kind == "permission" and choice in ("y", "n"):
        return choice == "y" and (
            trusts_folder(request)
            or (bool(request.options) and permanent_row(request, 1))
        )
    return any(permanent_row(request, n) or (trusts_folder(request) and bool(_YES_RE.match(request.options[n - 1])))
               for n in choice_numbers(choice) if 1 <= n <= len(request.options))


_DENY_OPTION_RE = re.compile(r"^\s*(no|deny|reject|decline|cancel|abort|拒絕|取消|否)\b", re.IGNORECASE)


def is_deny(request: RelayRequest, answer: dict[str, Any]) -> bool:
    """The answer refuses: ``no``, or a question option that reads as a refusal."""
    if answer.get("kind") == "permission":
        return answer.get("choice") == "deny"
    n = int(answer.get("option") or 0)
    return 1 <= n <= len(request.options) and bool(_DENY_OPTION_RE.match(request.options[n - 1]))


def screen_approval(pane_id: str, prompt: str, workspace: str, *, record: bool = True,
                    source: str = "relay") -> Any:
    """Navide Guard on an approval made away from the computer: the guard
    Decision, whose action is "allow" only when the prompt may be approved from
    there. ``source`` is "relay_dm" (a private chat: any level, the card warns),
    "relay" (a group chat) or "mcp_answer" (an agent through MCP), where
    high/critical, unscreenable or empty prompts need someone at the computer.
    Deterministic, never an LLM. ``record=False`` previews it (which buttons to
    offer) without auditing it."""
    from .. import guard

    if not prompt.strip():
        # Nothing to screen: a group or agent approval fails closed; a private chat's card says so.
        action = "allow" if source == "relay_dm" else "deny"
        return guard.Decision(action, "normal", (), "no prompt on screen to screen", False)
    return guard.evaluate(
        pane_id=pane_id, vendor="", tool="prompt", tool_input={"text": prompt},
        cwd=workspace, workspace=workspace, source=source, record=record,
    )


def screen_request(request: RelayRequest, workspace: str, *, record: bool = True, direct: bool = False,
                   typed: str = "") -> Any:
    """``screen_approval`` on ``request`` as the chat relay screens an answer to it:
    the box plus ``typed``, as "relay_dm" for the user's own private chat
    (``direct``), else "relay"."""
    return screen_approval(request.pane_id, screened_text(request, typed), workspace,
                           record=record, source="relay_dm" if direct else "relay")


def decide_answer(request: RelayRequest, choice: str, typed: str, *, direct: bool,
                  plugin_blocked: bool, vetoes: Callable[[str], bool]) -> tuple[dict[str, Any] | None, str]:
    """The chat relay's verdict on one answer: (the ``ui.pane.sendKeys`` payload, "")
    when it may be pressed, else (None, why): "paid" (a row that spends the user's
    money, pressed at the computer only), "permanent" (a "don't ask again" row,
    which only the user's own private-chat answer, ``direct``, may press),
    "invalid" (it does not fit the request), "plugin" (a plugin chat never
    approves) or "guard" (``vetoes(typed)``: Navide Guard refuses the approval)."""
    if presses_paid(request, choice):
        return None, "paid"
    if refuses_permanent(request, choice, permanent_ok=direct):
        return None, "permanent"
    payload = answer_payload(request, choice, typed)
    if payload is not None and presses_permanent(request, choice):
        payload = {**payload, "permanent": True}
    if payload is None:
        return None, "invalid"
    if not is_deny(request, payload) and plugin_blocked:
        return None, "plugin"
    # The text typed into a free-text row goes into the pane too: Guard screens it with the box.
    if not is_deny(request, payload) and vetoes(str(payload.get("text") or "")):
        return None, "guard"
    return payload, ""


def screened_text(request: RelayRequest, typed: str = "") -> str:
    """What Guard screens: the whole box, plus the prompt's lines if the box
    somehow lacks them, so the check never sees less than before, plus
    ``typed``, the text an answer types into a free-text row, on its own line."""
    if not request.command:
        box = request.prompt
    elif " ".join(request.prompt.split()) in " ".join(request.command.split()):
        box = request.command
    else:
        box = f"{request.command}\n{request.prompt}"
    return f"{box}\n{typed}" if typed else box


def expected_screen(request: RelayRequest) -> dict[str, Any]:
    """What the window must still show before it presses the keys: the prompt
    and menu, and the whole box Guard screened when it was read from its start."""
    expected: dict[str, Any] = {"prompt": request.prompt, "options": list(request.options)}
    if request.command:
        expected.update(command=request.command, commandCut=request.cut)
    if request.run:
        expected["run"] = request.run
    return expected


def codex_update(request: RelayRequest) -> bool:
    """Codex's startup update menu: its "Update now" row installs a new Codex
    on this computer (npm install -g), so the card says so first."""
    return request.agent_key == "codex" and any(o.lower().startswith("update now") for o in request.options)


def risk_lines(request: RelayRequest, lang: str = DEFAULT_LANGUAGE) -> list[str]:
    """The card's first lines: how risky Guard found it, whether the start of the
    command was cut off, whether the pane took in outside content. Only warnings:
    none of them decides whether the chat may answer."""
    lines: list[str] = []
    if codex_update(request):
        lines.append(text(lang, "risk_codex_update"))
    if request.level in ("critical", "high"):
        what = rule_text(request.top_rule, lang)
        if request.top_rule.startswith("user-deny:") and request.local_only:
            what = text(lang, "risk_user_deny_blocked")
        line = text(lang, f"risk_{request.level}", what=what)
        lines.append(line.rstrip("：: \u00a0") if not request.top_rule else line)
    elif request.level == "unknown":
        lines.append(text(lang, "risk_unknown"))
    if request.cut:
        lines.append(text(lang, "cut"))
    if request.tainted:
        lines.append(text(lang, "tainted"))
    return lines


def rule_text(rule_id: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """What a Guard rule catches, in plain words; "" for no rule."""
    if not rule_id:
        return ""
    if rule_id.startswith("user-deny:"):
        return text(lang, "risk_user_deny")
    from ..guard.builtin_rules import RULES_BY_ID
    from .guard_rule_text import RULE_TEXT

    words = RULE_TEXT.get(rule_id, {})
    rule = RULES_BY_ID.get(rule_id)
    return words.get(lang) or words.get("en-US") or (rule.description if rule else "")


def same_prompt(a: str, b: str) -> bool:
    """Equal up to whitespace (the probe re-renders the same screen)."""
    return " ".join((a or "").split()) == " ".join((b or "").split())


def same_run(request: RelayRequest, info: dict[str, Any]) -> bool:
    """The process that asked is still the one ``info`` was read from."""
    return not request.run or str(info.get("run") or "") == request.run


def same_options(a: list[str], b: list[str]) -> bool:
    """The same menu, row for row, up to whitespace (as the window's expected check)."""
    return len(a) == len(b) and all(same_prompt(x, y) for x, y in zip(a, b))


def same_question(info: dict[str, Any], request: RelayRequest) -> bool:
    """The screen as read now (awaiting_info) asks what ``request``'s card asked: prompt, whole
    box and menu. The prompt is only the last lines, so the command above them may differ."""
    return (same_prompt(str(info.get("prompt") or ""), request.prompt)
            and same_prompt(str(info.get("command") or ""), request.command)
            and same_options([str(o) for o in info.get("options") or []], request.options))


def _offered(request: RelayRequest) -> list[tuple[int, str]]:
    return [(i, opt) for i, opt in enumerate(request.options[:MAX_BUTTON_OPTIONS], 1)
            if (request.direct or not permanent_row(request, i)) and (not request.multi or is_multi_select(opt))]


def permanent_rows(request: RelayRequest) -> list[tuple[int, str]]:
    """A permission menu's permanent-allow rows below its first, as offered in a
    private chat (none anywhere else)."""
    if not request.direct or request.kind != "permission":
        return []
    return [(i, opt) for i, opt in enumerate(request.options[:MAX_BUTTON_OPTIONS], 1)
            if i > 1 and permanent_row(request, i)]


# What a permanent-allow row lets through, read only from the CLI's own fixed wording
# around it, anchored at both ends: a command or path the row quotes cannot make it read
# narrower. A row no template fits is labelled "always", the widest.
_SCOPES = (
    (re.compile(r"^yes, (?:and )?(?:switch to|enable|turn on) auto mode$", re.IGNORECASE), "scope_auto_mode"),
    (re.compile(r"^yes, allow all edits during this session(?: \([^()]*\))?$", re.IGNORECASE), "scope_all_edits"),
    (re.compile(r"^yes, and don['’]t ask again (?:this session|for this command in this session)$", re.IGNORECASE),
     "scope_session"),
    (re.compile(r"^yes, and don['’]t ask again for .+ in this project$", re.IGNORECASE), "scope_project"),
)


def scope_label(option: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """A permanent-allow row's button: what it lets through, in the chat's language.
    A row no template fits says "always" and then the row itself, so two such rows
    (pi's "Trust" and "Trust parent folder (…)") stay told apart."""
    from ..change_gate_text import clean

    row = " ".join((option or "").split())
    key = next((k for pattern, k in _SCOPES if pattern.match(row)), "")
    return text(lang, key) if key else text(lang, "scope_always_row", option=clean(row, None))


def _free_text_option(request: RelayRequest) -> int:
    """The number of the offered free-text row, or 0."""
    return next((i for i, opt in _offered(request) if is_free_text(opt)), 0)


def _allow_offered(request: RelayRequest) -> bool:
    return not (request.local_only or presses_paid(request, "y")
                or refuses_permanent(request, "y", permanent_ok=request.direct))


def answer_payload(request: RelayRequest, choice: str, text: str = "") -> dict[str, Any] | None:
    """The ``ui.pane.sendKeys`` answer for ``choice`` (and the free ``text`` its
    free-text row takes), or None if it does not fit the request."""
    if request.kind == "permission":
        if choice in ("y", "n") and not text:
            return {"kind": "permission", "choice": "allow" if choice == "y" else "deny"}
        # A row of the menu by its number (a "don't ask again" row, say).
        rows = choice_numbers(choice)
        if len(rows) == 1 and not text and 1 <= rows[0] <= len(request.options):
            return {"kind": "question", "option": rows[0]}
        return None
    numbers = choice_numbers(choice)
    if request.kind != "question" or not numbers:
        return None
    if request.options and numbers[-1] > len(request.options):
        return None
    free = _free_text_option(request)
    if free in numbers and not text or text and free not in numbers:
        return None  # a free-text row takes text, and only it does
    if request.multi:
        offered = {i for i, _ in _offered(request)}
        if not set(numbers) <= offered:
            return None
        return {"kind": "multi", "options": numbers, **({"text": text} if text else {})}
    if len(numbers) != 1:
        return None
    return {"kind": "question", "option": numbers[0], **({"text": text} if text else {})}


#: The longest option text an answer note quotes.
_LABEL_MAX = 80


def _picked_label(options: list[str] | None, n: int) -> str:
    """Row ``n`` of ``options`` as the note quotes it, or "" for a row it does not
    quote (out of range, or a free-text row: its text is the answer)."""
    if not options or not 1 <= n <= len(options) or is_free_text(options[n - 1]):
        return ""
    label = option_text(_MULTI_SELECT_RE.sub("", options[n - 1]).strip())
    return label if len(label) <= _LABEL_MAX else label[:_LABEL_MAX - 1] + "…"


def describe_answer(answer: dict[str, Any], lang: str = DEFAULT_LANGUAGE, options: list[str] | None = None) -> str:
    """What an answer says on its card and in its reply. Given the menu's
    ``options``, a picked row is quoted after its number."""
    if answer["kind"] == "permission":
        return text(lang, "allow" if answer["choice"] == "allow" else "deny")
    if answer["kind"] == "multi":
        sep = text(lang, "sep")
        picked = text(lang, "option", n=sep.join(str(n) for n in answer["options"]))
        labels = sep.join(label for label in (_picked_label(options, n) for n in answer["options"]) if label)
        if labels:
            picked = text(lang, "labeled", option=picked, label=labels)
        return picked + (text(lang, "with_free") if answer.get("text") else "")
    picked = text(lang, "option", n=answer["option"])
    label = _picked_label(options, answer["option"])
    if label:
        picked = text(lang, "labeled", option=picked, label=label)
    return picked + (text(lang, "free") if answer.get("text") else "")


def invalid_reply(request: RelayRequest, lang: str = DEFAULT_LANGUAGE) -> str:
    """What a question answer that did not fit is told."""
    if request.multi or _free_text_option(request):
        return text(lang, "invalid_hint", hint=answer_hint(request, lang))
    return text(lang, "invalid")


#: Put before every line pasted from the screen, so none of them can pass for
#: one of Navide's own lines (a risk line, say) on the card.
_QUOTE = "│ "


def option_text(option: str) -> str:
    """A menu row read off the screen, safe on a card line or a button: cleaned
    as change_gate_text.clean cleans a card value."""
    from ..change_gate_text import clean

    return clean(option, None)


def screen_lines(pasted: str) -> list[str]:
    """``pasted`` (a prompt or command read off the screen) as card lines: the
    line breaks and each line's indentation kept, each line cleaned as
    change_gate_text.clean cleans a card value (control and format characters,
    bidi overrides and zero-width ones among them, and blank-looking fillers
    gone; no Markdown link able to form), and quoted."""
    from ..change_gate_text import clean

    out = []
    for line in pasted.strip("\n").split("\n"):
        indent = len(line) - len(line.lstrip(" \t"))
        out.append((_QUOTE + " " * indent + clean(line, None)).rstrip())
    return out


# agy's ask_question numbers its questions ("Question 1/2: …") and shows one at a time.
_QUESTION_STEP_RE = re.compile(r"\bQuestion (\d+)/(\d+):")


def question_step(prompt: str) -> tuple[int, int] | None:
    """Where ``prompt`` is in a questionnaire of several questions: (n, m), the
    last "Question n/m:" on it; None for a single question or none."""
    found = _QUESTION_STEP_RE.findall(prompt or "")
    if not found:
        return None
    n, m = (int(x) for x in found[-1])
    return (n, m) if m > 1 and 1 <= n <= m else None


def expired_note(request: RelayRequest) -> tuple[str, dict[str, Any]]:
    """The notices key (and its fields) an expired prompt is settled with. agy
    hands a questionnaire to the agent only after its last question, so one that
    expired part way was not sent: it says where it stopped."""
    step = question_step(request.prompt)
    return ("relay_questionnaire_stopped", {"n": step[0]}) if step else ("relay_expired", {})


def _card_lines(request: RelayRequest, lang: str, bold: bool) -> list[str]:
    """A permission card's head as prompt_action words it: the question, what
    the CLI says it is for, where it goes, and its warning."""
    from . import prompt_action

    card = request.card
    title = str(card.get("title") or "")
    lines = [f"**{title}**" if bold else title, prompt_action.lead_line(card)]
    lines += [prompt_action.destination_line(card, lang), prompt_action.warning_line(card, lang)]
    return [line for line in lines if line]


def prompt_text(request: RelayRequest, prompt: str, lang: str = DEFAULT_LANGUAGE, *, bold: bool = False) -> str:
    """The prompt's chat message. A permission card with ``request.card`` opens on
    its question (in bold where ``bold``: the chat renders Markdown), then quotes
    the box and adds its notes; any other prompt keeps the risk lines and head."""
    worded = request.kind == "permission" and bool(request.card.get("title"))
    if worded:
        lines = _card_lines(request, lang, bold)
    else:
        lines = [*risk_lines(request, lang), text(lang, "prompt_head", kind=request.kind)]
    step = question_step(request.prompt)
    if step:
        lines.append(text(lang, "question_step", n=step[0], m=step[1]))
    if prompt.strip():
        lines.extend(screen_lines(prompt))
    if worded:
        lines.extend(str(note) for note in request.card.get("notes") or [])
    if request.kind != "question":
        lines.extend(paid_lines(request, lang))
    if request.kind == "question":
        for i, opt in _offered(request):
            lines.append(f"{i}. {option_text(opt)}")
        lines.extend(paid_lines(request, lang)[-1:])
        lines.append(answer_hint(request, lang, example=request.replaced))
    elif _allow_offered(request):
        lines.append(text(lang, "reply_yes_no", id=request.id))
    elif request.confirm_in_dm:
        lines.append(text(lang, "reply_dm_confirm", id=request.id))
    elif request.local_only or presses_paid(request, "y"):
        lines.append(text(lang, "reply_no_local", id=request.id))
    else:
        lines.append(text(lang, "reply_no_permanent", id=request.id))
    return "\n".join(lines)


def answer_hint(request: RelayRequest, lang: str = DEFAULT_LANGUAGE, *, example: bool = False) -> str:
    """How to answer ``request`` from chat, in one line. ``example``: with an answer that can be
    typed as it stands, for a chat whose bare answer did not count."""
    if request.kind == "question":
        free = _free_text_option(request)
        if request.multi:
            boxes = [i for i, _ in _offered(request) if i != free and i not in paid_rows(request)]
            example = ",".join(str(i) for i in boxes[:2]) or "1"
            hint = text(lang, "hint_multi", id=request.id, example=example)
            if free:
                hint += text(lang, "hint_multi_free", free=free, id=request.id)
            return hint
        hint = text(lang, "hint_single", id=request.id)
        if example:
            row = next((i for i, _ in _offered(request) if i != free and i not in paid_rows(request)), 0)
            hint += text(lang, "hint_example", example=row, id=request.id) if row else ""
        if free:
            hint += text(lang, "hint_single_free", free=free, id=request.id)
        return hint
    if _allow_offered(request):
        return text(lang, "reply_yes_no", id=request.id)
    if request.confirm_in_dm:
        return text(lang, "reply_dm_confirm", id=request.id)
    return text(lang, "hint_no_computer", id=request.id)


def is_pending_command(body: str, identity: str = "") -> bool:
    """``/pending``, optionally ``@bot``-addressed or after a mention; one addressed to
    another bot is not ours."""
    return is_command_word(body, "/pending", identity)


def is_command_word(body: str, word: str, identity: str = "") -> bool:
    """``body`` is the command ``word`` alone, optionally ``@bot``-addressed or after a
    mention; one addressed to another bot is not ours."""
    rest = strip_mention(body, identity)
    if not rest.startswith("/") or " " in rest:
        return False
    head, _, bot = rest.partition("@")
    if bot and identity and bot.lower() != identity.lstrip("@").lower():
        return False
    return head.lower() == word


HELD_PROMPT_MAX = 300


def held_text(request: RelayRequest, lang: str = DEFAULT_LANGUAGE, *, example: bool = False) -> str:
    """The prompt, its options and how to answer, for a warning that may be read
    long after the prompt message itself scrolled away: the card's risk lines,
    the command (or prompt) cleaned and quoted as the card shows it, and a line
    saying so when it is longer than this warning shows."""
    from .outgoing import head

    shown = (request.command or request.prompt).strip()
    clipped = len(shown) > HELD_PROMPT_MAX
    lines = [*risk_lines(request, lang), *(screen_lines(head(shown, HELD_PROMPT_MAX)) if shown else [])]
    if clipped:
        lines.append(text(lang, "held_clipped"))
    if request.kind == "question":
        lines += [f"{i}. {option_text(opt)}" for i, opt in _offered(request)]
    lines += paid_lines(request, lang)[-1:]
    lines.append(answer_hint(request, lang, example=example))
    return "\n".join(lines)


def _label(text: str, *, masked: bool = True) -> str:
    """A button's words, cut so that no part of a secret is left at the end
    (not ``masked``: just cut, for the computer's own card and a phone, which masks by its own rules)."""
    from .. import mobile_words
    from .outgoing import head

    if masked:
        return head(text, 40)
    words = mobile_words.cut(text, 40)
    return text[:40] if words is None else words


def _permanent_buttons(request: RelayRequest, lang: str, *, masked: bool = True) -> list[tuple[str, str]]:
    return [(_label(scope_label(opt, lang), masked=masked), f"{CALLBACK_PREFIX}{request.id}:{i}")
            for i, opt in permanent_rows(request) if i not in paid_rows(request)]


def row_label(request: RelayRequest, n: int, lang: str = DEFAULT_LANGUAGE, *, masked: bool = True) -> str:
    """Row ``n``'s button: named for its scope when it lasts, else the row itself."""
    option = request.options[n - 1]
    return _label(scope_label(option, lang) if permanent_row(request, n) else option_text(option), masked=masked)


def more_rows(request: RelayRequest) -> list[int]:
    """A private chat's permission rows besides its allow (row 1) and its refusal:
    what 更多選項 holds, the permanent-allow rows among them. None elsewhere."""
    if not request.direct or request.kind != "permission":
        return []
    return [i for i, opt in enumerate(request.options[:MAX_BUTTON_OPTIONS], 1)
            if i > 1 and not _DENY_OPTION_RE.match(opt)]


def _more(request: RelayRequest, lang: str, *, masked: bool = True) -> list[tuple[str, str]]:
    """more_rows as buttons, less the paid ones."""
    return [(row_label(request, n, lang, masked=masked), f"{CALLBACK_PREFIX}{request.id}:{n}")
            for n in more_rows(request) if n not in paid_rows(request)]


def buttons_for(request: RelayRequest, lang: str = DEFAULT_LANGUAGE, *, stacked: bool = False,
                masked: bool = True) -> list[tuple[str, str]]:
    """The request's buttons. ``stacked``: the chat can swap them in place, so a
    permission card's permanent-allow rows wait behind 更多選項 (more_buttons).
    ``masked``: as in _label."""
    if request.kind == "permission":
        if request.confirm_in_dm:
            # A group's card: unchanged, whatever the card says.
            return [(text(lang, "confirm_in_dm"), f"{CALLBACK_PREFIX}{request.id}:y"),
                    (text(lang, "deny"), f"{CALLBACK_PREFIX}{request.id}:n")]
        # The card's own labels in a private chat; a group's buttons stay as they were.
        card = request.card if request.direct else {}
        deny = (str(card.get("reject_label") or "") or text(lang, "deny"), f"{CALLBACK_PREFIX}{request.id}:n")
        if not _allow_offered(request):
            # A paid "yes" takes only itself away: the other rows stay.
            return [deny] if request.local_only else [*_more(request, lang, masked=masked), deny]
        rows = _permanent_buttons(request, lang, masked=masked)
        if request.direct and (request.agent_key in PERMANENT_ALLOW_AGENTS or _claude_trust(request)):
            allow = text(lang, "scope_trust_folder")  # its one "yes" trusts the folder for good
        elif request.direct and request.options and permanent_row(request, 1):
            allow = _label(scope_label(request.options[0], lang), masked=masked)  # its "yes" lasts beyond this prompt
        else:
            allow = str(card.get("allow_label") or "") or text(lang, "scope_once" if rows else "allow")
        allow_button = (allow, f"{CALLBACK_PREFIX}{request.id}:y")
        if stacked and card.get("title") and _more(request, lang):
            return [allow_button, deny, (f"{text(lang, 'more_options')} ▾", f"{CALLBACK_PREFIX}{request.id}:more")]
        return [allow_button, *rows, deny]
    if request.multi:
        return []  # without toggle_buttons, several boxes are picked with a typed list
    # A free-text row needs its text, which a button cannot carry.
    return [(_label(f"{i}. {option_text(opt)}", masked=masked), f"{CALLBACK_PREFIX}{request.id}:{i}")
            for i, opt in _offered(request) if not is_free_text(opt) and i not in paid_rows(request)]


def more_buttons(request: RelayRequest, lang: str = DEFAULT_LANGUAGE) -> list[tuple[str, str]]:
    """What 更多選項 swaps a card's buttons to: every row besides its allow and its
    refusal (more_rows; the same callbacks as ever) and 返回; [] when it has none."""
    rows = _more(request, lang) if _allow_offered(request) else []
    return [*rows, (text(lang, "back"), f"{CALLBACK_PREFIX}{request.id}:back")] if rows else []


def one_per_row(buttons: list[tuple[str, str]]) -> bool:
    """Buttons laid out one to a row: a card whose buttons swap in place."""
    return any(_SWAP_RE.match(data) for _, data in buttons)


def toggle_buttons(request: RelayRequest, lang: str = DEFAULT_LANGUAGE) -> list[tuple[str, str]]:
    """A multi-select question's buttons: one per box, ticked or not, then submit.
    The free-text row needs its text, which a button cannot carry."""
    boxes = [(_label(f"{'✓' if i in request.ticked else '☐'} {i}. {option_text(_MULTI_SELECT_RE.sub('', opt, count=1))}"),
              f"{CALLBACK_PREFIX}{request.id}:t{i}") for i, opt in _offered(request)
             if not is_free_text(opt) and i not in paid_rows(request)]
    return [*boxes, (text(lang, "submit"), f"{CALLBACK_PREFIX}{request.id}:s")]


def toggle(request: RelayRequest, n: int) -> bool:
    """Tick or untick box ``n``; False when it is not a box a button may tick."""
    if not request.multi or n in paid_rows(request) \
            or n not in {i for i, opt in _offered(request) if not is_free_text(opt)}:
        return False
    request.ticked ^= {n}
    return True


def ticked_choice(request: RelayRequest) -> str:
    """The ticked boxes as a choice ("1,3"), "" when none is."""
    return ",".join(str(n) for n in sorted(request.ticked))


class RelayTable:
    def __init__(self, *, clock=time.monotonic,
                 on_expired: Callable[[RelayRequest], None] | None = None) -> None:
        self._clock = clock
        self._by_id: dict[str, RelayRequest] = {}
        # Told of each request the TTL removed, so its chat prompt can be settled.
        self._on_expired = on_expired

    def create(
        self, pane_id: str, kind: str, options: list[str], loc: Location, prompt: str = "",
        agent_key: str = "", multi: bool = False,
    ) -> RelayRequest:
        self.prune()
        rid = new_request_id()
        while rid in self._by_id:
            rid = new_request_id()
        req = RelayRequest(rid, pane_id, kind, list(options), loc, self._clock(), prompt,
                           agent_key=agent_key, multi=multi)
        if multi:
            req.ticked = {i for i, opt in _offered(req) if not is_free_text(opt) and _CHECKED_RE.match(opt)
                          and i not in paid_rows(req)}
        self._by_id[rid] = req
        return req

    def take(self, request_id: str) -> RelayRequest | None:
        """Single use: the request is gone once taken."""
        self.prune()
        return self._by_id.pop(request_id, None)

    def get(self, request_id: str) -> RelayRequest | None:
        """The live request, left answerable: an answer that is refused or not sent
        must not use it up."""
        self.prune()
        return self._by_id.get(request_id)

    def expire_pane(self, pane_id: str) -> list[RelayRequest]:
        """Drop the pane's requests; returns them so their chat messages can be settled."""
        gone = [req for req in self._by_id.values() if req.pane_id == pane_id]
        for req in gone:
            del self._by_id[req.id]
        return gone

    def prune(self) -> list[RelayRequest]:
        """Drop the requests older than REQUEST_TTL_S; returns them."""
        cutoff = self._clock() - REQUEST_TTL_S
        gone = [req for req in self._by_id.values() if req.created < cutoff]
        for req in gone:
            del self._by_id[req.id]
            if self._on_expired is not None:
                self._on_expired(req)
        return gone

    def all(self) -> list[RelayRequest]:
        """Every live request, whichever chat it was prompted in."""
        self.prune()
        return list(self._by_id.values())

    def for_location(self, location_key: str) -> list[RelayRequest]:
        self.prune()
        return [r for r in self._by_id.values() if r.loc.key() == location_key]

    def for_pane(self, pane_id: str) -> list[RelayRequest]:
        return [r for r in self._by_id.values() if r.pane_id == pane_id]
