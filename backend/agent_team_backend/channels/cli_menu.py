"""``/cli``: switch the bound pane to another CLI in place, from a chat (0.2.55).

``/cli`` lists the CLIs the pane can move to: one button each and Cancel in a
direct chat whose platform has buttons, numbered lines elsewhere; ``/cli <n>`` or
``/cli <key>`` switches (direct chat only — a group chat sees the list).
The switch is pane_cli_switch's, the same as the pane menu's.

A button carries a random token and nothing else (``nv4:cli:<token>``); it counts
only from the chat it was sent to and from the person who opened the menu, and a
press closes the menu, so a button works once. OPEN_CALLBACK opens a menu as a
typed /cli does (the /account menu's link)."""

from __future__ import annotations

import asyncio
import re
import secrets
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from . import quick_menu
from .. import prompt_skills

OPEN_CALLBACK = "nv4:cli"
WORDS = {"/cli"}
CALLBACK_PREFIX = "nv4:cli:"
TOKEN_LENGTH = 10
MENU_TTL_S = 600.0
MAX_MENUS = 200
_CALLBACK_RE = re.compile(rf"^nv4:cli:([{quick_menu.TOKEN_ALPHABET}]{{{TOKEN_LENGTH}}})$")
#: Cancel under the notice that a switch still waits for its old CLI (SwitchWait).
STOP_PREFIX = "nv4:clistop:"
_STOP_RE = re.compile(rf"^nv4:clistop:([{quick_menu.TOKEN_ALPHABET}]{{{TOKEN_LENGTH}}})$")

STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "title": "🔀 切換 CLI（目前：{current}）",
        "how": "回覆 {cmd} 加編號切換，例如 {cmd} 1。對話內容會交接給新的 CLI。",
        "group": "在群組裡只能查看；請在私訊中切換。",
        "unknown": "沒有這個選項。",
        "working": "正在切換到 {label}，交接整理好後新的 CLI 會接手…",
        "writing": "⏳ 分格「{name}」還在等 {agent} 寫交接，寫好才會切換到 {label}。",
        "writing_stop": "要停止切換就按取消。",
        "done": "已切換到 {label}，交接已交給新的 CLI。",
        "handoff_waiting": "已切換到 {label}。交接還沒送進去，等它準備好會自動送。",
        "handoff_unverified": "已切換到 {label}，但不確定交接有沒有送到。可以問它剛才在做什麼來確認。",
        "stopped_screen": "⚠️ 分格「{name}」停在啟動畫面，還沒開始工作。請到電腦上的這個分格，照畫面選一個選項：",
        "stopped_private": "⚠️ 分格「{name}」換 CLI 後停在啟動畫面，還沒開始工作。請到電腦上的這個分格處理。",
        "slow_start": "⚠️ 分格「{name}」啟動了快 1 分鐘，還沒準備好，交接和排隊的訊息都還沒送進去。請再等一下，或換回原本的 CLI。",
        "handoff_queued": "已換成新的 CLI，但交接還沒有送進去。交接已排在最前面，等它能收訊息就會自動送。",
        "not_back": "沒有換回成功，原本的 {old} 沒有啟動。目前還是 {current}，交接已排在最前面，等它能收訊息就會自動送。",
        "not_back_unsure": "沒有換回成功，原本的 {old} 沒有啟動。目前還是 {current}。交接先前送過一次，不確定有沒有送到，可以問它剛才在做什麼來確認。",
        "restored": "切換沒有成功（{reason}），已接回原本的 {current}。",
        "refused": "沒辦法切換：{reason}",
        "open": "🔀 切換 CLI",
        "tap": "按一下切換，對話內容會交接給新的 CLI。",
        "cancel": "✖ 取消",
        "cancelled": "已取消切換 CLI。",
        "not_owner": "只有開這份選單的人能按。要切換請自己傳 {cmd}。",
        "expired": "這份選單已過期，或分格的 CLI 已經變了。請重傳 {cmd}。",
    },
    "en-US": {
        "title": "🔀 Switch CLI (now: {current})",
        "how": "Reply {cmd} with a number to switch, such as {cmd} 1. The conversation is handed over to the new CLI.",
        "group": "A group chat can only view this; switch in a direct chat.",
        "unknown": "There is no such option.",
        "working": "Switching to {label}; the new CLI takes over once the handoff is ready…",
        "writing": "⏳ Pane “{name}” is still waiting for {agent} to write its handoff; it switches to {label} once that is done.",
        "writing_stop": " To stop the switch, tap Cancel.",
        "done": "Switched to {label}; the handoff went to the new CLI.",
        "handoff_waiting": "Switched to {label}. The handoff has not gone in yet; it will be sent once the CLI is ready.",
        "handoff_unverified": "Switched to {label}, but the handoff may not have arrived. Ask it what it was working on to check.",
        "stopped_screen": "⚠️ Pane “{name}” is stopped on its start screen and has not started working. In that pane on your computer, choose one of the options shown:",
        "stopped_private": "⚠️ Pane “{name}” switched CLI and is stopped on its start screen; it has not started working. Continue in that pane on your computer.",
        "slow_start": "⚠️ Pane “{name}” has been starting for almost a minute and is not ready. The handoff and queued messages have not gone in yet. Wait a little longer, or switch back to the previous CLI.",
        "handoff_queued": "Switched to the new CLI, but the handoff has not gone in yet. It is first in line and will be sent automatically once the CLI can take messages.",
        "not_back": "Could not switch back: {old} did not start. The pane is still on {current}. The handoff is first in line and will be sent automatically once it can take messages.",
        "not_back_unsure": "Could not switch back: {old} did not start. The pane is still on {current}. The handoff was sent once already and may not have arrived. Ask it what it was working on to check.",
        "restored": "The switch did not go through ({reason}); back on {current}.",
        "refused": "Cannot switch: {reason}",
        "open": "🔀 Switch CLI",
        "tap": "Tap one to switch; the conversation is handed over to the new CLI.",
        "cancel": "✖ Cancel",
        "cancelled": "CLI switch cancelled.",
        "not_owner": "Only the person who opened this menu can use it. Send {cmd} to open your own.",
        "expired": "This menu expired or the pane's CLI changed. Send {cmd} again.",
    },
    "ja-JP": {
        "title": "🔀 CLI の切り替え（現在：{current}）",
        "how": "{cmd} に番号を付けて返信すると切り替わります（例：{cmd} 1）。会話は新しい CLI に引き継がれます。",
        "group": "グループでは表示のみです。切り替えは個別チャットで行ってください。",
        "unknown": "その選択肢はありません。",
        "working": "{label} に切り替えています。引き継ぎの準備ができると新しい CLI が引き継ぎます…",
        "writing": "⏳ ペイン「{name}」は {agent} が引き継ぎを書き終えるのを待っています。終わると {label} に切り替わります。",
        "writing_stop": "切り替えをやめるには「キャンセル」を押してください。",
        "done": "{label} に切り替えました。引き継ぎを新しい CLI に渡しました。",
        "handoff_waiting": "{label} に切り替えました。引き継ぎはまだ届いていません。準備ができると自動で送られます。",
        "handoff_unverified": "{label} に切り替えましたが、引き継ぎが届いたか確認できません。直前の作業を尋ねて確かめてください。",
        "stopped_screen": "⚠️ ペイン「{name}」は起動画面で止まっていて、まだ作業を始めていません。パソコンのこのペインで、表示されている選択肢から 1 つ選んでください：",
        "stopped_private": "⚠️ ペイン「{name}」は CLI の切り替え後、起動画面で止まっていて、まだ作業を始めていません。パソコンのこのペインで操作してください。",
        "slow_start": "⚠️ ペイン「{name}」は起動から 1 分近くたっても準備ができていません。引き継ぎと待機中のメッセージはまだ届いていません。もう少し待つか、元の CLI に戻してください。",
        "handoff_queued": "新しい CLI に切り替えましたが、引き継ぎはまだ届いていません。引き継ぎは先頭で待機していて、CLI がメッセージを受け取れるようになると自動で送られます。",
        "not_back": "元の CLI に戻せませんでした。{old} が起動しませんでした。現在も {current} のままです。引き継ぎは先頭で待機していて、メッセージを受け取れるようになると自動で送られます。",
        "not_back_unsure": "元の CLI に戻せませんでした。{old} が起動しませんでした。現在も {current} のままです。引き継ぎは一度送信済みですが、届いたか確認できません。直前の作業を尋ねて確かめてください。",
        "restored": "切り替えできませんでした（{reason}）。元の {current} に戻しました。",
        "refused": "切り替えできません：{reason}",
        "open": "🔀 CLI 切替",
        "tap": "タップで切り替えます。会話は新しい CLI に引き継がれます。",
        "cancel": "✖ キャンセル",
        "cancelled": "CLI の切り替えをキャンセルしました。",
        "not_owner": "このメニューを開いた人だけが押せます。自分で {cmd} を送ってください。",
        "expired": "このメニューは期限切れか、ペインの CLI が変わりました。{cmd} をもう一度送ってください。",
    },
    "zh-CN": {
        "title": "🔀 切换 CLI（当前：{current}）",
        "how": "回复 {cmd} 加编号切换，例如 {cmd} 1。对话内容会交接给新的 CLI。",
        "group": "群组里只能查看；请在私聊中切换。",
        "unknown": "没有这个选项。",
        "working": "正在切换到 {label}，交接整理好后新的 CLI 会接手…",
        "writing": "⏳ 分格“{name}”还在等 {agent} 写交接，写好才会切换到 {label}。",
        "writing_stop": "要停止切换就按取消。",
        "done": "已切换到 {label}，交接已交给新的 CLI。",
        "handoff_waiting": "已切换到 {label}。交接还没送进去，等它准备好会自动送。",
        "handoff_unverified": "已切换到 {label}，但不确定交接有没有送到。可以问它刚才在做什么来确认。",
        "stopped_screen": "⚠️ 分格“{name}”停在启动画面，还没开始工作。请到电脑上的这个分格，照画面选一个选项：",
        "stopped_private": "⚠️ 分格“{name}”切换 CLI 后停在启动画面，还没开始工作。请到电脑上的这个分格处理。",
        "slow_start": "⚠️ 分格“{name}”启动了快 1 分钟，还没准备好，交接和排队的消息都还没送进去。请再等一下，或换回原来的 CLI。",
        "handoff_queued": "已换成新的 CLI，但交接还没有送进去。交接已排在最前面，等它能收消息就会自动送。",
        "not_back": "没有换回成功，原来的 {old} 没有启动。目前还是 {current}，交接已排在最前面，等它能收消息就会自动送。",
        "not_back_unsure": "没有换回成功，原来的 {old} 没有启动。目前还是 {current}。交接之前送过一次，不确定有没有送到，可以问它刚才在做什么来确认。",
        "restored": "切换没有成功（{reason}），已接回原来的 {current}。",
        "refused": "无法切换：{reason}",
        "open": "🔀 切换 CLI",
        "tap": "点一下切换，对话内容会交接给新的 CLI。",
        "cancel": "✖ 取消",
        "cancelled": "已取消切换 CLI。",
        "not_owner": "只有打开这份菜单的人能按。要切换请自己发 {cmd}。",
        "expired": "这份菜单已过期，或分格的 CLI 已经变了。请重新发送 {cmd}。",
    },
    "ko-KR": {
        "title": "🔀 CLI 전환 (현재: {current})",
        "how": "{cmd} 뒤에 번호를 붙여 답장하면 전환됩니다(예: {cmd} 1). 대화 내용은 새 CLI에 인계됩니다.",
        "group": "그룹 채팅에서는 보기만 할 수 있습니다. 개인 채팅에서 전환하세요.",
        "unknown": "그런 항목이 없습니다.",
        "working": "{label}(으)로 전환 중입니다. 인계가 준비되면 새 CLI가 이어받습니다…",
        "writing": "⏳ pane ‘{name}’은(는) {agent}이(가) 인계 내용을 작성하기를 기다리고 있습니다. 다 쓰면 {label}(으)로 전환됩니다.",
        "writing_stop": " 전환을 멈추려면 취소를 누르세요.",
        "done": "{label}(으)로 전환했습니다. 인계 내용을 새 CLI에 전달했습니다.",
        "handoff_waiting": "{label}(으)로 전환했습니다. 인계 내용은 아직 전달되지 않았으며, CLI가 준비되면 자동으로 전달됩니다.",
        "handoff_unverified": "{label}(으)로 전환했지만 인계 내용이 전달되었는지 확실하지 않습니다. 방금 무엇을 하고 있었는지 물어 확인하세요.",
        "stopped_screen": "⚠️ pane ‘{name}’이(가) 시작 화면에서 멈춰 아직 작업을 시작하지 않았습니다. 컴퓨터의 해당 pane에서 표시된 항목 중 하나를 선택하세요:",
        "stopped_private": "⚠️ pane ‘{name}’이(가) CLI를 전환한 뒤 시작 화면에서 멈춰 아직 작업을 시작하지 않았습니다. 컴퓨터의 해당 pane에서 진행하세요.",
        "slow_start": "⚠️ pane ‘{name}’이(가) 시작한 지 1분이 다 되어 가지만 아직 준비되지 않았습니다. 인계 내용과 대기 중인 메시지는 아직 전달되지 않았습니다. 조금 더 기다리거나 원래 CLI로 되돌리세요.",
        "handoff_queued": "새 CLI로 전환했지만 인계 내용이 아직 전달되지 않았습니다. 인계 내용은 대기열 맨 앞에 있으며, CLI가 메시지를 받을 수 있게 되면 자동으로 전달됩니다.",
        "not_back": "되돌리지 못했습니다. 원래의 {old}이(가) 시작되지 않았습니다. 지금도 {current}이며, 인계 내용은 대기열 맨 앞에 있어 메시지를 받을 수 있게 되면 자동으로 전달됩니다.",
        "not_back_unsure": "되돌리지 못했습니다. 원래의 {old}이(가) 시작되지 않았습니다. 지금도 {current}입니다. 인계 내용은 이미 한 번 보냈지만 전달되었는지 확실하지 않습니다. 방금 무엇을 하고 있었는지 물어 확인하세요.",
        "restored": "전환하지 못했습니다({reason}). 원래의 {current}(으)로 돌아왔습니다.",
        "refused": "전환할 수 없습니다: {reason}",
        "open": "🔀 CLI 전환",
        "tap": "눌러서 전환하세요. 대화 내용은 새 CLI에 인계됩니다.",
        "cancel": "✖ 취소",
        "cancelled": "CLI 전환을 취소했어요.",
        "not_owner": "이 메뉴를 연 사람만 누를 수 있어요. 직접 {cmd}를 보내 주세요.",
        "expired": "메뉴가 만료되었거나 창의 CLI가 바뀌었어요. {cmd}를 다시 보내 주세요.",
    },
    "es-ES": {
        "title": "🔀 Cambiar de CLI (ahora: {current})",
        "how": "Responde {cmd} con un número para cambiar, por ejemplo {cmd} 1. La conversación pasa a la nueva CLI.",
        "group": "En un grupo solo se puede ver; cambia desde un chat privado.",
        "unknown": "Esa opción no existe.",
        "working": "Cambiando a {label}; la nueva CLI continúa en cuanto el traspaso esté listo…",
        "writing": "⏳ El pane “{name}” sigue esperando a que {agent} escriba el traspaso; cambiará a {label} en cuanto termine.",
        "writing_stop": " Para detener el cambio, pulsa Cancelar.",
        "done": "Se cambió a {label}; el traspaso se entregó a la nueva CLI.",
        "handoff_waiting": "Se cambió a {label}. El traspaso aún no ha llegado; se enviará en cuanto la CLI esté lista.",
        "handoff_unverified": "Se cambió a {label}, pero puede que el traspaso no haya llegado. Pregúntale en qué estaba trabajando para comprobarlo.",
        "stopped_screen": "⚠️ El pane «{name}» está detenido en su pantalla de inicio y aún no ha empezado a trabajar. En ese pane, en tu ordenador, elige una de las opciones que se muestran:",
        "stopped_private": "⚠️ El pane «{name}» cambió de CLI y está detenido en su pantalla de inicio; aún no ha empezado a trabajar. Continúa en ese pane, en tu ordenador.",
        "slow_start": "⚠️ El pane «{name}» lleva casi un minuto iniciándose y aún no está listo. El traspaso y los mensajes en cola todavía no han llegado. Espera un poco más o vuelve a la CLI anterior.",
        "handoff_queued": "Se cambió a la nueva CLI, pero el traspaso aún no ha llegado. Está el primero en la cola y se enviará automáticamente en cuanto la CLI pueda recibir mensajes.",
        "not_back": "No se pudo volver atrás: {old} no se inició. El pane sigue en {current}. El traspaso está el primero en la cola y se enviará automáticamente en cuanto pueda recibir mensajes.",
        "not_back_unsure": "No se pudo volver atrás: {old} no se inició. El pane sigue en {current}. El traspaso ya se envió una vez, pero puede que no haya llegado. Pregúntale en qué estaba trabajando para comprobarlo.",
        "restored": "No se pudo cambiar ({reason}); se volvió a {current}.",
        "refused": "No se puede cambiar: {reason}",
        "open": "🔀 Cambiar CLI",
        "tap": "Toca uno para cambiar; la conversación pasa a la nueva CLI.",
        "cancel": "✖ Cancelar",
        "cancelled": "Cambio de CLI cancelado.",
        "not_owner": "Solo quien abrió este menú puede usarlo. Envía {cmd} para abrir el tuyo.",
        "expired": "Este menú caducó o la CLI del panel cambió. Envía {cmd} de nuevo.",
    },
    "fr-FR": {
        "title": "🔀 Changer de CLI (actuelle : {current})",
        "how": "Répondez {cmd} suivi d'un numéro pour changer, par exemple {cmd} 1. La conversation est transmise à la nouvelle CLI.",
        "group": "Dans un groupe, la liste est en lecture seule ; changez dans une conversation privée.",
        "unknown": "Cette option n'existe pas.",
        "working": "Passage à {label} ; la nouvelle CLI prend le relais dès que la passation est prête…",
        "writing": "⏳ Le pane « {name} » attend encore que {agent} écrive sa passation ; il passera à {label} dès qu'elle sera prête.",
        "writing_stop": " Pour arrêter le changement, appuyez sur Annuler.",
        "done": "Passé à {label} ; la passation a été remise à la nouvelle CLI.",
        "handoff_waiting": "Passé à {label}. La passation n'est pas encore arrivée ; elle sera envoyée dès que la CLI sera prête.",
        "handoff_unverified": "Passé à {label}, mais la passation n'est peut-être pas arrivée. Demandez-lui sur quoi elle travaillait pour vérifier.",
        "stopped_screen": "⚠️ Le pane « {name} » est arrêté sur son écran de démarrage et n'a pas commencé à travailler. Dans ce pane, sur votre ordinateur, choisissez l'une des options affichées :",
        "stopped_private": "⚠️ Le pane « {name} » a changé de CLI et est arrêté sur son écran de démarrage ; il n'a pas commencé à travailler. Continuez dans ce pane, sur votre ordinateur.",
        "slow_start": "⚠️ Le pane « {name} » démarre depuis près d'une minute et n'est pas prêt. La passation et les messages en attente ne sont pas encore arrivés. Patientez encore un peu ou revenez à la CLI précédente.",
        "handoff_queued": "Passage à la nouvelle CLI effectué, mais la passation n'est pas encore arrivée. Elle est en tête de file et sera envoyée automatiquement dès que la CLI pourra recevoir des messages.",
        "not_back": "Impossible de revenir en arrière\u00a0: {old} n'a pas démarré. Le pane est toujours sur {current}. La passation est en tête de file et sera envoyée automatiquement dès qu'il pourra recevoir des messages.",
        "not_back_unsure": "Impossible de revenir en arrière\u00a0: {old} n'a pas démarré. Le pane est toujours sur {current}. La passation a déjà été envoyée une fois, mais n'est peut-être pas arrivée. Demandez-lui sur quoi elle travaillait pour vérifier.",
        "restored": "Le changement n'a pas abouti ({reason}) ; retour à {current}.",
        "refused": "Impossible de changer : {reason}",
        "open": "🔀 Changer de CLI",
        "tap": "Touchez-en un pour changer\u00a0; la conversation passe à la nouvelle CLI.",
        "cancel": "✖ Annuler",
        "cancelled": "Changement de CLI annulé.",
        "not_owner": "Seule la personne qui a ouvert ce menu peut s’en servir. Envoyez {cmd} pour ouvrir le vôtre.",
        "expired": "Ce menu a expiré ou la CLI du panneau a changé. Renvoyez {cmd}.",
    },
    "de-DE": {
        "title": "🔀 CLI wechseln (aktuell: {current})",
        "how": "Antworte mit {cmd} und einer Nummer, etwa {cmd} 1. Das Gespräch wird an die neue CLI übergeben.",
        "group": "In einer Gruppe nur zur Ansicht; wechsle in einem Direktchat.",
        "unknown": "Diese Option gibt es nicht.",
        "working": "Wechsel zu {label}; die neue CLI übernimmt, sobald die Übergabe bereit ist…",
        "writing": "⏳ Der Bereich „{name}“ wartet noch auf die Übergabe von {agent}; danach wechselt er zu {label}.",
        "writing_stop": " Tippe auf „Abbrechen“, um den Wechsel zu stoppen.",
        "done": "Zu {label} gewechselt; die Übergabe ging an die neue CLI.",
        "handoff_waiting": "Zu {label} gewechselt. Die Übergabe ist noch nicht angekommen; sie wird gesendet, sobald die CLI bereit ist.",
        "handoff_unverified": "Zu {label} gewechselt, aber die Übergabe ist möglicherweise nicht angekommen. Frage zur Kontrolle, woran sie gearbeitet hat.",
        "stopped_screen": "⚠️ Pane „{name}“ steht auf dem Startbildschirm und hat noch nicht mit der Arbeit begonnen. Wähle in diesem Pane auf deinem Computer eine der angezeigten Optionen:",
        "stopped_private": "⚠️ Pane „{name}“ hat die CLI gewechselt, steht auf dem Startbildschirm und hat noch nicht mit der Arbeit begonnen. Mach in diesem Pane auf deinem Computer weiter.",
        "slow_start": "⚠️ Pane „{name}“ startet seit fast einer Minute und ist noch nicht bereit. Die Übergabe und wartende Nachrichten sind noch nicht angekommen. Warte noch etwas oder wechsle zur vorherigen CLI zurück.",
        "handoff_queued": "Zur neuen CLI gewechselt, aber die Übergabe ist noch nicht angekommen. Sie steht ganz vorn in der Warteschlange und wird automatisch gesendet, sobald die CLI Nachrichten annehmen kann.",
        "not_back": "Zurückwechseln nicht möglich: {old} ist nicht gestartet. Das Pane läuft weiter mit {current}. Die Übergabe steht ganz vorn in der Warteschlange und wird automatisch gesendet, sobald es Nachrichten annehmen kann.",
        "not_back_unsure": "Zurückwechseln nicht möglich: {old} ist nicht gestartet. Das Pane läuft weiter mit {current}. Die Übergabe wurde schon einmal gesendet, ist aber möglicherweise nicht angekommen. Frage zur Kontrolle, woran sie gearbeitet hat.",
        "restored": "Der Wechsel hat nicht geklappt ({reason}); zurück bei {current}.",
        "refused": "Wechsel nicht möglich: {reason}",
        "open": "🔀 CLI wechseln",
        "tap": "Tippe eines an, um zu wechseln; das Gespräch geht an die neue CLI über.",
        "cancel": "✖ Abbrechen",
        "cancelled": "CLI-Wechsel abgebrochen.",
        "not_owner": "Nur wer dieses Menü geöffnet hat, kann es benutzen. Sende {cmd} für ein eigenes.",
        "expired": "Dieses Menü ist abgelaufen oder die CLI des Bereichs hat sich geändert. Sende {cmd} erneut.",
    },
    "pt-BR": {
        "title": "🔀 Trocar de CLI (atual: {current})",
        "how": "Responda {cmd} com um número para trocar, por exemplo {cmd} 1. A conversa é passada para a nova CLI.",
        "group": "Em um grupo só é possível ver; troque em uma conversa privada.",
        "unknown": "Essa opção não existe.",
        "working": "Trocando para {label}; a nova CLI assume assim que a passagem estiver pronta…",
        "writing": "⏳ O pane “{name}” ainda está aguardando {agent} escrever a passagem; ele troca para {label} assim que ela ficar pronta.",
        "writing_stop": " Para interromper a troca, toque em Cancelar.",
        "done": "Trocado para {label}; a passagem foi entregue à nova CLI.",
        "handoff_waiting": "Trocado para {label}. A passagem ainda não chegou; ela será enviada assim que a CLI estiver pronta.",
        "handoff_unverified": "Trocado para {label}, mas a passagem pode não ter chegado. Pergunte em que ela estava trabalhando para conferir.",
        "stopped_screen": "⚠️ O pane “{name}” está parado na tela inicial e ainda não começou a trabalhar. Nesse pane, no seu computador, escolha uma das opções exibidas:",
        "stopped_private": "⚠️ O pane “{name}” trocou de CLI e está parado na tela inicial; ainda não começou a trabalhar. Continue nesse pane, no seu computador.",
        "slow_start": "⚠️ O pane “{name}” está iniciando há quase um minuto e ainda não está pronto. A passagem e as mensagens na fila ainda não chegaram. Espere mais um pouco ou volte para a CLI anterior.",
        "handoff_queued": "Trocado para a nova CLI, mas a passagem ainda não chegou. Ela é a primeira da fila e será enviada automaticamente assim que a CLI puder receber mensagens.",
        "not_back": "Não foi possível voltar: {old} não iniciou. O pane continua em {current}. A passagem é a primeira da fila e será enviada automaticamente assim que ele puder receber mensagens.",
        "not_back_unsure": "Não foi possível voltar: {old} não iniciou. O pane continua em {current}. A passagem já foi enviada uma vez, mas pode não ter chegado. Pergunte em que ela estava trabalhando para conferir.",
        "restored": "A troca não deu certo ({reason}); de volta ao {current}.",
        "refused": "Não é possível trocar: {reason}",
        "open": "🔀 Trocar CLI",
        "tap": "Toque em um para trocar; a conversa passa para a nova CLI.",
        "cancel": "✖ Cancelar",
        "cancelled": "Troca de CLI cancelada.",
        "not_owner": "Só quem abriu este menu pode usá-lo. Envie {cmd} para abrir o seu.",
        "expired": "Este menu expirou ou a CLI do painel mudou. Envie {cmd} de novo.",
    },
    "ru-RU": {
        "title": "🔀 Сменить CLI (сейчас: {current})",
        "how": "Ответьте {cmd} с номером, например {cmd} 1. Разговор будет передан новой CLI.",
        "group": "В группе список только для просмотра; переключайтесь в личном чате.",
        "unknown": "Такого варианта нет.",
        "working": "Переключение на {label}; новая CLI продолжит, как только передача будет готова…",
        "writing": "⏳ Панель «{name}» ждёт, пока {agent} напишет передачу; после этого она переключится на {label}.",
        "writing_stop": " Чтобы остановить переключение, нажмите «Отмена».",
        "done": "Переключено на {label}; передача отправлена новой CLI.",
        "handoff_waiting": "Переключено на {label}. Передача ещё не получена; она будет отправлена, как только CLI будет готова.",
        "handoff_unverified": "Переключено на {label}, но передача могла не дойти. Чтобы проверить, спросите, над чем шла работа.",
        "stopped_screen": "⚠️ Панель «{name}» остановилась на стартовом экране и ещё не начала работу. Выберите один из показанных вариантов в этой панели на компьютере:",
        "stopped_private": "⚠️ Панель «{name}» сменила CLI и остановилась на стартовом экране; она ещё не начала работу. Продолжите в этой панели на компьютере.",
        "slow_start": "⚠️ Панель «{name}» запускается уже почти минуту и ещё не готова. Передача и сообщения в очереди ещё не получены. Подождите ещё немного или вернитесь к прежней CLI.",
        "handoff_queued": "Переключено на новую CLI, но передача ещё не получена. Она первая в очереди и будет отправлена автоматически, как только CLI сможет принимать сообщения.",
        "not_back": "Вернуться не удалось: {old} не запустилась. Панель по-прежнему работает на {current}. Передача первая в очереди и будет отправлена автоматически, как только панель сможет принимать сообщения.",
        "not_back_unsure": "Вернуться не удалось: {old} не запустилась. Панель по-прежнему работает на {current}. Передача уже была отправлена один раз, но могла не дойти. Чтобы проверить, спросите, над чем шла работа.",
        "restored": "Переключиться не удалось ({reason}); снова работает {current}.",
        "refused": "Нельзя переключить: {reason}",
        "open": "🔀 Сменить CLI",
        "tap": "Нажмите, чтобы переключить; разговор перейдёт к новому CLI.",
        "cancel": "✖ Отмена",
        "cancelled": "Смена CLI отменена.",
        "not_owner": "Пользоваться меню может только тот, кто его открыл. Отправьте {cmd}, чтобы открыть своё.",
        "expired": "Меню устарело или CLI панели сменился. Отправьте {cmd} ещё раз.",
    },
    "vi-VN": {
        "title": "🔀 Đổi CLI (hiện tại: {current})",
        "how": "Trả lời {cmd} kèm số để đổi, ví dụ {cmd} 1. Cuộc trò chuyện sẽ được bàn giao cho CLI mới.",
        "group": "Trong nhóm chỉ xem được; hãy đổi trong trò chuyện riêng.",
        "unknown": "Không có lựa chọn này.",
        "working": "Đang đổi sang {label}; CLI mới sẽ tiếp quản khi phần bàn giao sẵn sàng…",
        "writing": "⏳ Pane “{name}” vẫn đang đợi {agent} viết phần bàn giao; viết xong sẽ đổi sang {label}.",
        "writing_stop": " Để dừng việc đổi, hãy bấm Hủy.",
        "done": "Đã đổi sang {label}; phần bàn giao đã được gửi cho CLI mới.",
        "handoff_waiting": "Đã đổi sang {label}. Phần bàn giao chưa được gửi vào; nó sẽ tự động được gửi khi CLI sẵn sàng.",
        "handoff_unverified": "Đã đổi sang {label}, nhưng không chắc phần bàn giao đã đến nơi. Hãy hỏi nó vừa làm gì để kiểm tra.",
        "stopped_screen": "⚠️ Pane “{name}” đang dừng ở màn hình khởi động và chưa bắt đầu làm việc. Hãy chọn một trong các mục hiển thị tại pane đó trên máy tính:",
        "stopped_private": "⚠️ Pane “{name}” đã đổi CLI và đang dừng ở màn hình khởi động, chưa bắt đầu làm việc. Hãy tiếp tục tại pane đó trên máy tính.",
        "slow_start": "⚠️ Pane “{name}” đã khởi động gần một phút mà vẫn chưa sẵn sàng. Phần bàn giao và các tin nhắn đang chờ vẫn chưa được gửi vào. Hãy đợi thêm một chút hoặc đổi về CLI trước đó.",
        "handoff_queued": "Đã đổi sang CLI mới nhưng phần bàn giao chưa được gửi vào. Phần bàn giao đang ở đầu hàng đợi và sẽ tự động được gửi khi CLI có thể nhận tin nhắn.",
        "not_back": "Không đổi lại được: {old} không khởi động. Pane vẫn đang dùng {current}. Phần bàn giao đang ở đầu hàng đợi và sẽ tự động được gửi khi pane có thể nhận tin nhắn.",
        "not_back_unsure": "Không đổi lại được: {old} không khởi động. Pane vẫn đang dùng {current}. Phần bàn giao đã được gửi một lần nhưng không chắc đã đến nơi. Hãy hỏi nó vừa làm gì để kiểm tra.",
        "restored": "Không đổi được ({reason}); đã quay lại {current}.",
        "refused": "Không thể đổi: {reason}",
        "open": "🔀 Đổi CLI",
        "tap": "Bấm để đổi; cuộc trò chuyện được bàn giao cho CLI mới.",
        "cancel": "✖ Hủy",
        "cancelled": "Đã hủy đổi CLI.",
        "not_owner": "Chỉ người mở menu này mới bấm được. Hãy gửi {cmd} để mở menu của bạn.",
        "expired": "Menu đã hết hạn hoặc CLI của pane đã đổi. Hãy gửi lại {cmd}.",
    },
}

