"""Two-way pane mirroring: what a bound chat sees of its pane and the pane's children.

A bound chat is a remote console for one pane. This module owns everything that
is specific to mirroring so ``manager.py`` only carries small hooks:

* pure helpers: verbosity levels, source labels, result/tree formatting, command
  and ``@child`` parsing, the echo guard that keeps a chat's own messages from
  coming back as "local prompts";
* ``Outbox``: one paced, merging sender per location (platform rate limits);
* ``Mirror``: routing (which chat, which prefix), lineage sync (child topics),
  local-prompt / delegation / awaiting mirroring, ``/status`` and ``/stop <name>``.

Lineage comes from the ``agent_messaging`` registry (``spawned_by`` is mirrored
there by every window), so it is event-driven: registry listeners schedule a
sync, nothing polls.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import io
import logging
import re
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from .. import pane_cli_switch
from ..db_executor import run_in_db_thread
from . import outgoing, redact
from .base import ChannelSendError, Location
from .registry import PLATFORMS, is_plugin_platform
from .store import DEFAULT_VERBOSITY, VERBOSITIES, Binding
from .text import chunk_for

if TYPE_CHECKING:
    from .manager import ChannelManager

log = logging.getLogger(__name__)

# A turn typed at the computer; shown as chat_text "src_local" in the Navide language.
SRC_LOCAL = "🖥 本機"
ENVELOPE_PREFIX = "[Navide MSG]"
#: A local prompt longer than this goes to the chat as its head plus the whole text as a
#: .txt file (where the platform takes files); elsewhere it is cut here.
LOCAL_PROMPT_MAX = 16000
PROMPT_HEAD_CHARS = 1500
#: The .txt carries at most this much (log_readers.base.MIRROR_PROMPT_MAX_CHARS feeds it).
PROMPT_FILE_MAX_BYTES = 1_000_000
OWNER_MAP_MAX = 500
ECHO_TTL_S = 300.0
ECHO_MARKER_CHARS = 40
ROW_SEEN_MAX = 2000
DELEGATION_DEDUP_S = 60.0
TOPIC_GRACE_S = 5.0  # a re-keyed (rebuilt/detached) pane re-registers within this
NO_TOPIC_RETRY_S = 30 * 60.0  # a chat that is not a forum may turn topics on later
DEFAULT_RATE_PER_MIN = 60
DEFAULT_BURST = 5

MSG_CHILD_GONE = "🔌 子分格「{child}」已關閉。"
# A pasted image's marker in the prompt text ("[Image #5]"), Claude Code's and Codex's alike.
_IMAGE_MARKER = re.compile(r"\[Image #\d+\][ \t]*")

STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "child_opened": "🤖 {parent} 開了子分格「{child}」",
        "no_topics": "💡 這個群組沒有開啟「主題」功能，子分格的訊息會以「↳ 色塊 名稱」標在這裡。"
                     "到群組設定開啟「主題」（Topics）後，之後開的子分格會各有一個話題。",
        "child_topic": "🔗 這個話題連接子分格「{child}」（{parent} 開的），在這裡傳的訊息會送進該分格；傳 stop 可以中斷。",
        "no_child": "⚠️ 找不到子分格「{name}」",
        "src_local": "🖥 本機",
        "done": "✅ 完成 · {source}",
        "stopped": "⏹ 已送出中斷（{name}）",
        "child_closed": "🔌 ↳ {child} 已關閉，話題已釋放",
        "routed": "✔ 已轉給 {child}",
        "prompt_cut": "…\n（完整內容在附件）",
        "prompt_truncated": "…\n（已截斷）",
        "local_notice": "🖥 本機下了新指令",
        "you": "🖥 你：{text}",
        "images": "🖼 圖片 ×{n}",
        "status_running": "🔄 執行中",
        "status_awaiting": "⚠️ 等確認",
        "status_idle": "💤 閒置",
        "status_ended": "⏹ 已結束",
        "status_error": "❗ 錯誤",
        "chat_sender": "聊天室",
    },
    "en-US": {
        "child_opened": "🤖 {parent} opened a child pane \"{child}\"",
        "no_topics": "💡 Topics are off in this group, so child panes' messages are marked here with \"↳ colour name\". "
                     "Turn on Topics in the group settings and each child pane opened after that gets its own topic.",
        "child_topic": "🔗 This topic is linked to the child pane \"{child}\" (opened by {parent}); what you send here goes into that pane. Send stop to interrupt it.",
        "no_child": "⚠️ No child pane named \"{name}\"",
        "src_local": "🖥 Computer",
        "done": "✅ Done · {source}",
        "stopped": "⏹ Interrupt sent ({name})",
        "child_closed": "🔌 ↳ {child} closed; its topic is released",
        "routed": "✔ Forwarded to {child}",
        "prompt_cut": "…\n(Full text attached)",
        "prompt_truncated": "…\n(Cut short)",
        "local_notice": "🖥 A new prompt was typed at the computer",
        "you": "🖥 You: {text}",
        "images": "🖼 Images ×{n}",
        "status_running": "🔄 Running",
        "status_awaiting": "⚠️ Awaiting confirmation",
        "status_idle": "💤 Idle",
        "status_ended": "⏹ Ended",
        "status_error": "❗ Error",
        "chat_sender": "chat",
    },
    "ja-JP": {
        "child_opened": "🤖 {parent} が子ペイン「{child}」を開きました",
        "no_topics": "💡 このグループは「トピック」機能がオフなので、子ペインのメッセージはここに「↳ 色 名前」付きで表示されます。"
                     "グループ設定で「トピック」（Topics）をオンにすると、その後に開く子ペインにはそれぞれトピックができます。",
        "child_topic": "🔗 このトピックは子ペイン「{child}」（{parent} が開いたもの）につながっています。ここで送ったメッセージはそのペインに届きます。stop を送ると中断できます。",
        "no_child": "⚠️ 子ペイン「{name}」が見つかりません",
        "src_local": "🖥 コンピューター",
        "done": "✅ 完了 · {source}",
        "stopped": "⏹ 中断を送りました（{name}）",
        "child_closed": "🔌 ↳ {child} が閉じられ、トピックを解放しました",
        "routed": "✔ {child} に転送しました",
        "prompt_cut": "…\n（全文は添付ファイルにあります）",
        "prompt_truncated": "…\n（途中で省略しました）",
        "local_notice": "🖥 コンピューターで新しい指示が入力されました",
        "you": "🖥 あなた：{text}",
        "images": "🖼 画像 ×{n}",
        "status_running": "🔄 実行中",
        "status_awaiting": "⚠️ 確認待ち",
        "status_idle": "💤 待機中",
        "status_ended": "⏹ 終了",
        "status_error": "❗ エラー",
        "chat_sender": "チャット",
    },
    "zh-CN": {
        "child_opened": "🤖 {parent} 开了子分格“{child}”",
        "no_topics": "💡 这个群组没有开启“话题”功能，子分格的消息会以“↳ 色块 名称”标在这里。"
                     "到群组设置开启“话题”（Topics）后，之后开的子分格会各有一个话题。",
        "child_topic": "🔗 这个话题连接子分格“{child}”（{parent} 开的），在这里发的消息会送进该分格；发送 stop 可以中断。",
        "no_child": "⚠️ 找不到子分格“{name}”",
        "src_local": "🖥 本机",
        "done": "✅ 完成 · {source}",
        "stopped": "⏹ 已发送中断（{name}）",
        "child_closed": "🔌 ↳ {child} 已关闭，话题已释放",
        "routed": "✔ 已转给 {child}",
        "prompt_cut": "…\n（完整内容在附件）",
        "prompt_truncated": "…\n（已截断）",
        "local_notice": "🖥 本机下了新指令",
        "you": "🖥 你：{text}",
        "images": "🖼 图片 ×{n}",
        "status_running": "🔄 运行中",
        "status_awaiting": "⚠️ 等确认",
        "status_idle": "💤 空闲",
        "status_ended": "⏹ 已结束",
        "status_error": "❗ 错误",
        "chat_sender": "聊天",
    },
    "ko-KR": {
        "child_opened": "🤖 {parent}이(가) 하위 창 \"{child}\"을(를) 열었습니다",
        "no_topics": "💡 이 그룹은 주제(Topics) 기능이 꺼져 있어 하위 창의 메시지가 여기에 \"↳ 색 이름\"으로 표시됩니다. "
                     "그룹 설정에서 주제를 켜면 이후에 열리는 하위 창마다 주제가 하나씩 생깁니다.",
        "child_topic": "🔗 이 주제는 하위 창 \"{child}\"({parent}이(가) 연 창)에 연결되어 있습니다. 여기서 보낸 메시지는 그 창으로 전달되며, stop을 보내면 중단할 수 있습니다.",
        "no_child": "⚠️ 하위 창 \"{name}\"을(를) 찾을 수 없습니다",
        "src_local": "🖥 컴퓨터",
        "done": "✅ 완료 · {source}",
        "stopped": "⏹ 중단을 보냈어요 ({name})",
        "child_closed": "🔌 ↳ {child} 닫힘, 토픽을 해제했어요",
        "routed": "✔ {child}에 전달했어요",
        "prompt_cut": "…\n(전체 내용은 첨부 파일에 있습니다)",
        "prompt_truncated": "…\n(일부만 표시됨)",
        "local_notice": "🖥 컴퓨터에서 새 지시를 입력했어요",
        "you": "🖥 나: {text}",
        "images": "🖼 이미지 ×{n}",
        "status_running": "🔄 실행 중",
        "status_awaiting": "⚠️ 확인 대기",
        "status_idle": "💤 유휴",
        "status_ended": "⏹ 종료됨",
        "status_error": "❗ 오류",
        "chat_sender": "채팅",
    },
    "es-ES": {
        "child_opened": "🤖 {parent} abrió el panel hijo «{child}»",
        "no_topics": "💡 Este grupo no tiene activados los temas, así que los mensajes de los paneles hijos se marcan aquí con «↳ color nombre». "
                     "Activa los temas (Topics) en los ajustes del grupo y cada panel hijo que se abra después tendrá su propio tema.",
        "child_topic": "🔗 Este tema está vinculado al panel hijo «{child}» (abierto por {parent}); lo que envíes aquí llega a ese panel. Envía stop para interrumpirlo.",
        "no_child": "⚠️ No hay ningún panel hijo llamado «{name}»",
        "src_local": "🖥 Ordenador",
        "done": "✅ Listo · {source}",
        "stopped": "⏹ Interrupción enviada ({name})",
        "child_closed": "🔌 ↳ {child} se cerró; su tema quedó libre",
        "routed": "✔ Reenviado a {child}",
        "prompt_cut": "…\n(Texto completo adjunto)",
        "prompt_truncated": "…\n(Texto recortado)",
        "local_notice": "🖥 Se escribió una nueva instrucción en el ordenador",
        "you": "🖥 Tú: {text}",
        "images": "🖼 Imágenes ×{n}",
        "status_running": "🔄 En ejecución",
        "status_awaiting": "⚠️ Esperando confirmación",
        "status_idle": "💤 Inactivo",
        "status_ended": "⏹ Terminado",
        "status_error": "❗ Error",
        "chat_sender": "chat",
    },
    "fr-FR": {
        "child_opened": "🤖 {parent} a ouvert le panneau enfant «\u00a0{child}\u00a0»",
        "no_topics": "💡 Les sujets sont désactivés dans ce groupe, donc les messages des panneaux enfants sont marqués ici par «\u00a0↳ couleur nom\u00a0». "
                     "Activez les sujets (Topics) dans les paramètres du groupe et chaque panneau enfant ouvert ensuite aura son propre sujet.",
        "child_topic": "🔗 Ce sujet est relié au panneau enfant «\u00a0{child}\u00a0» (ouvert par {parent}). Ce que vous envoyez ici arrive dans ce panneau. Envoyez stop pour l’interrompre.",
        "no_child": "⚠️ Aucun panneau enfant nommé «\u00a0{name}\u00a0»",
        "src_local": "🖥 Ordinateur",
        "done": "✅ Terminé · {source}",
        "stopped": "⏹ Interruption envoyée ({name})",
        "child_closed": "🔌 ↳ {child} est fermé\u00a0; son sujet est libéré",
        "routed": "✔ Transmis à {child}",
        "prompt_cut": "…\n(Texte complet en pièce jointe)",
        "prompt_truncated": "…\n(Texte tronqué)",
        "local_notice": "🖥 Une nouvelle instruction a été saisie sur l’ordinateur",
        "you": "🖥 Vous\u00a0: {text}",
        "images": "🖼 Images ×{n}",
        "status_running": "🔄 En cours",
        "status_awaiting": "⚠️ En attente de confirmation",
        "status_idle": "💤 Inactif",
        "status_ended": "⏹ Terminé",
        "status_error": "❗ Erreur",
        "chat_sender": "chat",
    },
    "de-DE": {
        "child_opened": "🤖 {parent} hat den Unterbereich „{child}“ geöffnet",
        "no_topics": "💡 In dieser Gruppe sind Themen ausgeschaltet, daher werden Nachrichten der Unterbereiche hier mit „↳ Farbe Name“ markiert. "
                     "Schalten Sie Themen (Topics) in den Gruppeneinstellungen ein, dann bekommt jeder danach geöffnete Unterbereich ein eigenes Thema.",
        "child_topic": "🔗 Dieses Thema ist mit dem Unterbereich „{child}“ verbunden (von {parent} geöffnet). Was Sie hier senden, geht an diesen Bereich. Senden Sie stop, um ihn zu unterbrechen.",
        "no_child": "⚠️ Kein Unterbereich namens „{name}“ gefunden",
        "src_local": "🖥 Computer",
        "done": "✅ Fertig · {source}",
        "stopped": "⏹ Unterbrechung gesendet ({name})",
        "child_closed": "🔌 ↳ {child} wurde geschlossen; sein Thema ist freigegeben",
        "routed": "✔ An {child} weitergeleitet",
        "prompt_cut": "…\n(Vollständiger Text im Anhang)",
        "prompt_truncated": "…\n(Gekürzt)",
        "local_notice": "🖥 Am Computer wurde eine neue Anweisung eingegeben",
        "you": "🖥 Du: {text}",
        "images": "🖼 Bilder ×{n}",
        "status_running": "🔄 Läuft",
        "status_awaiting": "⚠️ Wartet auf Bestätigung",
        "status_idle": "💤 Untätig",
        "status_ended": "⏹ Beendet",
        "status_error": "❗ Fehler",
        "chat_sender": "Chat",
    },
    "pt-BR": {
        "child_opened": "🤖 {parent} abriu o painel filho \"{child}\"",
        "no_topics": "💡 Este grupo está com os tópicos desativados, então as mensagens dos painéis filhos aparecem aqui marcadas com \"↳ cor nome\". "
                     "Ative os tópicos (Topics) nas configurações do grupo e cada painel filho aberto depois disso terá seu próprio tópico.",
        "child_topic": "🔗 Este tópico está ligado ao painel filho \"{child}\" (aberto por {parent}); o que você enviar aqui vai para esse painel. Envie stop para interrompê-lo.",
        "no_child": "⚠️ Nenhum painel filho chamado \"{name}\"",
        "src_local": "🖥 Computador",
        "done": "✅ Pronto · {source}",
        "stopped": "⏹ Interrupção enviada ({name})",
        "child_closed": "🔌 ↳ {child} foi fechado; o tópico foi liberado",
        "routed": "✔ Encaminhado para {child}",
        "prompt_cut": "…\n(Texto completo em anexo)",
        "prompt_truncated": "…\n(Texto cortado)",
        "local_notice": "🖥 Uma nova instrução foi digitada no computador",
        "you": "🖥 Você: {text}",
        "images": "🖼 Imagens ×{n}",
        "status_running": "🔄 Em execução",
        "status_awaiting": "⚠️ Aguardando confirmação",
        "status_idle": "💤 Ocioso",
        "status_ended": "⏹ Encerrado",
        "status_error": "❗ Erro",
        "chat_sender": "chat",
    },
    "ru-RU": {
        "child_opened": "🤖 {parent} открыл дочернюю панель «{child}»",
        "no_topics": "💡 В этой группе выключены темы, поэтому сообщения дочерних панелей отмечаются здесь как «↳ цвет имя». "
                     "Включите темы (Topics) в настройках группы, и у каждой дочерней панели, открытой после этого, будет своя тема.",
        "child_topic": "🔗 Эта тема связана с дочерней панелью «{child}» (её открыл {parent}); всё, что вы отправите здесь, попадёт в эту панель. Отправьте stop, чтобы прервать её.",
        "no_child": "⚠️ Дочерняя панель «{name}» не найдена",
        "src_local": "🖥 Компьютер",
        "done": "✅ Готово · {source}",
        "stopped": "⏹ Прерывание отправлено ({name})",
        "child_closed": "🔌 ↳ {child} закрыт; тема освобождена",
        "routed": "✔ Передано в {child}",
        "prompt_cut": "…\n(Полный текст — во вложении)",
        "prompt_truncated": "…\n(Текст обрезан)",
        "local_notice": "🖥 На компьютере введена новая команда",
        "you": "🖥 Вы: {text}",
        "images": "🖼 Изображения ×{n}",
        "status_running": "🔄 Выполняется",
        "status_awaiting": "⚠️ Ждёт подтверждения",
        "status_idle": "💤 Простаивает",
        "status_ended": "⏹ Завершён",
        "status_error": "❗ Ошибка",
        "chat_sender": "чат",
    },
    "vi-VN": {
        "child_opened": "🤖 {parent} đã mở khung con \"{child}\"",
        "no_topics": "💡 Nhóm này chưa bật Chủ đề, nên tin nhắn của các khung con được đánh dấu ở đây bằng \"↳ màu tên\". "
                     "Bật Chủ đề (Topics) trong cài đặt nhóm thì mỗi khung con mở sau đó sẽ có một chủ đề riêng.",
        "child_topic": "🔗 Chủ đề này được liên kết với khung con \"{child}\" (do {parent} mở); tin bạn gửi ở đây sẽ vào khung đó. Gửi stop để ngắt.",
        "no_child": "⚠️ Không tìm thấy khung con \"{name}\"",
        "src_local": "🖥 Máy tính",
        "done": "✅ Xong · {source}",
        "stopped": "⏹ Đã gửi lệnh ngắt ({name})",
        "child_closed": "🔌 ↳ {child} đã đóng; chủ đề đã được giải phóng",
        "routed": "✔ Đã chuyển cho {child}",
        "prompt_cut": "…\n(Toàn bộ nội dung trong tệp đính kèm)",
        "prompt_truncated": "…\n(Đã cắt bớt)",
        "local_notice": "🖥 Có lệnh mới được nhập trên máy tính",
        "you": "🖥 Bạn: {text}",
        "images": "🖼 Hình ảnh ×{n}",
        "status_running": "🔄 Đang chạy",
        "status_awaiting": "⚠️ Chờ xác nhận",
        "status_idle": "💤 Rảnh",
        "status_ended": "⏹ Đã kết thúc",
        "status_error": "❗ Lỗi",
        "chat_sender": "cuộc trò chuyện",
    },
}
DEFAULT_LANGUAGE = "zh-TW"


def chat_text(lang: str, key: str, **kw: Any) -> str:
    return STRINGS.get(lang, STRINGS[DEFAULT_LANGUAGE])[key].format(**kw)


_LEVEL = {"replies": 0, "minimal": 1, "standard": 2, "full": 3}
_STATUS_WORDS = {  # display status -> its STRINGS key
    "running": "status_running", "starting": "status_running", "awaiting": "status_awaiting",
    "idle": "status_idle", "exited": "status_ended", "stopped": "status_ended", "error": "status_error",
}
def _is_chat_sender(sender: str) -> bool:
    """``<platform>:<user>``; a plugin platform (``ext.<plugin>.<adapter>:alice``) counts
    only when the part before the colon is a whole plugin platform id."""
    platform, sep, _user = sender.partition(":")
    return bool(sep) and (platform in PLATFORMS or is_plugin_platform(platform))


# --- pure helpers --------------------------------------------------------------


def normalize_verbosity(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    return text if text in VERBOSITIES else None


def shows(verbosity: str, needed: str) -> bool:
    """Whether a binding at ``verbosity`` receives content that needs ``needed``."""
    return _LEVEL.get(verbosity, _LEVEL[DEFAULT_VERBOSITY]) >= _LEVEL[needed]


def source_chat(sender: str, lang: str = DEFAULT_LANGUAGE) -> str:
    return f"💬 {sender or chat_text(lang, 'chat_sender')}"


def source_pane(name: str) -> str:
    return f"🤖 {name}"


# One colour a child keeps, so panes riding a chat without topics can be told apart.
CHILD_COLOURS = ("🟦", "🟩", "🟧", "🟪", "🟥", "🟨", "🟫", "⬛")


def _image_label(text: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """Pasted-image markers folded into one label after the typed text."""
    n = len(_IMAGE_MARKER.findall(text))
    if not n:
        return text
    rest = _IMAGE_MARKER.sub("", text).strip()
    label = chat_text(lang, "images", n=n)
    return f"{rest} {label}" if rest else label


def child_tag(name: str) -> str:
    """``↳ <colour> <name>``: the prefix of a child's message in its ancestor's chat."""
    colour = CHILD_COLOURS[hashlib.sha256(name.encode()).digest()[0] % len(CHILD_COLOURS)]
    return f"↳ {colour} {name}"


def result_text(source: str, text: str, child: str = "", lang: str = DEFAULT_LANGUAGE) -> str:
    shown = chat_text(lang, "src_local") if source == SRC_LOCAL else source
    head = f"{child_tag(child) + ' ' if child else ''}{chat_text(lang, 'done', source=shown)}"
    return f"{head}\n{text}" if text else head


def status_word(display_status: str, lang: str = DEFAULT_LANGUAGE) -> str:
    return chat_text(lang, _STATUS_WORDS.get(display_status or "", "status_idle"))


def format_tree(root: dict[str, Any], nested: list[tuple[int, dict[str, Any]]], lang: str = DEFAULT_LANGUAGE) -> str:
    """``📋 root  status`` then one ├─/└─ line per descendant (depth-indented)."""
    lines = [f"📋 {root['name']}　{status_word(root.get('display_status', ''), lang)}"]
    for i, (depth, pane) in enumerate(nested):
        last = i == len(nested) - 1
        indent = "　" * (depth - 1)
        lines.append(f"{indent}{'└─' if last else '├─'} ↳ {pane['name']}　{status_word(pane.get('display_status', ''), lang)}")
    return "\n".join(lines)


def _command(text: str) -> tuple[str, str]:
    """``("/stop", "tester")`` for ``/stop@bot tester``; ("", text) for plain text."""
    body = (text or "").strip()
    if not body.startswith("/"):
        return "", body
    head, _, rest = body.partition(" ")
    if "@" in head:
        head = head.split("@", 1)[0]
    return head.lower(), rest.strip()


def parse_command(text: str) -> tuple[str, str]:
    """(command, argument) for the chat commands mirroring adds: /status and /stop <name>."""
    cmd, arg = _command(text)
    if cmd == "/status" and not arg:
        return "status", ""
    if cmd == "/stop" and arg:
        return "stop", arg
    return "", ""


def match_name(name: str, candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The one candidate called ``name`` (case-insensitive exact, else unique prefix)."""
    want = name.strip().lstrip("↳").strip().lower()
    if not want:
        return None
    exact = [c for c in candidates if str(c["name"]).lower() == want]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return None
    prefix = [c for c in candidates if str(c["name"]).lower().startswith(want)]
    return prefix[0] if len(prefix) == 1 else None


