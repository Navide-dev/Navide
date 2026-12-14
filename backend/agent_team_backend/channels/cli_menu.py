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

import re
import secrets
import time
from collections.abc import Callable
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

STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "title": "🔀 切換 CLI（目前：{current}）",
        "how": "回覆 {cmd} 加編號切換，例如 {cmd} 1。對話內容會交接給新的 CLI。",
        "group": "在群組裡只能查看；請在私訊中切換。",
        "unknown": "沒有這個選項。",
        "working": "正在切換到 {label}，交接整理好後新的 CLI 會接手…",
        "done": "已切換到 {label}，交接已交給新的 CLI。",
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
        "done": "Switched to {label}; the handoff went to the new CLI.",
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
        "done": "{label} に切り替えました。引き継ぎを新しい CLI に渡しました。",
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
        "done": "已切换到 {label}，交接已交给新的 CLI。",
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
        "done": "{label}(으)로 전환했습니다. 인계 내용을 새 CLI에 전달했습니다.",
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
        "done": "Se cambió a {label}; el traspaso se entregó a la nueva CLI.",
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
        "done": "Passé à {label} ; la passation a été remise à la nouvelle CLI.",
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
        "done": "Zu {label} gewechselt; die Übergabe ging an die neue CLI.",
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
        "done": "Trocado para {label}; a passagem foi entregue à nova CLI.",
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
        "done": "Переключено на {label}; передача отправлена новой CLI.",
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
        "done": "Đã đổi sang {label}; phần bàn giao đã được gửi cho CLI mới.",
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