#: Why a switch did not happen, by language: short user-facing text for an
#: error_code (see reason()). The raw error stays in the MCP answer.
REASONS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "busy": "分格還在忙，稍後再試",
        "still-writing": "{agent} 還沒寫完交接，稍後再試",
        "spawn-failed": "新的 CLI 沒有啟動",
        "not-installed": "這台電腦沒有安裝這個 CLI",
        "same-cli": "分格已經在用這個 CLI",
        "unknown-account": "找不到這個帳號",
        "in-progress": "這個分格正在切換",
        "not-open": "分格還沒開啟",
        "locked": "分格正在重建，稍後再試",
        "unsupported": "這種分格不能切換 CLI",
        "gone": "分格已經關閉",
        "unknown-cli": "沒有這個 CLI",
        "kickoff-failed": "已換成新的 CLI，但交接沒有送進去",
        "generic": "切換沒有完成",
    },
    "zh-CN": {
        "busy": "分格还在忙，稍后再试",
        "still-writing": "{agent} 还没写完交接，稍后再试",
        "spawn-failed": "新的 CLI 没有启动",
        "not-installed": "这台电脑没有安装这个 CLI",
        "same-cli": "分格已经在用这个 CLI",
        "unknown-account": "找不到这个账号",
        "in-progress": "这个分格正在切换",
        "not-open": "分格还没打开",
        "locked": "分格正在重建，稍后再试",
        "unsupported": "这种分格不能切换 CLI",
        "gone": "分格已经关闭",
        "unknown-cli": "没有这个 CLI",
        "kickoff-failed": "已换成新的 CLI，但交接没有送进去",
        "generic": "切换没有完成",
    },
    "en-US": {
        "busy": "the pane is busy; try again shortly",
        "still-writing": "{agent} has not finished its handoff; try again shortly",
        "spawn-failed": "the new CLI did not start",
        "not-installed": "this CLI is not installed on this computer",
        "same-cli": "the pane already uses this CLI",
        "unknown-account": "account not found",
        "in-progress": "this pane is already switching",
        "not-open": "the pane is not open yet",
        "locked": "the pane is being rebuilt; try again shortly",
        "unsupported": "this kind of pane cannot switch CLI",
        "gone": "the pane is closed",
        "unknown-cli": "no such CLI",
        "kickoff-failed": "switched to the new CLI, but the handoff did not go in",
        "generic": "the switch did not finish",
    },
    "ja-JP": {
        "busy": "ペインが作業中です。しばらくしてからもう一度お試しください",
        "still-writing": "{agent} がまだ引き継ぎを書き終えていません。しばらくしてからもう一度お試しください",
        "spawn-failed": "新しい CLI が起動しませんでした",
        "not-installed": "このコンピューターにこの CLI がインストールされていません",
        "same-cli": "ペインはすでにこの CLI を使っています",
        "unknown-account": "アカウントが見つかりません",
        "in-progress": "このペインは切り替え中です",
        "not-open": "ペインがまだ開いていません",
        "locked": "ペインを再構築中です。しばらくしてからお試しください",
        "unsupported": "この種類のペインは CLI を切り替えられません",
        "gone": "ペインは閉じられています",
        "unknown-cli": "その CLI はありません",
        "kickoff-failed": "新しい CLI に切り替えましたが、引き継ぎが届いていません",
        "generic": "切り替えが完了しませんでした",
    },
    "ko-KR": {
        "busy": "pane이 작업 중입니다. 잠시 후 다시 시도하세요",
        "still-writing": "{agent}이(가) 아직 인계 내용을 다 쓰지 못했어요. 잠시 후 다시 시도하세요",
        "spawn-failed": "새 CLI가 시작되지 않았습니다",
        "not-installed": "이 컴퓨터에 이 CLI가 설치되어 있지 않습니다",
        "same-cli": "pane이 이미 이 CLI를 쓰고 있습니다",
        "unknown-account": "계정을 찾을 수 없습니다",
        "in-progress": "이 pane은 전환 중입니다",
        "not-open": "pane이 아직 열리지 않았습니다",
        "locked": "pane을 다시 만드는 중입니다. 잠시 후 다시 시도하세요",
        "unsupported": "이 종류의 pane은 CLI를 전환할 수 없습니다",
        "gone": "pane이 닫혔습니다",
        "unknown-cli": "그런 CLI는 없습니다",
        "kickoff-failed": "새 CLI로 전환했지만 인계 내용이 전달되지 않았습니다",
        "generic": "전환이 끝나지 않았습니다",
    },
    "es-ES": {
        "busy": "el pane está ocupado; inténtalo de nuevo en un momento",
        "still-writing": "{agent} aún no ha terminado el traspaso; inténtalo de nuevo en un momento",
        "spawn-failed": "el nuevo CLI no se inició",
        "not-installed": "este CLI no está instalado en este equipo",
        "same-cli": "el pane ya usa este CLI",
        "unknown-account": "no se encontró la cuenta",
        "in-progress": "este pane ya se está cambiando",
        "not-open": "el pane aún no está abierto",
        "locked": "el pane se está reconstruyendo; inténtalo en un momento",
        "unsupported": "este tipo de pane no puede cambiar de CLI",
        "gone": "el pane está cerrado",
        "unknown-cli": "ese CLI no existe",
        "kickoff-failed": "se cambió al nuevo CLI, pero el traspaso no llegó",
        "generic": "el cambio no terminó",
    },
    "fr-FR": {
        "busy": "le pane est occupé ; réessayez dans un instant",
        "still-writing": "{agent} n'a pas fini sa passation ; réessayez dans un instant",
        "spawn-failed": "le nouveau CLI n'a pas démarré",
        "not-installed": "ce CLI n'est pas installé sur cet ordinateur",
        "same-cli": "le pane utilise déjà ce CLI",
        "unknown-account": "compte introuvable",
        "in-progress": "ce pane est déjà en cours de changement",
        "not-open": "le pane n'est pas encore ouvert",
        "locked": "le pane est en cours de reconstruction ; réessayez dans un instant",
        "unsupported": "ce type de pane ne peut pas changer de CLI",
        "gone": "le pane est fermé",
        "unknown-cli": "ce CLI n'existe pas",
        "kickoff-failed": "passage au nouveau CLI effectué, mais le relais n'est pas arrivé",
        "generic": "le changement n'a pas abouti",
    },
    "pt-BR": {
        "busy": "o pane está ocupado; tente de novo daqui a pouco",
        "still-writing": "{agent} ainda não terminou a passagem; tente de novo daqui a pouco",
        "spawn-failed": "o novo CLI não iniciou",
        "not-installed": "este CLI não está instalado neste computador",
        "same-cli": "o pane já usa este CLI",
        "unknown-account": "conta não encontrada",
        "in-progress": "este pane já está sendo trocado",
        "not-open": "o pane ainda não está aberto",
        "locked": "o pane está sendo reconstruído; tente daqui a pouco",
        "unsupported": "este tipo de pane não pode trocar de CLI",
        "gone": "o pane está fechado",
        "unknown-cli": "esse CLI não existe",
        "kickoff-failed": "trocou para o novo CLI, mas a passagem não chegou",
        "generic": "a troca não terminou",
    },
    "de-DE": {
        "busy": "der Bereich ist beschäftigt; gleich noch einmal versuchen",
        "still-writing": "{agent} ist mit der Übergabe noch nicht fertig; gleich noch einmal versuchen",
        "spawn-failed": "das neue CLI ist nicht gestartet",
        "not-installed": "dieses CLI ist auf diesem Computer nicht installiert",
        "same-cli": "der Bereich nutzt dieses CLI bereits",
        "unknown-account": "Konto nicht gefunden",
        "in-progress": "dieser Bereich wird bereits gewechselt",
        "not-open": "der Bereich ist noch nicht geöffnet",
        "locked": "der Bereich wird neu aufgebaut; gleich noch einmal versuchen",
        "unsupported": "diese Art Bereich kann das CLI nicht wechseln",
        "gone": "der Bereich ist geschlossen",
        "unknown-cli": "dieses CLI gibt es nicht",
        "kickoff-failed": "zum neuen CLI gewechselt, aber die Übergabe ist nicht angekommen",
        "generic": "der Wechsel wurde nicht abgeschlossen",
    },
    "ru-RU": {
        "busy": "панель занята, попробуйте чуть позже",
        "still-writing": "{agent} ещё не закончил передачу, попробуйте чуть позже",
        "spawn-failed": "новый CLI не запустился",
        "not-installed": "этот CLI не установлен на этом компьютере",
        "same-cli": "панель уже использует этот CLI",
        "unknown-account": "аккаунт не найден",
        "in-progress": "эта панель уже переключается",
        "not-open": "панель ещё не открыта",
        "locked": "панель пересоздаётся, попробуйте чуть позже",
        "unsupported": "панель такого типа не может сменить CLI",
        "gone": "панель закрыта",
        "unknown-cli": "такого CLI нет",
        "kickoff-failed": "переключено на новый CLI, но передача не дошла",
        "generic": "переключение не завершилось",
    },
    "vi-VN": {
        "busy": "pane đang bận, hãy thử lại sau ít phút",
        "still-writing": "{agent} chưa viết xong phần bàn giao, hãy thử lại sau ít phút",
        "spawn-failed": "CLI mới không khởi động",
        "not-installed": "máy này chưa cài CLI này",
        "same-cli": "pane đã dùng CLI này rồi",
        "unknown-account": "không tìm thấy tài khoản",
        "in-progress": "pane này đang được đổi",
        "not-open": "pane chưa được mở",
        "locked": "pane đang được dựng lại, hãy thử lại sau ít phút",
        "unsupported": "loại pane này không đổi CLI được",
        "gone": "pane đã đóng",
        "unknown-cli": "không có CLI này",
        "kickoff-failed": "đã đổi sang CLI mới nhưng phần bàn giao chưa được gửi vào",
        "generic": "việc đổi chưa hoàn tất",
    },
}

