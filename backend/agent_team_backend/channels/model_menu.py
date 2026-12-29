"""/model in a chat: switch a bound pane's model with two presses (0.2.42).

Step 1 picks a pane (the bound pane and its children, the tree /status shows),
step 2 a model: for claude, the rows the pane's own /model picker lists
(ui.pane.listModels), else claude's families; an effort is a third, optional
step, because only a restart can apply one. A switch that would restart the
pane asks first (the "restart" step). The switch itself is cli_set_model's (mcp_server.pane_model_tool
.switch_pane_model): claude through its /model picker with `s`, codex with
`/model <id>`, anything else, or any effort, a restart onto `--model`. Only
this session changes; the CLI's saved default is left alone.

A Telegram client can send any callback data, so a button carries a random
token and nothing else. The token is looked up here and counts only from the
chat it was sent to and from the person who opened the menu. Every render
mints fresh tokens and kills the last ones, so a button works once, and a
menu dies after MENU_TTL_S or when its switch is sent.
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

CALLBACK_PREFIX = "nv5:"
# The /status button: opens a fresh menu for whoever presses it (handled as a typed /model).
OPEN_CALLBACK = "nv5:open"
WORDS = {"/model"}
# The quick menu's alphabet: letters and digits that read unambiguously.
TOKEN_ALPHABET = quick_menu.TOKEN_ALPHABET
TOKEN_LENGTH = 10
MENU_TTL_S = 1800.0
MAX_MENUS = 200
_CALLBACK_RE = re.compile(rf"^nv5:([{TOKEN_ALPHABET}]{{{TOKEN_LENGTH}}})$")

# claude's /model picker rows, by the alias the picker matches to one row of each family.
# Mirrors claudePickerLabel's families in src/renderer/src/lib/liveModelSwitch.ts (a guard
# test keeps the two in step).
CLAUDE_MODELS: tuple[tuple[str, str, str], ...] = (
    # (alias, family, the family's current model: the row the alias picks)
    ("opus", "Opus", "claude-opus-5-5"), ("sonnet", "Sonnet", "claude-sonnet-5-5"),
    ("haiku", "Haiku", "claude-haiku-5-5"), ("fable", "Fable", "claude-fable-5-2"),
)
MODELS_PER_ROW = 2
EFFORTS_PER_ROW = 3
LABEL_MAX = 30

# A failed switch's error_code -> the words for it; any other shows its error.
FAILED_WHY = {"model-extra-usage": "failed_extra_usage", "picker-not-shown": "failed_no_picker"}

STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "open": "🧠 切換模型",
        "pick_pane": "🧠 切換模型：選分格",
        "pick_model": "🧠 {pane}（{agent}）目前：{current}\n選要切換的模型（只改這次對話）",
        "pick_effort": "⚙️ {pane} → {model}\n選強度：會重開分格，分格 id 會變",
        "default": "預設",
        "effort_button": "⚙️ 也調強度（會重開分格）",
        "back": "◀ 換分格",
        "cancel": "✖ 取消",
        "cancelled": "已取消切換模型。",
        "not_owner": "只有開這份選單的人能按。要切換請自己傳 {cmd}。",
        "expired": "這份選單已過期或分格已變動，請重傳 {cmd}。",
        "no_panes": "這個聊天室沒有可以切換模型的分格。",
        "no_models": "{pane}（{agent}）沒有可選的模型清單，請打字：{cmd} {n} <模型 id>",
        "unsupported": "{pane}（{agent}）不能切換模型。",
        "switching": "⏳ 正在把 {pane} 切到 {model}…",
        "ok": "✅ {pane} 已切到 {model}。",
        "restarted": "分格已重開，名稱、對話與聊天綁定都保留。",
        "needs_restart": "🔄 {pane} 要重開分格才能切到 {model}，名稱、對話與聊天綁定都會保留。要重開嗎？",
        "restart_button": "🔄 重開並切換",
        "needs_restart_retry": "{pane} 要重開分格才能切到 {model}，這次沒有切換。要切換請再傳 {cmd}。",
        "audited": "已寫入 Navide Guard 稽核。",
        "failed": "❌ {pane} 沒有切到 {model}：{error}",
        "failed_extra_usage": "這個模型可能會用到額外用量，請在電腦上自己選。",
        "failed_no_picker": "讀不到模型選單。請再試一次，或在電腦上自己選。",
        "busy": "⏳ {pane} 正在執行中，沒有中斷它。",
        "busy_awaiting": "它在等確認，可以先用 /pending 回答。",
        "wait_button": "⏳ 閒置後切換",
        "queued": "⏳ 這一輪結束後把 {pane} 切到 {model}。要取消請傳 {cmd} cancel。",
        "replaced": "先前排隊要把 {pane} 切到 {model} 的請求，已由新的取代。",
        "unqueue_button": "✖ 取消排隊",
        "unqueued": "已取消，{pane} 維持目前的模型。",
        "unqueued_elsewhere": "{pane} 排隊要切到 {model} 的請求，已在電腦上取消。",
        "cleared_gone": "{pane} 已關閉或重建，排隊要切到 {model} 的請求已取消。",
        "cleared_cli-changed": "{pane} 換了 CLI，排隊要切到 {model} 的請求已取消。",
        "cleared_ended": "{pane} 已結束，排隊要切到 {model} 的請求已取消。",
        "nothing_queued": "沒有排隊中的模型切換。",
        "list_hint": "回覆 {cmd} <編號> <模型> 切換，例如：{cmd} 1 sonnet",
        "restart_note": "換模型會重新啟動分格，對話會接著進行。",
    },
    "en-US": {
        "open": "🧠 Switch model",
        "pick_pane": "🧠 Switch model: pick a pane",
        "pick_model": "🧠 {pane} ({agent}) now on: {current}\nPick a model (this conversation only)",
        "pick_effort": "⚙️ {pane} → {model}\nPick an effort: the pane restarts and gets a new id",
        "default": "default",
        "effort_button": "⚙️ Also set effort (restarts)",
        "back": "◀ Other pane",
        "cancel": "✖ Cancel",
        "cancelled": "Model switch cancelled.",
        "not_owner": "Only the person who opened this menu can use it. Send {cmd} to open your own.",
        "expired": "This menu expired or its panes changed. Send {cmd} again.",
        "no_panes": "This chat has no pane whose model can be switched.",
        "no_models": "{pane} ({agent}) has no model list to pick from. Type: {cmd} {n} <model id>",
        "unsupported": "{pane} ({agent}) cannot switch its model.",
        "switching": "⏳ Switching {pane} to {model}…",
        "ok": "✅ {pane} is now on {model}.",
        "restarted": "The pane restarted; its name, conversation and chat binding are kept.",
        "needs_restart": "🔄 {pane} has to restart to switch to {model}; its name, conversation and chat binding are kept. Restart it?",
        "restart_button": "🔄 Restart and switch",
        "needs_restart_retry": "{pane} has to restart to switch to {model}, so it was not switched. Send {cmd} again to switch.",
        "audited": "Recorded in the Navide Guard audit log.",
        "failed": "❌ {pane} did not switch to {model}: {error}",
        "failed_extra_usage": "This model may use extra usage. Choose it yourself on the computer.",
        "failed_no_picker": "The model menu could not be read. Try again, or choose it yourself on the computer.",
        "busy": "⏳ {pane} is working; it was not interrupted.",
        "busy_awaiting": "It is waiting for a confirmation; answer it with /pending first.",
        "wait_button": "⏳ Switch when idle",
        "queued": "⏳ {pane} switches to {model} when this turn ends. To cancel, send {cmd} cancel.",
        "replaced": "The queued switch of {pane} to {model} was replaced by a newer one.",
        "unqueue_button": "✖ Cancel switch",
        "unqueued": "Cancelled; {pane} stays on its current model.",
        "unqueued_elsewhere": "The queued switch of {pane} to {model} was cancelled on the computer.",
        "cleared_gone": "{pane} was closed or rebuilt; its queued switch to {model} was cancelled.",
        "cleared_cli-changed": "{pane} changed CLI; its queued switch to {model} was cancelled.",
        "cleared_ended": "{pane} stopped; its queued switch to {model} was cancelled.",
        "nothing_queued": "No model switch is queued.",
        "list_hint": "Reply {cmd} <number> <model> to switch, e.g. {cmd} 1 sonnet",
        "restart_note": "Changing the model restarts the pane; the conversation continues.",
    },
    "ja-JP": {
        "open": "🧠 モデル切替",
        "pick_pane": "🧠 モデル切替：ペインを選択",
        "pick_model": "🧠 {pane}（{agent}）現在：{current}\n切り替えるモデルを選択（この会話のみ）",
        "pick_effort": "⚙️ {pane} → {model}\n強度を選択：ペインが再起動し、id が変わります",
        "default": "既定",
        "effort_button": "⚙️ 強度も変更（再起動）",
        "back": "◀ 別のペイン",
        "cancel": "✖ キャンセル",
        "cancelled": "モデルの切り替えを取り消しました。",
        "not_owner": "このメニューを開いた人だけが押せます。切り替えるには自分で {cmd} を送ってください。",
        "expired": "このメニューは期限切れか、ペインが変わりました。{cmd} をもう一度送ってください。",
        "no_panes": "このチャットにはモデルを切り替えられるペインがありません。",
        "no_models": "{pane}（{agent}）には選べるモデル一覧がありません。入力してください：{cmd} {n} <モデル id>",
        "unsupported": "{pane}（{agent}）はモデルを切り替えられません。",
        "switching": "⏳ {pane} を {model} に切り替え中…",
        "ok": "✅ {pane} を {model} に切り替えました。",
        "restarted": "ペインを再起動しました。名前・会話・チャットの連携はそのままです。",
        "needs_restart": "🔄 {pane} を {model} に切り替えるにはペインの再起動が必要です。名前・会話・チャットの連携はそのままです。再起動しますか？",
        "restart_button": "🔄 再起動して切替",
        "needs_restart_retry": "{pane} を {model} に切り替えるには再起動が必要なため、切り替えていません。切り替えるには {cmd} をもう一度送ってください。",
        "audited": "Navide Guard の監査ログに記録しました。",
        "failed": "❌ {pane} を {model} に切り替えられませんでした：{error}",
        "failed_extra_usage": "このモデルは追加の使用量を消費する場合があります。パソコンでご自身で選んでください。",
        "failed_no_picker": "モデルのメニューを読み取れませんでした。もう一度試すか、パソコンでご自身で選んでください。",
        "busy": "⏳ {pane} は実行中です。中断はしていません。",
        "busy_awaiting": "確認待ちです。先に /pending で回答できます。",
        "wait_button": "⏳ 待機後に切替",
        "queued": "⏳ このターンが終わったら {pane} を {model} に切り替えます。取り消すには {cmd} cancel を送ってください。",
        "replaced": "{pane} を {model} に切り替える予約は、新しい予約に置き換えられました。",
        "unqueue_button": "✖ 予約を取り消す",
        "unqueued": "取り消しました。{pane} は今のモデルのままです。",
        "unqueued_elsewhere": "{pane} を {model} に切り替える予約は、コンピューターで取り消されました。",
        "cleared_gone": "{pane} が閉じられたか作り直されたため、{model} への切り替え予約を取り消しました。",
        "cleared_cli-changed": "{pane} の CLI が変わったため、{model} への切り替え予約を取り消しました。",
        "cleared_ended": "{pane} が終了したため、{model} への切り替え予約を取り消しました。",
        "nothing_queued": "予約中のモデル切り替えはありません。",
        "list_hint": "{cmd} <番号> <モデル> で切り替え。例：{cmd} 1 sonnet",
        "restart_note": "モデルを変えるとペインが再起動します。会話はそのまま続きます。",
    },
    "zh-CN": {
        "open": "🧠 切换模型",
        "pick_pane": "🧠 切换模型：选分格",
        "pick_model": "🧠 {pane}（{agent}）当前：{current}\n选要切换的模型（只改这次对话）",
        "pick_effort": "⚙️ {pane} → {model}\n选强度：会重开分格，分格 id 会变",
        "default": "默认",
        "effort_button": "⚙️ 也调强度（会重开分格）",
        "back": "◀ 换分格",
        "cancel": "✖ 取消",
        "cancelled": "已取消切换模型。",
        "not_owner": "只有打开这份菜单的人能按。要切换请自己发 {cmd}。",
        "expired": "这份菜单已过期或分格已变动，请重发 {cmd}。",
        "no_panes": "这个聊天室没有可以切换模型的分格。",
        "no_models": "{pane}（{agent}）没有可选的模型列表，请输入：{cmd} {n} <模型 id>",
        "unsupported": "{pane}（{agent}）不能切换模型。",
        "switching": "⏳ 正在把 {pane} 切到 {model}…",
        "ok": "✅ {pane} 已切到 {model}。",
        "restarted": "分格已重开，名称、对话与聊天绑定都保留。",
        "needs_restart": "🔄 {pane} 要重开分格才能切到 {model}，名称、对话与聊天绑定都会保留。要重开吗？",
        "restart_button": "🔄 重开并切换",
        "needs_restart_retry": "{pane} 要重开分格才能切到 {model}，这次没有切换。要切换请再发 {cmd}。",
        "audited": "已写入 Navide Guard 审计。",
        "failed": "❌ {pane} 没有切到 {model}：{error}",
        "failed_extra_usage": "这个模型可能会用到额外用量，请在电脑上自己选。",
        "failed_no_picker": "读不到模型菜单。请再试一次，或在电脑上自己选。",
        "busy": "⏳ {pane} 正在执行中，没有中断它。",
        "busy_awaiting": "它在等确认，可以先用 /pending 回答。",
        "wait_button": "⏳ 闲置后切换",
        "queued": "⏳ 这一轮结束后把 {pane} 切到 {model}。要取消请发送 {cmd} cancel。",
        "replaced": "先前排队要把 {pane} 切到 {model} 的请求，已由新的取代。",
        "unqueue_button": "✖ 取消排队",
        "unqueued": "已取消，{pane} 保持当前的模型。",
        "unqueued_elsewhere": "{pane} 排队要切到 {model} 的请求，已在电脑上取消。",
        "cleared_gone": "{pane} 已关闭或重建，排队要切到 {model} 的请求已取消。",
        "cleared_cli-changed": "{pane} 换了 CLI，排队要切到 {model} 的请求已取消。",
        "cleared_ended": "{pane} 已结束，排队要切到 {model} 的请求已取消。",
        "nothing_queued": "没有排队中的模型切换。",
        "list_hint": "回复 {cmd} <编号> <模型> 切换，例如：{cmd} 1 sonnet",
        "restart_note": "更换模型会重新启动分格，对话会接着进行。",
    },
    "ko-KR": {
        "open": "🧠 모델 전환",
        "pick_pane": "🧠 모델 전환: pane 선택",
        "pick_model": "🧠 {pane}({agent}) 현재: {current}\n전환할 모델을 고르세요(이 대화만)",
        "pick_effort": "⚙️ {pane} → {model}\n강도 선택: pane이 다시 시작되고 id가 바뀌어요",
        "default": "기본값",
        "effort_button": "⚙️ 강도도 설정(재시작)",
        "back": "◀ 다른 pane",
        "cancel": "✖ 취소",
        "cancelled": "모델 전환을 취소했어요.",
        "not_owner": "이 메뉴를 연 사람만 누를 수 있어요. 직접 {cmd}을 보내 주세요.",
        "expired": "이 메뉴가 만료됐거나 pane이 바뀌었어요. {cmd}을 다시 보내 주세요.",
        "no_panes": "이 채팅에는 모델을 바꿀 수 있는 pane이 없어요.",
        "no_models": "{pane}({agent})에는 고를 모델 목록이 없어요. 입력하세요: {cmd} {n} <모델 id>",
        "unsupported": "{pane}({agent})은(는) 모델을 바꿀 수 없어요.",
        "switching": "⏳ {pane}을(를) {model}(으)로 전환하는 중…",
        "ok": "✅ {pane}이(가) {model}(으)로 전환됐어요.",
        "restarted": "pane을 다시 시작했어요. 이름, 대화, 채팅 연결은 그대로예요.",
        "needs_restart": "🔄 {pane}을(를) {model}(으)로 바꾸려면 pane을 다시 시작해야 해요. 이름, 대화, 채팅 연결은 그대로예요. 다시 시작할까요?",
        "restart_button": "🔄 재시작하고 전환",
        "needs_restart_retry": "{pane}을(를) {model}(으)로 바꾸려면 다시 시작해야 해서 전환하지 않았어요. 전환하려면 {cmd}을 다시 보내 주세요.",
        "audited": "Navide Guard 감사 기록에 남겼어요.",
        "failed": "❌ {pane}을(를) {model}(으)로 전환하지 못했어요: {error}",
        "failed_extra_usage": "이 모델은 추가 사용량을 쓸 수 있어요. 컴퓨터에서 직접 선택하세요.",
        "failed_no_picker": "모델 메뉴를 읽지 못했어요. 다시 시도하거나 컴퓨터에서 직접 선택하세요.",
        "busy": "⏳ {pane}이(가) 작업 중이에요. 중단하지 않았어요.",
        "busy_awaiting": "확인을 기다리는 중이에요. 먼저 /pending으로 답할 수 있어요.",
        "wait_button": "⏳ 유휴 시 전환",
        "queued": "⏳ 이번 턴이 끝나면 {pane}을(를) {model}(으)로 전환해요. 취소하려면 {cmd} cancel을 보내세요.",
        "replaced": "{pane}을(를) {model}(으)로 바꾸려던 대기 요청은 새 요청으로 대체됐어요.",
        "unqueue_button": "✖ 대기 취소",
        "unqueued": "취소했어요. {pane}은(는) 지금 모델을 유지해요.",
        "unqueued_elsewhere": "{pane}을(를) {model}(으)로 바꾸려던 대기 요청이 컴퓨터에서 취소됐어요.",
        "cleared_gone": "{pane}이(가) 닫히거나 다시 만들어져 {model}(으)로의 대기 전환을 취소했어요.",
        "cleared_cli-changed": "{pane}의 CLI가 바뀌어 {model}(으)로의 대기 전환을 취소했어요.",
        "cleared_ended": "{pane}이(가) 종료되어 {model}(으)로의 대기 전환을 취소했어요.",
        "nothing_queued": "대기 중인 모델 전환이 없어요.",
        "list_hint": "{cmd} <번호> <모델>로 답하면 전환돼요. 예: {cmd} 1 sonnet",
        "restart_note": "모델을 바꾸면 패널이 다시 시작되고 대화는 이어집니다.",
    },
    "es-ES": {
        "open": "🧠 Cambiar modelo",
        "pick_pane": "🧠 Cambiar modelo: elige un pane",
        "pick_model": "🧠 {pane} ({agent}) usa ahora: {current}\nElige un modelo (solo esta conversación)",
        "pick_effort": "⚙️ {pane} → {model}\nElige el esfuerzo: el pane se reinicia y cambia de id",
        "default": "predeterminado",
        "effort_button": "⚙️ Ajustar esfuerzo (reinicia)",
        "back": "◀ Otro pane",
        "cancel": "✖ Cancelar",
        "cancelled": "Cambio de modelo cancelado.",
        "not_owner": "Solo quien abrió este menú puede usarlo. Envía {cmd} para abrir el tuyo.",
        "expired": "Este menú caducó o sus panes cambiaron. Envía {cmd} de nuevo.",
        "no_panes": "Este chat no tiene ningún pane cuyo modelo se pueda cambiar.",
        "no_models": "{pane} ({agent}) no tiene lista de modelos. Escribe: {cmd} {n} <id del modelo>",
        "unsupported": "{pane} ({agent}) no puede cambiar de modelo.",
        "switching": "⏳ Cambiando {pane} a {model}…",
        "ok": "✅ {pane} usa ahora {model}.",
        "restarted": "El pane se reinició; conserva su nombre, la conversación y el enlace con el chat.",
        "needs_restart": "🔄 {pane} tiene que reiniciarse para cambiar a {model}; conserva su nombre, la conversación y el enlace con el chat. ¿Reiniciarlo?",
        "restart_button": "🔄 Reiniciar y cambiar",
        "needs_restart_retry": "{pane} tiene que reiniciarse para cambiar a {model}, así que no se cambió. Envía {cmd} de nuevo para cambiarlo.",
        "audited": "Registrado en la auditoría de Navide Guard.",
        "failed": "❌ {pane} no cambió a {model}: {error}",
        "failed_extra_usage": "Este modelo puede consumir uso adicional. Elígelo tú mismo en el ordenador.",
        "failed_no_picker": "No se pudo leer el menú de modelos. Inténtalo de nuevo o elígelo tú mismo en el ordenador.",
        "busy": "⏳ {pane} está trabajando; no se interrumpió.",
        "busy_awaiting": "Espera una confirmación; respóndela primero con /pending.",
        "wait_button": "⏳ Cambiar al quedar libre",
        "queued": "⏳ {pane} cambiará a {model} cuando termine este turno. Para cancelar, envía {cmd} cancel.",
        "replaced": "El cambio en cola de {pane} a {model} se sustituyó por uno más reciente.",
        "unqueue_button": "✖ Cancelar cambio",
        "unqueued": "Cancelado; {pane} sigue con su modelo actual.",
        "unqueued_elsewhere": "El cambio en cola de {pane} a {model} se canceló en el ordenador.",
        "cleared_gone": "{pane} se cerró o se reconstruyó; se canceló su cambio en cola a {model}.",
        "cleared_cli-changed": "{pane} cambió de CLI; se canceló su cambio en cola a {model}.",
        "cleared_ended": "{pane} se detuvo; se canceló su cambio en cola a {model}.",
        "nothing_queued": "No hay ningún cambio de modelo en cola.",
        "list_hint": "Responde {cmd} <número> <modelo> para cambiar, p. ej. {cmd} 1 sonnet",
        "restart_note": "Cambiar el modelo reinicia el panel; la conversación continúa.",
    },
    "fr-FR": {
        "open": "🧠 Changer de modèle",
        "pick_pane": "🧠 Changer de modèle : choisissez un pane",
        "pick_model": "🧠 {pane} ({agent}) utilise : {current}\nChoisissez un modèle (cette conversation seulement)",
        "pick_effort": "⚙️ {pane} → {model}\nChoisissez l’effort : le pane redémarre et change d’id",
        "default": "par défaut",
        "effort_button": "⚙️ Régler l’effort (redémarre)",
        "back": "◀ Autre pane",
        "cancel": "✖ Annuler",
        "cancelled": "Changement de modèle annulé.",
        "not_owner": "Seule la personne qui a ouvert ce menu peut s’en servir. Envoyez {cmd} pour ouvrir le vôtre.",
        "expired": "Ce menu a expiré ou ses panes ont changé. Renvoyez {cmd}.",
        "no_panes": "Ce chat n’a aucun pane dont on peut changer le modèle.",
        "no_models": "{pane} ({agent}) n’a pas de liste de modèles. Tapez : {cmd} {n} <id du modèle>",
        "unsupported": "{pane} ({agent}) ne peut pas changer de modèle.",
        "switching": "⏳ Passage de {pane} à {model}…",
        "ok": "✅ {pane} utilise maintenant {model}.",
        "restarted": "Le pane a redémarré ; il garde son nom, la conversation et le lien avec le chat.",
        "needs_restart": "🔄 {pane} doit redémarrer pour passer à {model} ; il garde son nom, la conversation et le lien avec le chat. Le redémarrer ?",
        "restart_button": "🔄 Redémarrer et changer",
        "needs_restart_retry": "{pane} doit redémarrer pour passer à {model} : il n’a donc pas changé. Renvoyez {cmd} pour changer.",
        "audited": "Consigné dans l’audit de Navide Guard.",
        "failed": "❌ {pane} n’est pas passé à {model} : {error}",
        "failed_extra_usage": "Ce modèle peut consommer de l’utilisation supplémentaire. Choisissez-le vous-même sur l’ordinateur.",
        "failed_no_picker": "Impossible de lire le menu des modèles. Réessayez, ou choisissez-le vous-même sur l’ordinateur.",
        "busy": "⏳ {pane} travaille ; il n’a pas été interrompu.",
        "busy_awaiting": "Il attend une confirmation ; répondez d’abord avec /pending.",
        "wait_button": "⏳ Changer une fois libre",
        "queued": "⏳ {pane} passera à {model} à la fin de ce tour. Pour annuler, envoyez {cmd} cancel.",
        "replaced": "Le changement en attente de {pane} vers {model} a été remplacé par un plus récent.",
        "unqueue_button": "✖ Annuler le changement",
        "unqueued": "Annulé ; {pane} garde son modèle actuel.",
        "unqueued_elsewhere": "Le changement en attente de {pane} vers {model} a été annulé sur l’ordinateur.",
        "cleared_gone": "{pane} a été fermé ou reconstruit ; son changement en attente vers {model} est annulé.",
        "cleared_cli-changed": "{pane} a changé de CLI ; son changement en attente vers {model} est annulé.",
        "cleared_ended": "{pane} s’est arrêté ; son changement en attente vers {model} est annulé.",
        "nothing_queued": "Aucun changement de modèle en attente.",
        "list_hint": "Répondez {cmd} <numéro> <modèle> pour changer, par ex. {cmd} 1 sonnet",
        "restart_note": "Changer de modèle redémarre le panneau ; la conversation continue.",
    },
    "de-DE": {
        "open": "🧠 Modell wechseln",
        "pick_pane": "🧠 Modell wechseln: pane wählen",
        "pick_model": "🧠 {pane} ({agent}) läuft auf: {current}\nModell wählen (nur dieses Gespräch)",
        "pick_effort": "⚙️ {pane} → {model}\nAufwand wählen: das pane startet neu und bekommt eine neue id",
        "default": "Standard",
        "effort_button": "⚙️ Auch Aufwand (Neustart)",
        "back": "◀ Anderes pane",
        "cancel": "✖ Abbrechen",
        "cancelled": "Modellwechsel abgebrochen.",
        "not_owner": "Nur wer dieses Menü geöffnet hat, kann es benutzen. Sende {cmd} für ein eigenes.",
        "expired": "Dieses Menü ist abgelaufen oder seine panes haben sich geändert. Sende {cmd} erneut.",
        "no_panes": "Dieser Chat hat kein pane, dessen Modell sich wechseln lässt.",
        "no_models": "{pane} ({agent}) hat keine Modellliste. Tippe: {cmd} {n} <Modell-id>",
        "unsupported": "{pane} ({agent}) kann sein Modell nicht wechseln.",
        "switching": "⏳ {pane} wechselt zu {model}…",
        "ok": "✅ {pane} läuft jetzt auf {model}.",
        "restarted": "Das pane wurde neu gestartet; Name, Gespräch und Chat-Verknüpfung bleiben erhalten.",
        "needs_restart": "🔄 {pane} muss für {model} neu starten; Name, Gespräch und Chat-Verknüpfung bleiben erhalten. Neu starten?",
        "restart_button": "🔄 Neu starten und wechseln",
        "needs_restart_retry": "{pane} muss für {model} neu starten und wurde deshalb nicht umgestellt. Sende {cmd} erneut, um zu wechseln.",
        "audited": "Im Navide-Guard-Audit festgehalten.",
        "failed": "❌ {pane} wurde nicht auf {model} umgestellt: {error}",
        "failed_extra_usage": "Dieses Modell kann zusätzliche Nutzung verbrauchen. Wähle es selbst am Computer aus.",
        "failed_no_picker": "Das Modellmenü konnte nicht gelesen werden. Versuche es erneut oder wähle es selbst am Computer aus.",
        "busy": "⏳ {pane} arbeitet gerade; es wurde nicht unterbrochen.",
        "busy_awaiting": "Es wartet auf eine Bestätigung; beantworte sie zuerst mit /pending.",
        "wait_button": "⏳ Wechseln, wenn frei",
        "queued": "⏳ {pane} wechselt zu {model}, sobald diese Runde endet. Zum Abbrechen {cmd} cancel senden.",
        "replaced": "Der wartende Wechsel von {pane} zu {model} wurde durch einen neueren ersetzt.",
        "unqueue_button": "✖ Wechsel abbrechen",
        "unqueued": "Abgebrochen; {pane} bleibt beim aktuellen Modell.",
        "unqueued_elsewhere": "Der wartende Wechsel von {pane} zu {model} wurde am Computer abgebrochen.",
        "cleared_gone": "{pane} wurde geschlossen oder neu aufgebaut; der wartende Wechsel zu {model} wurde abgebrochen.",
        "cleared_cli-changed": "{pane} hat die CLI gewechselt; der wartende Wechsel zu {model} wurde abgebrochen.",
        "cleared_ended": "{pane} wurde beendet; der wartende Wechsel zu {model} wurde abgebrochen.",
        "nothing_queued": "Kein Modellwechsel wartet.",
        "list_hint": "Antworte {cmd} <Nummer> <Modell> zum Wechseln, z. B. {cmd} 1 sonnet",
        "restart_note": "Ein anderes Modell startet den Bereich neu; das Gespräch geht weiter.",
    },
    "pt-BR": {
        "open": "🧠 Trocar modelo",
        "pick_pane": "🧠 Trocar modelo: escolha um pane",
        "pick_model": "🧠 {pane} ({agent}) usa agora: {current}\nEscolha um modelo (só esta conversa)",
        "pick_effort": "⚙️ {pane} → {model}\nEscolha o esforço: o pane reinicia e muda de id",
        "default": "padrão",
        "effort_button": "⚙️ Ajustar esforço (reinicia)",
        "back": "◀ Outro pane",
        "cancel": "✖ Cancelar",
        "cancelled": "Troca de modelo cancelada.",
        "not_owner": "Só quem abriu este menu pode usá-lo. Envie {cmd} para abrir o seu.",
        "expired": "Este menu expirou ou os panes mudaram. Envie {cmd} de novo.",
        "no_panes": "Este chat não tem pane cujo modelo possa ser trocado.",
        "no_models": "{pane} ({agent}) não tem lista de modelos. Digite: {cmd} {n} <id do modelo>",
        "unsupported": "{pane} ({agent}) não pode trocar de modelo.",
        "switching": "⏳ Trocando {pane} para {model}…",
        "ok": "✅ {pane} agora usa {model}.",
        "restarted": "O pane reiniciou; o nome, a conversa e o vínculo com o chat foram mantidos.",
        "needs_restart": "🔄 {pane} precisa reiniciar para trocar para {model}; o nome, a conversa e o vínculo com o chat são mantidos. Reiniciar?",
        "restart_button": "🔄 Reiniciar e trocar",
        "needs_restart_retry": "{pane} precisa reiniciar para trocar para {model}, então não foi trocado. Envie {cmd} de novo para trocar.",
        "audited": "Registrado na auditoria do Navide Guard.",
        "failed": "❌ {pane} não trocou para {model}: {error}",
        "failed_extra_usage": "Este modelo pode consumir uso extra. Escolha-o você mesmo no computador.",
        "failed_no_picker": "Não foi possível ler o menu de modelos. Tente de novo ou escolha você mesmo no computador.",
        "busy": "⏳ {pane} está trabalhando; não foi interrompido.",
        "busy_awaiting": "Ele espera uma confirmação; responda primeiro com /pending.",
        "wait_button": "⏳ Trocar quando livre",
        "queued": "⏳ {pane} troca para {model} quando este turno terminar. Para cancelar, envie {cmd} cancel.",
        "replaced": "A troca na fila de {pane} para {model} foi substituída por uma mais nova.",
        "unqueue_button": "✖ Cancelar troca",
        "unqueued": "Cancelado; {pane} continua no modelo atual.",
        "unqueued_elsewhere": "A troca na fila de {pane} para {model} foi cancelada no computador.",
        "cleared_gone": "{pane} foi fechado ou reconstruído; a troca na fila para {model} foi cancelada.",
        "cleared_cli-changed": "{pane} trocou de CLI; a troca na fila para {model} foi cancelada.",
        "cleared_ended": "{pane} parou; a troca na fila para {model} foi cancelada.",
        "nothing_queued": "Nenhuma troca de modelo na fila.",
        "list_hint": "Responda {cmd} <número> <modelo> para trocar, por ex. {cmd} 1 sonnet",
        "restart_note": "Mudar o modelo reinicia o painel; a conversa continua.",
    },
    "ru-RU": {
        "open": "🧠 Сменить модель",
        "pick_pane": "🧠 Смена модели: выберите pane",
        "pick_model": "🧠 {pane} ({agent}) сейчас: {current}\nВыберите модель (только для этого разговора)",
        "pick_effort": "⚙️ {pane} → {model}\nВыберите усилие: pane перезапустится и получит новый id",
        "default": "по умолчанию",
        "effort_button": "⚙️ Ещё и усилие (перезапуск)",
        "back": "◀ Другая pane",
        "cancel": "✖ Отмена",
        "cancelled": "Смена модели отменена.",
        "not_owner": "Пользоваться меню может только тот, кто его открыл. Отправьте {cmd}, чтобы открыть своё.",
        "expired": "Меню устарело или его pane изменились. Отправьте {cmd} ещё раз.",
        "no_panes": "В этом чате нет pane, у которой можно сменить модель.",
        "no_models": "У {pane} ({agent}) нет списка моделей. Введите: {cmd} {n} <id модели>",
        "unsupported": "{pane} ({agent}) не может сменить модель.",
        "switching": "⏳ Переключаю {pane} на {model}…",
        "ok": "✅ {pane} теперь на {model}.",
        "restarted": "Pane перезапущена; имя, разговор и привязка к чату сохранены.",
        "needs_restart": "🔄 Чтобы перейти на {model}, {pane} нужно перезапустить; имя, разговор и привязка к чату сохранятся. Перезапустить?",
        "restart_button": "🔄 Перезапустить и сменить",
        "needs_restart_retry": "Чтобы перейти на {model}, {pane} нужно перезапустить, поэтому модель не сменена. Отправьте {cmd} ещё раз.",
        "audited": "Записано в журнал аудита Navide Guard.",
        "failed": "❌ {pane} не переключена на {model}: {error}",
        "failed_extra_usage": "Эта модель может расходовать дополнительное использование. Выберите её сами на компьютере.",
        "failed_no_picker": "Не удалось прочитать меню моделей. Попробуйте ещё раз или выберите модель сами на компьютере.",
        "busy": "⏳ {pane} работает; её не прерывали.",
        "busy_awaiting": "Она ждёт подтверждения; сначала ответьте через /pending.",
        "wait_button": "⏳ Сменить, когда свободна",
        "queued": "⏳ {pane} переключится на {model}, когда закончится этот ход. Чтобы отменить, отправьте {cmd} cancel.",
        "replaced": "Ожидавшая смена {pane} на {model} заменена более новой.",
        "unqueue_button": "✖ Отменить смену",
        "unqueued": "Отменено; {pane} остаётся на текущей модели.",
        "unqueued_elsewhere": "Ожидавшая смена {pane} на {model} отменена на компьютере.",
        "cleared_gone": "{pane} закрыта или пересоздана; ожидавшая смена на {model} отменена.",
        "cleared_cli-changed": "У {pane} сменился CLI; ожидавшая смена на {model} отменена.",
        "cleared_ended": "{pane} остановлена; ожидавшая смена на {model} отменена.",
        "nothing_queued": "Нет ожидающей смены модели.",
        "list_hint": "Ответьте {cmd} <номер> <модель>, например {cmd} 1 sonnet",
        "restart_note": "Смена модели перезапустит панель; разговор продолжится.",
    },
    "vi-VN": {
        "open": "🧠 Đổi mô hình",
        "pick_pane": "🧠 Đổi mô hình: chọn pane",
        "pick_model": "🧠 {pane} ({agent}) đang dùng: {current}\nChọn mô hình (chỉ cuộc trò chuyện này)",
        "pick_effort": "⚙️ {pane} → {model}\nChọn mức nỗ lực: pane sẽ khởi động lại và đổi id",
        "default": "mặc định",
        "effort_button": "⚙️ Chỉnh cả nỗ lực (khởi động lại)",
        "back": "◀ Pane khác",
        "cancel": "✖ Hủy",
        "cancelled": "Đã hủy đổi mô hình.",
        "not_owner": "Chỉ người mở menu này mới bấm được. Hãy gửi {cmd} để mở menu của bạn.",
        "expired": "Menu này đã hết hạn hoặc các pane đã thay đổi. Hãy gửi lại {cmd}.",
        "no_panes": "Cuộc trò chuyện này không có pane nào đổi được mô hình.",
        "no_models": "{pane} ({agent}) không có danh sách mô hình. Hãy gõ: {cmd} {n} <id mô hình>",
        "unsupported": "{pane} ({agent}) không đổi được mô hình.",
        "switching": "⏳ Đang đổi {pane} sang {model}…",
        "ok": "✅ {pane} đã chuyển sang {model}.",
        "restarted": "Pane đã khởi động lại; tên, cuộc trò chuyện và liên kết với chat vẫn giữ nguyên.",
        "needs_restart": "🔄 {pane} cần khởi động lại để đổi sang {model}; tên, cuộc trò chuyện và liên kết với chat vẫn giữ nguyên. Khởi động lại?",
        "restart_button": "🔄 Khởi động lại và đổi",
        "needs_restart_retry": "{pane} cần khởi động lại để đổi sang {model} nên chưa đổi. Hãy gửi lại {cmd} để đổi.",
        "audited": "Đã ghi vào nhật ký kiểm tra Navide Guard.",
        "failed": "❌ {pane} chưa đổi sang {model}: {error}",
        "failed_extra_usage": "Mô hình này có thể dùng đến mức sử dụng thêm. Hãy tự chọn trên máy tính.",
        "failed_no_picker": "Không đọc được menu mô hình. Hãy thử lại hoặc tự chọn trên máy tính.",
        "busy": "⏳ {pane} đang làm việc; không bị ngắt.",
        "busy_awaiting": "Pane đang chờ xác nhận; hãy trả lời bằng /pending trước.",
        "wait_button": "⏳ Đổi khi rảnh",
        "queued": "⏳ {pane} sẽ đổi sang {model} khi lượt này kết thúc. Để hủy, gửi {cmd} cancel.",
        "replaced": "Yêu cầu đổi {pane} sang {model} đang chờ đã được thay bằng yêu cầu mới.",
        "unqueue_button": "✖ Hủy đổi",
        "unqueued": "Đã hủy; {pane} giữ mô hình hiện tại.",
        "unqueued_elsewhere": "Yêu cầu đổi {pane} sang {model} đang chờ đã bị hủy trên máy tính.",
        "cleared_gone": "{pane} đã đóng hoặc được dựng lại; yêu cầu đổi sang {model} đang chờ đã bị hủy.",
        "cleared_cli-changed": "{pane} đã đổi CLI; yêu cầu đổi sang {model} đang chờ đã bị hủy.",
        "cleared_ended": "{pane} đã dừng; yêu cầu đổi sang {model} đang chờ đã bị hủy.",
        "nothing_queued": "Không có yêu cầu đổi mô hình nào đang chờ.",
        "list_hint": "Trả lời {cmd} <số> <mô hình> để đổi, ví dụ {cmd} 1 sonnet",
        "restart_note": "Đổi mô hình sẽ khởi động lại pane; cuộc trò chuyện vẫn tiếp tục.",
    },
}


def text(lang: str, key: str, **kw: Any) -> str:
    table = STRINGS.get(lang) or STRINGS[prompt_skills.DEFAULT_LANGUAGE]
    template = table.get(key) or STRINGS[prompt_skills.DEFAULT_LANGUAGE][key]
    if "{cmd}" in template:
        kw.setdefault("cmd", "/model")
    return template.format(**kw) if kw else template


@dataclass
class PaneRow:
    """One pane the menu offers, as read when the menu opened."""

    pane_id: str
    name: str
    agent_key: str
    model: str = ""
    efforts: tuple[str, ...] = ()
    models: tuple[tuple[str, str], ...] = ()  # (model id, label)
    supports_model: bool = True
    restarts: bool = False  # a switch restarts the pane (VendorSpec.live_model_switch)


# A claude model id as claude's /model picker names its row: "claude-opus-5-5" is "Opus 5.5"
# (claudePickerLabel in src/renderer/src/lib/liveModelSwitch.ts; a dated id names the same row).
_CLAUDE_ID_RE = re.compile(r"^claude-(opus|sonnet|haiku|fable)-(\d+)-(\d+)(?:-\d{8})?$")


def _claude_name(model: str) -> str | None:
    hit = _CLAUDE_ID_RE.match((model or "").strip().lower())
    return f"{hit.group(1).title()} {hit.group(2)}.{hit.group(3)}" if hit else None


def model_label(agent_key: str, model: str, hints: list[str] | tuple[str, ...] = ()) -> str:
    """A model's name, version included, as /model and the window's model chip show it:
    a claude id as its picker row. An alias takes the version of the first hint of its
    family (the model the pane answered on, the ones this workspace used), else its
    family's current model (CLAUDE_MODELS). Any other name is shown as it is."""
    m = (model or "").strip()
    if agent_key != "claude":
        return m
    named = _claude_name(m)
    if named:
        return named
    row = next((r for r in CLAUDE_MODELS if r[0] == m.lower()), None)
    if row is None:
        return m
    _, family, latest = row
    for hint in hints:
        named = _claude_name(hint)
        if named and named.startswith(family + " "):
            return named
    return _claude_name(latest) or family