def parse_at_target(text: str, candidates: list[dict[str, Any]]) -> tuple[dict[str, Any], str] | None:
    """``@tester run it`` -> (tester pane, "run it"); the longest matching name wins
    so a name with spaces works. None when the text does not start with a child's name."""
    body = (text or "").strip()
    if not body.startswith("@"):
        return None
    body = body[1:]
    best: tuple[dict[str, Any], str] | None = None
    for cand in candidates:
        name = str(cand["name"])
        if body.lower().startswith(name.lower()):
            rest = body[len(name):]
            if rest and not rest[0].isspace():
                continue
            if best is None or len(name) > len(str(best[0]["name"])):
                best = (cand, rest.strip())
    return best if best and best[1] else None


class EchoGuard:
    """Remembers what a chat (or another pane) injected so the prompt the CLI's log
    later reports for it is not mistaken for something typed at the keyboard."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._seen: dict[str, list[tuple[str, float]]] = {}

    @staticmethod
    def _marker(text: str) -> str:
        return " ".join((text or "").split())[:ECHO_MARKER_CHARS]

    def remember(self, pane_id: str, text: str) -> None:
        marker = self._marker(text)
        if marker:
            self._seen.setdefault(pane_id, []).append((marker, self._clock() + ECHO_TTL_S))

    def consume(self, pane_id: str, snippet: str) -> bool:
        now = self._clock()
        items = [(m, exp) for m, exp in self._seen.get(pane_id, []) if exp > now]
        flat = " ".join((snippet or "").split())
        for i, (marker, _) in enumerate(items):
            if marker in flat:
                del items[i]
                self._seen[pane_id] = items
                return True
        self._seen[pane_id] = items
        return False


class OwnerMap:
    """message id -> the pane that produced it, bounded, per location."""

    def __init__(self) -> None:
        self._by_loc: dict[str, OrderedDict[str, str]] = {}

    def remember(self, loc_key: str, message_ids: list[str], pane_id: str) -> None:
        table = self._by_loc.setdefault(loc_key, OrderedDict())
        for mid in message_ids:
            if mid:
                table[str(mid)] = pane_id
                table.move_to_end(str(mid))
        while len(table) > OWNER_MAP_MAX:
            table.popitem(last=False)

    def owner(self, loc_key: str, message_id: str) -> str:
        return self._by_loc.get(loc_key, {}).get(str(message_id), "")

    def rename(self, old: str, new: str) -> None:
        for table in self._by_loc.values():
            for mid, pane in table.items():
                if pane == old:
                    table[mid] = new


class ReportMap:
    """message id -> the report a card announced (its title, the path the pane named),
    bounded, per chat. Keyed by chat, not topic: a Slack reply in a card's thread
    arrives with that thread as its location."""

    def __init__(self) -> None:
        self._by_chat: dict[str, OrderedDict[str, tuple[str, str]]] = {}

    @staticmethod
    def _chat(platform: str, account: str, chat_id: str) -> str:
        return f"{platform}:{account}:{chat_id}"

    def remember(self, loc: Any, message_ids: list[str], title: str, path: str) -> None:
        table = self._by_chat.setdefault(self._chat(loc.platform, loc.account, loc.chat_id), OrderedDict())
        for mid in message_ids:
            if mid:
                table[str(mid)] = (title, path)
                table.move_to_end(str(mid))
        while len(table) > OWNER_MAP_MAX:
            table.popitem(last=False)

    def get(self, msg: Any) -> tuple[str, str] | None:
        """The report ``msg`` replies to, if it replies to a card."""
        if not msg.reply_to_id:
            return None
        return self._by_chat.get(self._chat(msg.platform, msg.account, msg.chat_id), {}).get(str(msg.reply_to_id))


# --- outbound pacing -----------------------------------------------------------


@dataclass
class _Item:
    text: str
    owner: str
    buttons: list[tuple[str, str]] | None = None
    # A message id this one replies to (quotes), on adapters that can.
    reply_to: str = ""
    # Set when a caller awaits the send (it needs the message ids, or the error):
    # such an item is sent on its own, never merged with its neighbours.
    future: "asyncio.Future[list[str]] | None" = None
    # Sent as it is, no markup (where the adapter can).
    plain: bool = False
    # Pane activity only: the verbosity it is shown from; "" when no level hides it.
    level: str = ""
    # The parts of one message share it: nothing goes between them.
    group: object | None = None


class Outbox:
    """Paced sender for one location.

    A token bucket (``per_min`` refill, ``burst`` capacity) keeps a chat inside its
    platform's limit; when messages pile up behind it, consecutive ones of the same
    owner are merged into one message (up to ``limit`` characters) instead of being
    dropped. What answers the chat (``first``) goes before the pane's activity, each in
    its own order. A 429 is the adapter's own business (it honours ``retry_after``).
    Every chat has its own outbox, so a slow one never blocks another.
    """

    def __init__(
        self,
        send: Callable[[str, list[tuple[str, str]] | None], Awaitable[list[str]]],
        *,
        per_min: float = DEFAULT_RATE_PER_MIN,
        burst: int = DEFAULT_BURST,
        limit: int = 4000,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        on_sent: Callable[[list[str], str], None] | None = None,
        on_failed: Callable[[str, list[tuple[str, str]] | None, str], None] | None = None,
    ) -> None:
        self._send = send
        # A message nobody waits on that failed: kept to be sent again (channels.outbound).
        self._on_failed = on_failed
        self._rate = max(per_min, 1.0) / 60.0
        self._burst = max(burst, 1)
        self._limit = limit
        self._clock = clock
        self._sleep = sleep
        self._on_sent = on_sent
        self._tokens = float(self._burst)
        self._stamp = clock()
        self._replies: deque[_Item] = deque()
        self._activity: deque[_Item] = deque()
        self._open: object | None = None  # the group whose parts are going out
        self._task: asyncio.Task[None] | None = None
        self.merged = 0

    def post(self, text: str, owner: str = "", *, chunks: list[str] | None = None,
             first: bool = False, level: str = "") -> None:
        for chunk in chunks if chunks is not None else [text]:
            self._line(first).append(_Item(chunk, owner, level=level))
        self._kick()

    async def submit(self, text: str, owner: str = "", buttons: list[tuple[str, str]] | None = None,
                     reply_to: str = "", plain: bool = False, *, first: bool = False, level: str = "") -> list[str]:
        """Queue behind what already waits in the same line and wait for the send: the
        message ids on success (none when ``drop_hidden`` took it out), the adapter's
        exception on failure."""
        future: asyncio.Future[list[str]] = asyncio.get_running_loop().create_future()
        self._line(first).append(_Item(text, owner, buttons, reply_to, future, plain, level))
        self._kick()
        return await future

    async def submit_parts(self, parts: list[str], owner: str = "", *, first: bool = False,
                           level: str = "") -> tuple[list[list[str]], Exception | None]:
        """One message in several parts, with nothing between them: the ids of each part
        sent, and the error that stopped it (the parts after that one are not sent)."""
        loop, group = asyncio.get_running_loop(), object()
        items = [_Item(part, owner, future=loop.create_future(), level=level, group=group) for part in parts]
        self._line(first).extend(items)
        self._kick()
        sent: list[list[str]] = []
        for item in items:
            assert item.future is not None
            try:
                sent.append(await item.future)
            except Exception as exc:  # noqa: BLE001 — the caller decides what a failed part means
                return sent, exc
        return sent, None

    def drop_hidden(self, verbosity: str) -> None:
        """Take out the waiting activity that ``verbosity`` no longer shows."""
        waiting = list(self._activity)
        self._activity.clear()
        for item in waiting:
            if not item.level or shows(verbosity, item.level):
                self._activity.append(item)
            elif item.future is not None and not item.future.done():
                item.future.set_result([])

    def _line(self, first: bool) -> deque[_Item]:
        return self._replies if first else self._activity

    def _next_line(self) -> deque[_Item]:
        started = self._open is not None and self._activity and self._activity[0].group is self._open
        return self._activity if started or not self._replies else self._replies

    def _kick(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.ensure_future(self._drain())

    async def _acquire(self) -> None:
        while True:
            now = self._clock()
            self._tokens = min(self._burst, self._tokens + (now - self._stamp) * self._rate)
            self._stamp = now
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return
            await self._sleep((1.0 - self._tokens) / self._rate)

    async def _drain(self) -> None:
        while self._replies or self._activity:
            await self._acquire()
            line = self._next_line()  # after the wait: a reply that came meanwhile takes this turn
            if not line:
                return
            first = line.popleft()
            self._open = first.group
            text = first.text
            while first.future is None and line and line[0].future is None \
                    and line[0].owner == first.owner \
                    and len(text) + 2 + len(line[0].text) <= self._limit:
                text += "\n\n" + line.popleft().text
                self.merged += 1
            try:
                if first.plain:
                    ids = await self._send(text, first.buttons, plain=True)
                elif first.reply_to:
                    ids = await self._send(text, first.buttons, reply_to=first.reply_to)
                else:
                    ids = await self._send(text, first.buttons)
            except asyncio.CancelledError:
                if first.future is not None and not first.future.done():
                    first.future.cancel()
                raise
            except Exception as exc:  # noqa: BLE001 — one failed send must not wedge the chat
                while first.group is not None and line and line[0].group is first.group:
                    line.popleft()
                if first.future is not None:
                    if not first.future.done():
                        first.future.set_exception(exc)
                else:
                    log.warning("channels: mirrored message not sent: %s", exc)
                    if self._on_failed is not None:
                        self._on_failed(text, first.buttons, first.owner)
                continue
            if first.future is not None and not first.future.done():
                first.future.set_result(ids)
            if self._on_sent is not None:
                self._on_sent(ids, first.owner)

    def cancel(self) -> None:
        for item in (*self._replies, *self._activity):
            if item.future is not None and not item.future.done():
                item.future.cancel()
        self._replies.clear()
        self._activity.clear()
        if self._task is not None:
            self._task.cancel()


# --- the mirror ------------------------------------------------------------------


@dataclass(frozen=True)
class Route:
    """Where a pane's mirrored activity goes."""

    binding: Binding  # the binding whose chat receives it
    child: str  # name for the "↳" prefix when the pane rides its ancestor's chat, else ""
    own: bool  # the pane has a binding of its own