_REASON_OF_CODE = {
    "pane-busy": "busy",
    "still-writing": "still-writing",
    "switch-spawn-failed": "spawn-failed",
    "cli-not-installed": "not-installed",
    "same-cli": "same-cli",
    "unknown-account": "unknown-account",
    "switch-in-progress": "in-progress",
    "pane-not-open": "not-open",
    "switch-locked": "locked",
    "not-agent-pane": "unsupported",
    "remote-unsupported": "unsupported",
    "acp-unsupported": "unsupported",
    "login-pane-input-refused": "unsupported",
    "switch-missing-pane": "gone",
    "pane-gone": "gone",
    "unknown-cli": "unknown-cli",
    "kickoff-failed": "kickoff-failed",
}


def reason(lang: str, code: str) -> str:
    """The short text for a switch refusal's error_code; never the raw error."""
    table = REASONS.get(lang) or REASONS[prompt_skills.DEFAULT_LANGUAGE]
    return table[_REASON_OF_CODE.get(str(code or ""), "generic")]


def outcome(lang: str, result: dict[str, Any], label: str, current: str) -> str:
    """What a switch to ``label`` from ``current`` came to, in words (pane_cli_switch's answer)."""
    if result.get("resumed"):
        # Off a CLI that had not taken the handoff: the old one is back.
        return text(lang, "restored", reason=reason(lang, ""), current=label)
    if result.get("ok"):
        status = str(result.get("kickoff_status") or "")
        if status == "failed":
            return text(lang, "handoff_queued")
        return text(lang, {"waiting": "handoff_waiting", "with-role": "handoff_waiting",
                           "unverified": "handoff_unverified"}.get(status, "done"), label=label)
    if result.get("not_back"):
        # Still on the CLI it was moved to; asked for, that is the one it was on.
        old, now = (label, current) if result["not_back"] == "asked" else (current, label)
        return text(lang, "not_back_unsure" if result.get("handoff_unsure") else "not_back", old=old, current=now)
    why = (reason(lang, "still-writing").format(agent=current) if result.get("still_writing")
           else reason(lang, str(result.get("error_code") or "")))
    return text(lang, "restored" if result.get("restored") else "refused", reason=why, current=current)