# The rows a CLI's own /model picker listed when last read (the chat's /model reads them),
# by CLI, in memory only: the window's model chip offers them without opening the picker.
_picker_rows: dict[str, tuple[tuple[str, str], ...]] = {}


def remember_picker_rows(agent_key: str, rows: tuple[tuple[str, str], ...]) -> None:
    _picker_rows[agent_key] = tuple(rows)


def picker_rows(agent_key: str) -> tuple[tuple[str, str], ...]:
    return _picker_rows.get(agent_key, ())


def current_row(rows: tuple[tuple[str, str], ...], model: str, running: str) -> str:
    """The row id a pane runs on: its recorded model's row, the Default row for a pane
    opened on none, or the row named like an alias resolved by the model it answered on."""
    ids = [i for i, _ in rows]
    m = (model or "").strip()
    if m in ids:
        return m
    if not m or m.lower() == "default":
        return "default" if "default" in ids else m
    want = model_label("claude", m, [running])
    return next((i for i, label in rows if label == want), m)


def model_options(agent_key: str, current: str, known: list[str],
                  running: str = "", offered: list[str] | tuple[str, ...] = ()) -> tuple[tuple[str, str], ...]:
    """What the model step offers: claude's picker families, each named with the version
    the pane answered on or this workspace used, else its current one; for any other CLI, the
    models this workspace's panes of the same CLI were opened or switched on (no
    maintained per-vendor list — it would go stale), then the ones the CLI itself lists
    (`offered`, VendorSpec.list_models). The current one is kept first."""
    if agent_key == "claude":
        hints = [running, current, *known]
        return tuple((m, model_label(agent_key, m, hints)) for m, _, _ in CLAUDE_MODELS)
    seen: list[str] = []
    for m in [current, *known, *offered]:
        m = (m or "").strip()
        if m and m not in seen:
            seen.append(m)
    return tuple((m, m) for m in seen)