class Mirror:
    def __init__(self, manager: "ChannelManager") -> None:
        self.m = manager
        self.echo = EchoGuard(manager._clock)
        self.owners = OwnerMap()
        self.reports = ReportMap()
        self._outboxes: dict[str, Outbox] = {}
        self._seen_children: set[str] = set()
        self._topic_failed: set[str] = set()
        # Chats that said they cannot have topics (a Telegram group that is not a
        # forum), mapped to when they may be asked again.
        self._no_topic_chats: dict[str, float] = {}
        self._told_no_topics: set[str] = set()
        self._rows_seen: OrderedDict[str, None] = OrderedDict()
        self._delegations: OrderedDict[str, float] = OrderedDict()
        self._sync_task: asyncio.Task[None] | None = None
        self._sync_again = False
        self._release_timers: dict[str, asyncio.TimerHandle] = {}

    # --- directory / routing -----------------------------------------------------

    def _directory(self) -> dict[str, dict[str, Any]]:
        try:
            return {str(p["pane_id"]): p for p in self.m._seams.pane_directory()}
        except Exception:  # noqa: BLE001
            return {}

    def route(self, pane_id: str, directory: dict[str, dict[str, Any]] | None = None) -> Route | None:
        bindings = {b.pane_id: b for b in self.m.store.bindings()}
        own = bindings.get(pane_id)
        if own is not None:
            return Route(own, "", True)
        directory = directory if directory is not None else self._directory()
        me = directory.get(pane_id)
        cur, seen = pane_id, set()
        while cur and cur not in seen:
            seen.add(cur)
            parent = str((directory.get(cur) or {}).get("spawned_by") or "")
            if parent in bindings:
                return Route(bindings[parent], str(me["name"]) if me else pane_id, False)
            cur = parent
        return None

    def descendants(self, pane_id: str, directory: dict[str, dict[str, Any]] | None = None
                    ) -> list[tuple[int, dict[str, Any]]]:
        directory = directory if directory is not None else self._directory()
        kids: dict[str, list[dict[str, Any]]] = {}
        for p in directory.values():
            kids.setdefault(str(p.get("spawned_by") or ""), []).append(p)
        out: list[tuple[int, dict[str, Any]]] = []
        seen = {pane_id}

        def walk(parent: str, depth: int) -> None:
            for child in sorted(kids.get(parent, []), key=lambda p: str(p["name"])):
                cid = str(child["pane_id"])
                if cid in seen:
                    continue
                seen.add(cid)
                out.append((depth, child))
                walk(cid, depth + 1)

        walk(pane_id, 1)
        return out

    # --- outbound ----------------------------------------------------------------

    def _outbox(self, loc: Location) -> Outbox | None:
        adapter = self.m._adapters.get((loc.platform, loc.account))
        if adapter is None:
            return None
        box = self._outboxes.get(loc.key())
        if box is None:
            key = loc.key()

            async def send(text: str, buttons: list[tuple[str, str]] | None, reply_to: str = "",
                           plain: bool = False) -> list[str]:
                live = self.m._adapters.get((loc.platform, loc.account))
                if live is None:
                    raise ChannelSendError(f"{loc.platform} is not connected", retryable=True)
                if plain and "plain" in inspect.signature(live.send_text).parameters:
                    return await live.send_text(loc, text, buttons=buttons or None, plain=True)
                if reply_to and getattr(live.capabilities, "reply_to", False):
                    return await live.send_text(loc, text, buttons=buttons or None, reply_to=reply_to)
                return await live.send_text(loc, text, buttons=buttons or None)

            # Real time, not the manager's (test-injectable) clock: pacing is about the wire.
            box = Outbox(
                send, per_min=float(getattr(adapter, "rate_per_min", DEFAULT_RATE_PER_MIN)),
                limit=adapter.capabilities.text_limit,
                on_sent=lambda ids, owner, key=key: self.owners.remember(key, ids, owner) if owner else None,
                on_failed=lambda text, buttons, owner, loc=loc: self.m.outbound.keep(loc, text, owner, buttons),
            )
            self._outboxes[key] = box
        return box

    def post(self, loc: Location, text: str, owner: str = "", *, first: bool = False, level: str = "") -> None:
        """Queue ``text`` for ``loc`` (redacted, chunked, paced, merged under backlog), behind
        the replies unless it is one (``first``). ``level``: the verbosity it is shown from."""
        box = self._outbox(loc)
        if box is None or not text.strip():
            return
        text = self.m._for_chat(loc, text)
        box.post("", owner, chunks=chunk_for(loc.platform, redact.redact_outgoing(text)), first=first, level=level)

    async def send(self, loc: Location, text: str, *, owner: str = "",
                   buttons: list[tuple[str, str]] | None = None, reply_to: str = "",
                   plain: bool = False, keep: float = 0.0, first: bool = True, level: str = "") -> list[str]:
        """Like ``post`` but awaited, for callers that need the message ids or the error.
        Goes through the same per-location queue, before the pane's activity unless it is
        some itself (``first`` False; no ids when ``level`` was turned off before its turn).
        ``reply_to`` quotes that message where the platform can; elsewhere it is ignored.
        ``keep``: for a notice nobody retries itself, how many seconds it is worth sending
        again if it fails (channels.outbound; 0: not kept). The error still reaches the caller."""
        out = redact.redact_outgoing(self.m._for_chat(loc, text))
        box = self._outbox(loc)
        if keep > 0 and not buttons:
            # Piece by piece, so a failure part way keeps only what is not in the chat yet.
            from .outbound import send_pieces

            if box is None:
                left, exc = out, RuntimeError(f"{loc.platform} is not connected")
            else:
                ids, left, exc = await send_pieces(box, loc.platform, out, owner, reply_to=reply_to, plain=plain)
            if exc is None:
                return ids
            self.m.outbound.keep(loc, left, owner, keep_for=keep)
            raise exc
        if box is None:
            raise ChannelSendError(f"{loc.platform} is not connected", retryable=True)
        return await box.submit(out, owner, buttons, reply_to, plain, first=first, level=level)

    async def send_parts(self, loc: Location, parts: list[str], *, first: bool = True, level: str = ""
                         ) -> tuple[list[list[str]], Exception | None]:
        """``send`` for one message cut in parts, nothing between them: the ids of each part
        sent, and the error that stopped it."""
        if len(parts) == 1:
            try:
                return [await self.send(loc, parts[0], first=first, level=level)], None
            except Exception as exc:  # noqa: BLE001 — returned, like a later part's
                return [], exc
        box = self._outbox(loc)
        if box is None:
            return [], ChannelSendError(f"{loc.platform} is not connected", retryable=True)
        out = [redact.redact_outgoing(self.m._for_chat(loc, part)) for part in parts]
        return await box.submit_parts(out, first=first, level=level)

    def drop_hidden(self, loc: Location, verbosity: str) -> None:
        """``loc`` shows less now: what waits for it that ``verbosity`` hides is not sent."""
        box = self._outboxes.get(loc.key())
        if box is not None:
            box.drop_hidden(verbosity)

    def label(self, route: Route, text: str) -> str:
        return f"{child_tag(route.child)} {text}" if route.child else text

    # --- prompts and delegation -----------------------------------------------------

    def on_local_prompt(self, pane_id: str, snippet: str) -> None:
        """A prompt the CLI's log reports for ``pane_id`` (sync, from the activity sink)."""
        if snippet.lstrip().startswith(ENVELOPE_PREFIX) or self.echo.consume(pane_id, snippet):
            return  # a message: chat and delegations are mirrored on their own path
        route = self.route(pane_id)
        if route is None or not shows(route.binding.verbosity, "minimal"):
            return
        verbosity = route.binding.verbosity
        self.m._begin_run(pane_id, route)
        lang = self.m.chat_lang  # sync path: the language last read, not a settings read on the loop
        if shows(verbosity, "full"):
            loc = route.binding.location()
            if len(snippet) > LOCAL_PROMPT_MAX and self._takes_files(loc):
                said = chat_text(lang, "you", text=_image_label(outgoing.head(snippet, PROMPT_HEAD_CHARS), lang)
                                 + chat_text(lang, "prompt_cut"))
                self.m._spawn(self._post_with_text_file(loc, self.label(route, said), snippet, pane_id, lang,
                                                         level="full"))
                return
            more = chat_text(lang, "prompt_truncated") if len(snippet) > LOCAL_PROMPT_MAX else ""
            said = chat_text(lang, "you", text=_image_label(outgoing.head(snippet, LOCAL_PROMPT_MAX), lang) + more)
            self.post(loc, self.label(route, said), pane_id, level="full")
        elif shows(verbosity, "standard"):
            self.post(route.binding.location(), self.label(route, chat_text(lang, "local_notice")), pane_id,
                      level="standard")

    def _takes_files(self, loc: Location) -> bool:
        adapter = self.m._adapters.get((loc.platform, loc.account))
        return callable(getattr(adapter, "send_file", None))

    async def _post_with_text_file(self, loc: Location, said: str, full: str, owner: str, lang: str,
                                   filename: str = "prompt.txt", *, level: str = "") -> None:
        """``said`` (the text's head) in the chat, then the whole text as a .txt,
        redacted like every message and cut at PROMPT_FILE_MAX_BYTES (saying so).
        ``level``: it is pane activity, shown from that verbosity."""
        try:
            ids = await self.send(loc, said, owner=owner, first=not level, level=level)
        except Exception as exc:  # noqa: BLE001 — the chat path logs its own failures
            log.warning("channels: a long text's head was not sent: %s", exc)
            return
        if level and not ids:
            return  # turned off while it waited: the file neither
        adapter = self.m._adapters.get((loc.platform, loc.account))
        limit = min(PROMPT_FILE_MAX_BYTES, int(getattr(adapter, "upload_max_bytes", 0) or PROMPT_FILE_MAX_BYTES))
        # Only what can go out is redacted (twice the cap: a character is at least a byte, so a
        # secret cut at that edge lies past the cap), and off the event loop.
        cut = full[: 2 * limit]
        data = (await asyncio.to_thread(lambda: redact.redact_outgoing(self.m._for_chat(loc, cut)))).encode("utf-8")
        if len(data) > limit or len(cut) < len(full):
            note = ("\n\n" + chat_text(lang, "prompt_truncated").lstrip("…\n")).encode("utf-8")
            data = data[:limit - len(note)].decode("utf-8", "ignore").encode("utf-8") + note
        try:
            await adapter.send_file(loc, io.BytesIO(data), filename)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: a long text's %s was not sent: %s", filename, exc)

    def on_message_rows(self, rows: list[dict[str, Any]]) -> None:
        """Message-log rows a window appended: pane-to-pane messages (sync, cheap)."""
        directory: dict[str, dict[str, Any]] | None = None
        for row in rows:
            uid = str(row.get("uid") or "")
            sender, recipient = str(row.get("sender") or ""), str(row.get("recipient") or "")
            content = str(row.get("content") or "")
            if not uid or uid in self._rows_seen or not content or row.get("kind") \
                    or str(row.get("status") or "") in ("failed", "cancelled") \
                    or _is_chat_sender(sender):
                continue
            self._rows_seen[uid] = None
            while len(self._rows_seen) > ROW_SEEN_MAX:
                self._rows_seen.popitem(last=False)
            if directory is None:
                directory = self._directory()
            src, dst = self._pane_by_name(sender, directory), self._pane_by_name(recipient, directory)
            if dst is None or pane_cli_switch.is_request(str(dst["pane_id"]), content):
                continue
            digest = hashlib.sha1(f"{sender}\0{recipient}\0{content}".encode()).hexdigest()
            now = self.m._clock()
            if now - self._delegations.get(digest, -1e9) < DELEGATION_DEDUP_S:
                continue
            self._delegations[digest] = now
            while len(self._delegations) > ROW_SEEN_MAX:
                self._delegations.popitem(last=False)
            self._mirror_delegation(sender, recipient, content, src, dst, directory)

    @staticmethod
    def _pane_by_name(name: str, directory: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        hits = [p for p in directory.values()
                if name in (str(p["name"]), str(p.get("qualified_name") or ""))]
        return hits[0] if len(hits) == 1 else None

    def _mirror_delegation(self, sender: str, recipient: str, content: str, src: dict[str, Any] | None,
                           dst: dict[str, Any], directory: dict[str, dict[str, Any]]) -> None:
        dst_id = str(dst["pane_id"])
        sent: set[str] = set()
        for pane in ([dst_id] + ([str(src["pane_id"])] if src else [])):
            route = self.route(pane, directory)
            if route is None or not shows(route.binding.verbosity, "minimal"):
                continue
            loc = route.binding.location()
            if loc.key() in sent:
                continue
            sent.add(loc.key())
            if pane == dst_id:
                self.m._begin_run(dst_id, route)
            if shows(route.binding.verbosity, "full"):
                self.post(loc, f"🤖 {sender} → {recipient}：{content}", pane, level="full")

    # --- awaiting -------------------------------------------------------------------

    def on_status(self, pane_id: str) -> None:
        """A pane's display status changed (sync): relay a new awaiting prompt, or drop a stale one."""
        state = self.m._seams.pane_state(pane_id)
        if state.get("display_status") == "awaiting":
            route = self.route(pane_id)
            if pane_id in self.m._awaiting_posted:
                if route is not None:  # relayed already: only a different prompt goes again
                    self.m._spawn(self.m._post_awaiting(pane_id, route.binding.location(), route.child,
                                                        only_if_changed=True, follows=True))
                return
            # At "replies" only a turn the chat started relays its prompt (_check_awaiting).
            if route is not None and shows(route.binding.verbosity, "minimal"):
                self.m._awaiting_posted.add(pane_id)
                self.m._spawn(self.m._post_awaiting(pane_id, route.binding.location(), route.child))
        else:
            self.m._awaiting_failures.pop(pane_id, None)
            self.m._awaiting_shown.pop(pane_id, None)
            pending = self.m._pending.get(pane_id)
            if pending is not None:
                pending.awaiting_posted = False  # else the next prompt looks already relayed
            if pane_id in self.m._awaiting_posted:
                self.m._awaiting_posted.discard(pane_id)
                self.m._retire_relay(pane_id, "relay_done_locally")

    # --- lineage --------------------------------------------------------------------

    def on_registry(self, event: str, pane_id: str) -> None:
        """Registry listener (sync, may run on any thread's caller): schedule work on the loop."""
        loop = self.m._loop
        if loop is None or loop.is_closed():
            return
        if event == "status":
            call = self.on_status
            args: tuple[Any, ...] = (pane_id,)
        else:
            call = self.schedule_sync
            args = ()
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            call(*args)
        else:
            loop.call_soon_threadsafe(call, *args)

    def schedule_sync(self) -> None:
        loop = self.m._loop
        if loop is None or loop.is_closed():
            return
        if self._sync_task is not None and not self._sync_task.done():
            self._sync_again = True
            return
        self._sync_task = self.m._spawn(self._sync_loop())

    async def _sync_loop(self) -> None:
        while True:
            self._sync_again = False
            try:
                await self.sync_lineage()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("channels: lineage sync failed")
            if not self._sync_again:
                return

    async def sync_lineage(self) -> None:
        """Open a topic per new child of a bound pane, taint what a tainted pane spawned,
        and release topics whose pane has closed."""
        self.m._sync_bindings()
        directory = self._directory()
        bindings = self.m.store.bindings()
        for b in list(bindings):
            if b.pane_id not in directory:
                continue
            for _, child in self.descendants(b.pane_id, directory):
                cid = str(child["pane_id"])
                if cid in self._seen_children or self._follow_rebuilt_child(cid):
                    continue
                parent_id = str(child.get("spawned_by") or b.pane_id)
                try:
                    await run_in_db_thread(self.m._seams.inherit_taint, cid, parent_id)
                except Exception:  # noqa: BLE001
                    log.warning("channels: could not inherit taint for %s", cid)
                if not shows(b.verbosity, "minimal"):
                    continue  # children are not announced at "replies"; adopted if the level rises
                self._seen_children.add(cid)
                parent = directory.get(parent_id) or directory.get(b.pane_id) or {"name": b.title or b.pane_id}
                await self._adopt_child(b, parent, child)
        for b in self.m.store.bindings():
            if b.auto:
                self._watch_release(b, directory)

    def _follow_rebuilt_child(self, cid: str) -> bool:
        """A child already announced under an id its rebuild retired (the old id is now an
        alias of ``cid``): it is the same child, so it moves to the new id unannounced."""
        former = next((s for s in self._seen_children
                       if s != cid and self.m._seams.resolve_pane(s) == cid), None)
        if former is None:
            return False
        self._seen_children.discard(former)
        self._seen_children.add(cid)
        if former in self._topic_failed:
            self._topic_failed.discard(former)
            self._topic_failed.add(cid)
        return True

    async def _adopt_child(self, root: Binding, parent: dict[str, Any], child: dict[str, Any]) -> None:
        cid, cname = str(child["pane_id"]), str(child["name"])
        # Binds without ChannelManager.bind, so it keeps that refusal itself.
        if self.m._seams.is_login_pane(cid):
            return
        adapter = self.m._adapters.get((root.platform, root.account))
        if adapter is None:
            return
        lang = await self.m._lang()
        opened = chat_text(lang, "child_opened", parent=parent["name"], child=cname)
        chat = f"{root.platform}:{root.account}:{root.chat_id}"
        now = self.m._clock()
        if adapter.capabilities.threads and adapter.capabilities.create_location \
                and cid not in self._topic_failed and now >= self._no_topic_chats.get(chat, now) \
                and not any(b.pane_id == cid for b in self.m.store.bindings()):
            try:
                loc = await adapter.create_location(root.chat_id, f"↳ {cname}")
                await run_in_db_thread(self.m.store.bind, cid, loc, verbosity=root.verbosity,
                                  parent_pane_id=str(parent.get("pane_id") or root.pane_id), auto=True)
            except Exception as exc:  # noqa: BLE001 — falls back to prefixed messages in the parent chat
                self._topic_failed.add(cid)
                if "not a forum" in str(exc).lower() and chat in self._no_topic_chats:
                    # The retry after NO_TOPIC_RETRY_S: one quiet line per chat per window.
                    self._no_topic_chats[chat] = now + NO_TOPIC_RETRY_S
                    log.info("channels: child topic for %s failed again: %s", cname, exc)
                elif "not a forum" in str(exc).lower():
                    self._no_topic_chats[chat] = now + NO_TOPIC_RETRY_S
                    if chat not in self._told_no_topics:
                        # Once a backend run: the chat learns why its children share it.
                        self._told_no_topics.add(chat)
                        self.post(root.location(), chat_text(lang, "no_topics"), root.pane_id)
                    log.warning("channels: child topic for %s failed: %s; children of this chat use "
                                "prefixed messages; topics are tried again in %d minutes",
                                cname, exc, NO_TOPIC_RETRY_S // 60)
                else:
                    log.warning("channels: child topic for %s failed: %s", cname, exc)
            else:
                self._no_topic_chats.pop(chat, None)
                await self.m._changed()
                if shows(root.verbosity, "standard"):
                    self.post(root.location(), opened, root.pane_id)
                self.post(loc, chat_text(lang, "child_topic", child=cname, parent=parent["name"]), cid)
                return
        if shows(root.verbosity, "standard"):
            self.post(root.location(), opened, root.pane_id)

    def _watch_release(self, b: Binding, directory: dict[str, dict[str, Any]]) -> None:
        if self.m._seams.resolve_pane(b.pane_id) or b.pane_id in directory:
            timer = self._release_timers.pop(b.pane_id, None)
            if timer is not None:
                timer.cancel()
            return
        loop = self.m._loop
        if loop is None or b.pane_id in self._release_timers:
            return
        self._release_timers[b.pane_id] = loop.call_later(
            TOPIC_GRACE_S, lambda pid=b.pane_id: self.m._spawn(self._release(pid)))

    async def _release(self, pane_id: str) -> None:
        self._release_timers.pop(pane_id, None)
        self.m._sync_bindings()
        binding = next((x for x in self.m.store.bindings() if x.pane_id == pane_id), None)
        if binding is None or not binding.auto or self.m._seams.resolve_pane(pane_id):
            return
        self._seen_children.discard(pane_id)
        lang = await self.m._lang()
        await self.m.unbind(pane_id, reason="closed", pane_name=binding.title.removeprefix("↳ "))
        parent = next((x for x in self.m.store.bindings() if x.pane_id == binding.parent_pane_id), None)
        if parent is not None and shows(parent.verbosity, "standard"):
            self.post(parent.location(), chat_text(lang, "child_closed", child=binding.title.removeprefix("↳ ")),
                      parent.pane_id)

    async def release_children(self, pane_id: str) -> None:
        """A parent binding went away or moved: its auto topics have no parent to follow
        any more, and its descendants are adopted afresh by the pane's next chat."""
        for _, child in self.descendants(pane_id):
            self._seen_children.discard(str(child["pane_id"]))
            self._topic_failed.discard(str(child["pane_id"]))
        for b in self.m.store.bindings():
            if b.auto and b.parent_pane_id == pane_id:
                self._seen_children.discard(b.pane_id)
                await self.m.unbind(b.pane_id, pane_name=b.title.removeprefix("↳ "))

    # --- inbound: commands and routing ----------------------------------------------

    async def handle_inbound(self, msg: Any, binding: Binding, pane_id: str, *, fresh: bool = True) -> bool:
        """/status, /stop <name>, ``@child text`` and replies to a child's message.
        True when the message was consumed here. ``fresh``: see ``ChannelManager._deliver``."""
        cmd, arg = parse_command(msg.text)
        directory = self._directory()
        kids = [p for _, p in self.descendants(pane_id, directory)]
        if cmd == "status":
            root = directory.get(pane_id) or {"name": binding.title or pane_id, "display_status": ""}
            nested = self.descendants(pane_id, directory)
            tree = format_tree(root, nested, await self.m._lang())
            cards = await self.m.status_cards([{"pane_id": pane_id, **root}, *(p for _, p in nested)],
                                              Location(msg.platform, msg.account, msg.chat_id, msg.thread_id))
            await self.m._reply(msg, "\n".join([tree, *await self.m.status_details(pane_id), *([cards] if cards else [])]),
                                buttons=await self.m.model_buttons())
            return True
        if cmd == "stop":
            target = match_name(arg, kids + ([directory[pane_id]] if pane_id in directory else []))
            if target is None:
                await self.m._reply(msg, chat_text(await self.m._lang(), "no_child", name=arg))
                return True
            lang = await self.m._lang()
            await self.m._interrupt(msg, str(target["pane_id"]), chat_text(lang, "stopped", name=target["name"]))
            return True
        if not kids or msg.callback_data:
            return False
        routed = parse_at_target(msg.text, kids)
        if routed is not None:
            child, text = routed
            await self._forward(msg, binding, child, text, fresh)
            return True
        owner = self.owners.owner(msg.location_key(), msg.reply_to_id) if msg.reply_to_id else ""
        child = next((p for p in kids if str(p["pane_id"]) == owner), None)
        if child is not None:
            await self._forward(msg, binding, child, msg.text, fresh)
            return True
        return False

    async def _forward(self, msg: Any, binding: Binding, child: dict[str, Any], text: str, fresh: bool) -> None:
        import dataclasses

        forwarded = dataclasses.replace(msg, text=text)
        if await self.m._held_by_prompt(forwarded, str(child["pane_id"]), binding):
            return  # not routed yet: kept until the child's prompt clears, and the chat told
        await self.m._deliver(forwarded, binding, str(child["pane_id"]), fresh=fresh)
        await self.m._reply(msg, chat_text(await self.m._lang(), "routed", child=child["name"]))

    def rename_pane(self, old: str, new: str) -> None:
        self.owners.rename(old, new)
        if old in self._seen_children:
            self._seen_children.discard(old)
            self._seen_children.add(new)

    def stop(self) -> None:
        for box in self._outboxes.values():
            box.cancel()
        self._outboxes.clear()
        for timer in self._release_timers.values():
            timer.cancel()
        self._release_timers.clear()