def text(lang: str, key: str, **kw: Any) -> str:
    table = STRINGS.get(lang) or STRINGS[prompt_skills.DEFAULT_LANGUAGE]
    template = table.get(key) or STRINGS[prompt_skills.DEFAULT_LANGUAGE][key]
    if "{cmd}" in template:
        kw.setdefault("cmd", "/cli")
    return template.format(**kw) if kw else template


def parse_command(body: str, words: set[str] = WORDS) -> str | None:
    """``/cli [choice]`` (``body`` already stripped of an @mention): the choice ("" to
    list), or None when it is not /cli. ``words`` may add the bare word (Mattermost)."""
    parts = (body or "").strip().split()
    if not parts:
        return None
    head = parts[0].lower()
    if "@" in head:
        head = head.split("@", 1)[0]
    if head not in words or len(parts) > 2:
        return None
    choice = parts[1] if len(parts) == 2 else ""
    # Bare, only "cli" or "cli <n>": "cli broken" is still a message for the pane.
    return None if head not in WORDS and choice and not choice.isdigit() else choice


def choices(labels: dict[str, str], current: str) -> list[tuple[str, str]]:
    """(key, label) of the CLIs a pane on ``current`` can move to, in label order."""
    return sorted(((k, v) for k, v in labels.items() if k != current), key=lambda kv: kv[1].lower())