@dataclass
class Menu:
    id: str
    location_key: str
    sender_id: str
    lang: str
    root_pane_id: str
    panes: list[PaneRow]
    created: float
    step: str = "pane"  # pane | model | effort | busy | restart | queued
    pane_id: str = ""
    model: str = ""
    effort: str = ""
    with_effort: bool = False  # the model step's "also set effort" toggle
    restart: bool = False  # the person agreed to a restart (an effort, or the restart button)
    message_id: str = ""
    tokens: list[str] = field(default_factory=list)

    def row(self) -> PaneRow | None:
        return next((p for p in self.panes if p.pane_id == self.pane_id), None)


@dataclass
class Press:
    menu: Menu
    action: str  # pane | model | effort-step (toggle) | effort | back | cancel | wait | restart | unqueue
    value: str = ""


def parse_callback(data: str) -> str | None:
    """The token of a menu button, or None (OPEN_CALLBACK is not a token)."""
    m = _CALLBACK_RE.match(data or "")
    return m.group(1) if m else None


def parse_command(body: str, words: set[str] = WORDS) -> tuple[int | None, str, str] | None:
    """``/model [n] [model] [effort]`` (``body`` already stripped of an @mention) as
    (1-based pane number or None, model, effort); None when it is not /model. ``words``
    may add the bare word (Mattermost)."""
    parts = (body or "").strip().split()
    if not parts:
        return None
    head = parts[0].lower()
    if "@" in head:
        head = head.split("@", 1)[0]
    if head not in words or len(parts) > 4:
        return None
    rest = parts[1:]
    if head not in WORDS and rest and not rest[0].isdigit():
        return None  # bare, only "model" or "model <n> ...": "model is wrong" is for the pane
    index: int | None = None
    if rest and rest[0].isdigit():
        index = int(rest[0])
        rest = rest[1:]
    if len(rest) > 2:
        return None
    return index, (rest[0] if rest else ""), (rest[1] if len(rest) > 1 else "")