def pick(rows: list[tuple[str, str]], choice: str) -> tuple[str, str] | None:
    """The row ``choice`` names: a 1-based number or a CLI key."""
    if choice.isdigit():
        n = int(choice)
        return rows[n - 1] if 1 <= n <= len(rows) else None
    return next((r for r in rows if r[0] == choice.lower()), None)


def body(lang: str, current: str, rows: list[tuple[str, str]], *, group: bool, cmd: str = "/cli") -> str:
    lines = [text(lang, "title", current=current)]
    lines += [f"{i}. {label}" for i, (_k, label) in enumerate(rows, 1)]
    lines.append(text(lang, "group") if group else text(lang, "how", cmd=cmd))
    return "\n".join(lines)


def parse_stop(data: str) -> str:
    """The token of a Cancel button under "still waiting for the handoff", or ""."""
    m = _STOP_RE.match(data or "")
    return m.group(1) if m else ""


def parse_callback(data: str) -> str | None:
    """The token of a /cli menu button, or None (OPEN_CALLBACK is not a token)."""
    m = _CALLBACK_RE.match(data or "")
    return m.group(1) if m else None


@dataclass
class Menu:
    id: str
    location_key: str
    sender_id: str
    lang: str
    pane_id: str
    current: str  # the label of the CLI the pane ran on when the menu opened
    rows: list[tuple[str, str]]  # (key, label) of the CLIs it offers
    created: float
    message_id: str = ""
    tokens: list[str] = field(default_factory=list)


@dataclass
class Told:
    """One chat's "still waiting for the handoff" message."""

    loc: Any
    message_id: str  # "" where it has no Cancel button: what comes of it is a message of its own
    shown: str


@dataclass
class SwitchWait:
    """A switch that waits for its old CLI's handoff, once its chats were told."""

    run: str  # the switch's own id
    pane_id: str
    current: str  # labels of the CLI it leaves and the one it goes to
    label: str
    from_chat: str = ""  # location key of the chat that asked for it: that one is answered itself
    lang: str = ""
    state: str = "writing"  # -> cancelled | switching | over
    say: str = ""  # what the messages say now that it is no longer "writing"
    told: list[Told] = field(default_factory=list)
    sent: asyncio.Event = field(default_factory=asyncio.Event)  # every chat was tried
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    token: str = field(default_factory=lambda: "".join(
        secrets.choice(quick_menu.TOKEN_ALPHABET) for _ in range(TOKEN_LENGTH)))


@dataclass
class Asked:
    """A switch a chat asks for, and the wait its chats were told of, if any."""

    loc_key: str
    wait: SwitchWait | None = None


#: The chat the running switch was asked for in; nothing for one asked for elsewhere.
ASKED: ContextVar[Asked | None] = ContextVar("cli_switch_asked", default=None)