def _label(s: str) -> str:
    return s if len(s) <= LABEL_MAX else s[: LABEL_MAX - 1] + "…"


class ModelMenus:
    """The open /model menus and the tokens of their live buttons."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._menus: dict[str, Menu] = {}
        self._tokens: dict[str, tuple[str, str, str]] = {}  # token -> (menu id, action, value)

    def create(self, *, location_key: str, sender_id: str, lang: str, root_pane_id: str,
               panes: list[PaneRow]) -> Menu:
        self._prune()
        while len(self._menus) >= MAX_MENUS:
            self.close(next(iter(self._menus.values())))
        menu = Menu(id=secrets.token_hex(6), location_key=location_key, sender_id=sender_id,
                    lang=lang, root_pane_id=root_pane_id, panes=panes, created=self._clock())
        if len(panes) == 1:
            menu.step, menu.pane_id = "model", panes[0].pane_id
        self._menus[menu.id] = menu
        return menu

    def press(self, token: str, location_key: str, sender_id: str) -> tuple[Press | None, str]:
        """(press, "") for a live button pressed by the menu's owner in its own chat, else
        (None, "expired" | "not_owner"). A press does not spend the token: the next render
        does, so a press refused further on can be retried until then."""
        self._prune()
        hit = self._tokens.get(token)
        menu = self._menus.get(hit[0]) if hit else None
        if hit is None or menu is None or menu.location_key != location_key:
            return None, "expired"
        if menu.sender_id != sender_id:
            return None, "not_owner"
        return Press(menu, hit[1], hit[2]), ""

    def freeze(self, menu: Menu) -> None:
        """Kill every button the menu shows, keeping the menu for a later render."""
        for t in menu.tokens:
            self._tokens.pop(t, None)
        menu.tokens = []

    def close(self, menu: Menu) -> None:
        """Kill the menu and every button it still shows."""
        self.freeze(menu)
        self._menus.pop(menu.id, None)

    def render(self, menu: Menu) -> tuple[str, list[list[tuple[str, str]]]]:
        """The menu's body and button rows for its current step, on fresh tokens."""
        self.freeze(menu)
        lang = menu.lang

        def button(label: str, action: str, value: str = "") -> tuple[str, str]:
            token = "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(TOKEN_LENGTH))
            self._tokens[token] = (menu.id, action, value)
            menu.tokens.append(token)
            return _label(label), f"{CALLBACK_PREFIX}{token}"

        def chunk(items: list[tuple[str, str]], n: int) -> list[list[tuple[str, str]]]:
            return [items[i:i + n] for i in range(0, len(items), n)]

        cancel = button(text(lang, "cancel"), "cancel")
        row = menu.row()
        if menu.step == "pane" or row is None:
            rows = [[button(f"{p.name} · {p.agent_key} · {p.model or text(lang, 'default')}", "pane", p.pane_id)]
                    for p in menu.panes]
            return text(lang, "pick_pane"), [*rows, [cancel]]
        nav = [button(text(lang, "back"), "back"), cancel] if len(menu.panes) > 1 else [cancel]
        if menu.step == "busy":
            return "", [[button(text(lang, "wait_button"), "wait")], [cancel]]
        if menu.step == "restart":
            return "", [[button(text(lang, "restart_button"), "restart")], [cancel]]
        if menu.step == "queued":
            return "", [[button(text(lang, "unqueue_button"), "unqueue")]]
        if menu.step == "effort":
            efforts = [button(e, "effort", e) for e in row.efforts]
            body = text(lang, "pick_effort", pane=row.name, model=menu.model)
            return body, [*chunk(efforts, EFFORTS_PER_ROW), nav]
        models = [button(("✓ " if m == row.model else "") + label, "model", m) for m, label in row.models]
        rows = chunk(models, MODELS_PER_ROW)
        if row.efforts:
            on = "✓ " if menu.with_effort else ""
            rows.append([button(on + text(lang, "effort_button"), "effort-step")])
        body = text(lang, "pick_model", pane=row.name, agent=row.agent_key,
                    current=dict(row.models).get(row.model, row.model) or text(lang, "default"))
        if row.restarts:
            body += "\n" + text(lang, "restart_note")
        if not row.models:
            n = menu.panes.index(row) + 1
            body += "\n" + text(lang, "no_models", pane=row.name, agent=row.agent_key, n=n)
        return body, [*rows, nav]

    def _prune(self) -> None:
        cutoff = self._clock() - MENU_TTL_S
        for menu in [m for m in self._menus.values() if m.created < cutoff]:
            self.close(menu)