class CliMenus:
    """The open /cli button menus and the tokens of their live buttons."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._menus: dict[str, Menu] = {}
        self._tokens: dict[str, tuple[str, str]] = {}  # token -> (menu id, CLI key | "" for cancel)

    def create(self, *, location_key: str, sender_id: str, lang: str, pane_id: str, current: str,
               rows: list[tuple[str, str]]) -> Menu:
        self._prune()
        while len(self._menus) >= MAX_MENUS:
            self.close(next(iter(self._menus.values())))
        menu = Menu(id=secrets.token_hex(6), location_key=location_key, sender_id=sender_id, lang=lang,
                    pane_id=pane_id, current=current, rows=rows, created=self._clock())
        self._menus[menu.id] = menu
        return menu

    def render(self, menu: Menu) -> tuple[str, list[list[tuple[str, str]]]]:
        """The menu's text and one button per CLI plus Cancel, on fresh tokens."""
        self.freeze(menu)
        rows = [[self._button(menu, label, key)] for key, label in menu.rows]
        body = "\n".join([text(menu.lang, "title", current=menu.current), text(menu.lang, "tap")])
        return body, [*rows, [self._button(menu, text(menu.lang, "cancel"), "")]]

    def press(self, token: str, location_key: str, sender_id: str) -> tuple[tuple[Menu, str] | None, str]:
        """((menu, CLI key or "" for cancel), "") for a live button pressed by the menu's
        owner in its own chat, else (None, "expired" | "not_owner")."""
        self._prune()
        hit = self._tokens.get(token)
        menu = self._menus.get(hit[0]) if hit else None
        if hit is None or menu is None or menu.location_key != location_key:
            return None, "expired"
        if menu.sender_id != sender_id:
            return None, "not_owner"
        return (menu, hit[1]), ""

    def freeze(self, menu: Menu) -> None:
        for t in menu.tokens:
            self._tokens.pop(t, None)
        menu.tokens = []

    def close(self, menu: Menu) -> None:
        self.freeze(menu)
        self._menus.pop(menu.id, None)

    def _button(self, menu: Menu, label: str, value: str) -> tuple[str, str]:
        token = "".join(secrets.choice(quick_menu.TOKEN_ALPHABET) for _ in range(TOKEN_LENGTH))
        self._tokens[token] = (menu.id, value)
        menu.tokens.append(token)
        return label, f"{CALLBACK_PREFIX}{token}"

    def _prune(self) -> None:
        cutoff = self._clock() - MENU_TTL_S
        for menu in [m for m in self._menus.values() if m.created < cutoff]:
            self.close(menu)
