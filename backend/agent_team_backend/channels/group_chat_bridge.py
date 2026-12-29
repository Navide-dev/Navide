"""A group chat bound to a chat (a Telegram forum topic, or a whole group).

The chat follows the group chat: its new messages go out through the location's
mirror Outbox (paced, merged under backlog, kept for channels.outbound when a send
fails), each one headed by who said it, filtered by the binding's level:

* ``replies``: each member's first message after the user spoke, and conclusions;
* ``minimal``: conclusions and summaries;
* ``standard``: every member's message, the user's from the window, conclusions and
  summaries (no PASS, no system line, no moderation notice);
* ``full``: everything.

What an allowed sender writes there is the user speaking in the group chat
(``GroupChatEngine.post_user``): sent on by @-mention, to the commander first while a
segment runs. The sender gate in ``ChannelManager.handle_inbound`` is unchanged:
anyone not on the bot's allowlist is dropped before this module sees the message.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import math
import re
from typing import TYPE_CHECKING, Any, Callable

from ..db_executor import run_in_db_thread
from . import notices, quick_menu, wake
from .base import Location
from .store import GROUP_CHAT_DEFAULT_VERBOSITY, VERBOSITIES, Binding, LocationTaken

if TYPE_CHECKING:
    from ..group_chat_engine import GroupChatEngine
    from .base import InboundMessage
    from .manager import ChannelManager

log = logging.getLogger(__name__)

USER_SENDER = "user"  # group_chat_store.USER_SENDER, without importing the store here
PLUGIN_SENDER_PREFIX = "plugin:"  # group_chat_engine.PLUGIN_PREFIX, likewise

#: Message kinds each level receives; "replies" adds each member's first reply after the user.
_KINDS: dict[str, frozenset[str]] = {
    "replies": frozenset({"conclusion"}),
    "minimal": frozenset({"conclusion", "summary"}),
    "standard": frozenset({"message", "conclusion", "summary"}),
    "full": frozenset({"message", "pass", "system", "moderation", "conclusion", "summary"}),
}

# The group chat a message is being posted to from its bound chat: that message is not
# sent back to the chat it came from.
_FROM_CHAT: contextvars.ContextVar[str] = contextvars.ContextVar("group_chat_from_chat", default="")

#: A lone slash command (a pane's /status, /stop, /cancel ...), not text that starts with a path.
_PANE_COMMAND = re.compile(r"/[a-z][a-z0-9_]*")

#: How long a bot being removed waits for each group chat chat's last notice.
BOT_GOING_NOTICE_S = 10.0

STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "bound": "🔗 已連接群組頻道「{name}」。分格們的發言會轉到這裡；在這裡傳的訊息就是你在群組頻道裡發言，可以用 {at}名稱 點名分格。",
        "unbound": "🔌 這個聊天室已和群組頻道「{name}」中斷連接，之後的訊息不會再送進群組頻道。",
        "deleted": "🔌 群組頻道「{name}」已刪除，這個聊天室已中斷連接。",
        "taken_by_group": "這個聊天室已連接到群組頻道「{name}」，請先解除那個連接",
        "text_only": "群組頻道只收文字訊息。",
        "not_sent": "⚠️ 沒送進群組頻道，請再傳一次。",
        "media_dropped": "圖片和檔案沒有轉進群組頻道，只收文字。",
        "commands": "這裡可以用 /verbosity（調整轉送多少）和 /unlink（解除連接），其他文字會當成插話送進群組頻道。",
        "line": "【{who}】{text}",
        "line_tag": "【{who}・{tag}】{text}",
        "you": "你",
        "system": "系統",
        "plugin": "Navide 外掛 {name}",
        "conclusion": "結論",
        "summary": "摘要",
    },
    "zh-CN": {
        "bound": "🔗 已连接群组频道“{name}”。各分格的发言会转到这里；在这里发的消息就是你在群组频道里发言，可以用 {at}名称 点名分格。",
        "unbound": "🔌 这个聊天室已和群组频道“{name}”断开连接，之后的消息不会再送进群组频道。",
        "deleted": "🔌 群组频道“{name}”已删除，这个聊天室已断开连接。",
        "taken_by_group": "这个聊天室已连接到群组频道“{name}”，请先解除那个连接",
        "text_only": "群组频道只接收文字消息。",
        "not_sent": "⚠️ 没有送进群组频道，请再发一次。",
        "media_dropped": "图片和文件没有转进群组频道，只接收文字。",
        "commands": "这里可以用 /verbosity（调整转发多少）和 /unlink（解除连接），其他文字会当成插话送进群组频道。",
        "line": "【{who}】{text}",
        "line_tag": "【{who}・{tag}】{text}",
        "you": "你",
        "system": "系统",
        "plugin": "Navide 插件 {name}",
        "conclusion": "结论",
        "summary": "摘要",
    },
    "en-US": {
        "bound": "🔗 Connected to the group chat “{name}”. The panes’ messages appear here; what you send here is you speaking in the group chat — use {at}name to call on a pane.",
        "unbound": "🔌 This chat is disconnected from the group chat “{name}”; further messages will not go to it.",
        "deleted": "🔌 The group chat “{name}” was deleted, so this chat is disconnected.",
        "taken_by_group": "This chat is already connected to the group chat “{name}”; disconnect it there first",
        "text_only": "The group chat takes text messages only.",
        "not_sent": "⚠️ Not sent to the group chat. Please send it again.",
        "media_dropped": "Images and files were not passed to the group chat; it takes text only.",
        "commands": "Here you can use /verbosity (how much is forwarded) and /unlink (disconnect). Anything else you write joins the group chat.",
        "line": "[{who}] {text}",
        "line_tag": "[{who} · {tag}] {text}",
        "you": "You",
        "system": "System",
        "plugin": "Navide plugin {name}",
        "conclusion": "Conclusion",
        "summary": "Summary",
    },
    "ja-JP": {
        "bound": "🔗 グループチャット「{name}」に接続しました。各ペインの発言がここに届きます。ここで送ったメッセージはあなたのグループチャットでの発言になり、{at}名前 でペインを指名できます。",
        "unbound": "🔌 このチャットとグループチャット「{name}」の接続を解除しました。以降のメッセージはグループチャットに送られません。",
        "deleted": "🔌 グループチャット「{name}」が削除されたため、このチャットの接続を解除しました。",
        "taken_by_group": "このチャットはすでにグループチャット「{name}」に接続されています。先にそちらの接続を解除してください",
        "text_only": "グループチャットはテキストメッセージのみ受け付けます。",
        "not_sent": "⚠️ グループチャットに送れませんでした。もう一度送ってください。",
        "media_dropped": "画像とファイルはグループチャットに送っていません。テキストのみ受け付けます。",
        "commands": "ここでは /verbosity（転送する量の調整）と /unlink（接続の解除）が使えます。それ以外の文はグループチャットへの発言として送られます。",
        "line": "【{who}】{text}",
        "line_tag": "【{who}・{tag}】{text}",
        "you": "あなた",
        "system": "システム",
        "plugin": "Navide プラグイン {name}",
        "conclusion": "結論",
        "summary": "要約",
    },
    "ko-KR": {
        "bound": "🔗 그룹 채팅 “{name}”에 연결했습니다. 각 창의 발언이 여기에 표시되고, 여기서 보내는 메시지는 그룹 채팅에서 내가 하는 발언이 됩니다. {at}이름으로 창을 지목할 수 있습니다.",
        "unbound": "🔌 이 채팅과 그룹 채팅 “{name}”의 연결을 해제했습니다. 이후 메시지는 그룹 채팅으로 가지 않습니다.",
        "deleted": "🔌 그룹 채팅 “{name}”이(가) 삭제되어 이 채팅의 연결을 해제했습니다.",
        "taken_by_group": "이 채팅은 이미 그룹 채팅 “{name}”에 연결되어 있습니다. 먼저 그 연결을 해제하세요",
        "text_only": "그룹 채팅은 텍스트 메시지만 받습니다.",
        "not_sent": "⚠️ 그룹 채팅에 보내지 못했습니다. 다시 보내 주세요.",
        "media_dropped": "이미지와 파일은 그룹 채팅에 전달되지 않았습니다. 텍스트만 받습니다.",
        "commands": "여기서는 /verbosity(전달량 조정)와 /unlink(연결 해제)를 쓸 수 있습니다. 그 밖의 글은 그룹 채팅에 발언으로 보내집니다.",
        "line": "[{who}] {text}",
        "line_tag": "[{who} · {tag}] {text}",
        "you": "나",
        "system": "시스템",
        "plugin": "Navide 플러그인 {name}",
        "conclusion": "결론",
        "summary": "요약",
    },
    "es-ES": {
        "bound": "🔗 Conectado al chat de grupo «{name}». Los mensajes de los paneles aparecen aquí; lo que envíes aquí es tu intervención en el chat de grupo. Usa {at}nombre para dirigirte a un panel.",
        "unbound": "🔌 Este chat se ha desconectado del chat de grupo «{name}»; los siguientes mensajes ya no le llegarán.",
        "deleted": "🔌 Se eliminó el chat de grupo «{name}», así que este chat se ha desconectado.",
        "taken_by_group": "Este chat ya está conectado al chat de grupo «{name}»; desconéctalo allí primero",
        "text_only": "El chat de grupo solo admite mensajes de texto.",
        "not_sent": "⚠️ No se envió al chat de grupo. Vuelve a enviarlo.",
        "media_dropped": "Las imágenes y los archivos no se pasaron al chat de grupo; solo admite texto.",
        "commands": "Aquí puedes usar /verbosity (cuánto se reenvía) y /unlink (desconectar). Todo lo demás que escribas se suma al chat de grupo.",
        "line": "[{who}] {text}",
        "line_tag": "[{who} · {tag}] {text}",
        "you": "Tú",
        "system": "Sistema",
        "plugin": "Complemento de Navide {name}",
        "conclusion": "Conclusión",
        "summary": "Resumen",
    },
    "fr-FR": {
        "bound": "🔗 Connecté à la discussion de groupe « {name} ». Les messages des volets s’affichent ici ; ce que vous envoyez ici est votre intervention dans la discussion. Utilisez {at}nom pour interpeller un volet.",
        "unbound": "🔌 Cette discussion est déconnectée de la discussion de groupe « {name} » ; les prochains messages ne lui parviendront plus.",
        "deleted": "🔌 La discussion de groupe « {name} » a été supprimée ; cette discussion est donc déconnectée.",
        "taken_by_group": "Cette discussion est déjà connectée à la discussion de groupe « {name} » ; déconnectez-la d’abord",
        "text_only": "La discussion de groupe n’accepte que les messages texte.",
        "not_sent": "⚠️ Non envoyé à la discussion de groupe. Renvoyez-le.",
        "media_dropped": "Les images et les fichiers n’ont pas été transmis à la discussion de groupe : elle n’accepte que le texte.",
        "commands": "Ici, vous pouvez utiliser /verbosity (quantité transférée) et /unlink (déconnecter). Tout autre message rejoint la discussion de groupe.",
        "line": "[{who}] {text}",
        "line_tag": "[{who} · {tag}] {text}",
        "you": "Vous",
        "system": "Système",
        "plugin": "Plugin Navide {name}",
        "conclusion": "Conclusion",
        "summary": "Résumé",
    },
    "de-DE": {
        "bound": "🔗 Mit dem Gruppenchat „{name}“ verbunden. Die Nachrichten der Bereiche erscheinen hier; was du hier sendest, ist dein Beitrag im Gruppenchat. Mit {at}Name sprichst du einen Bereich an.",
        "unbound": "🔌 Dieser Chat ist vom Gruppenchat „{name}“ getrennt; weitere Nachrichten gehen nicht mehr dorthin.",
        "deleted": "🔌 Der Gruppenchat „{name}“ wurde gelöscht, daher ist dieser Chat getrennt.",
        "taken_by_group": "Dieser Chat ist bereits mit dem Gruppenchat „{name}“ verbunden; trenne ihn dort zuerst",
        "text_only": "Der Gruppenchat nimmt nur Textnachrichten an.",
        "not_sent": "⚠️ Nicht an den Gruppenchat gesendet. Bitte sende es noch einmal.",
        "media_dropped": "Bilder und Dateien wurden nicht an den Gruppenchat weitergegeben; er nimmt nur Text an.",
        "commands": "Hier kannst du /verbosity (wie viel weitergeleitet wird) und /unlink (trennen) verwenden. Alles andere, was du schreibst, geht in den Gruppenchat.",
        "line": "[{who}] {text}",
        "line_tag": "[{who} · {tag}] {text}",
        "you": "Du",
        "system": "System",
        "plugin": "Navide-Plug-in {name}",
        "conclusion": "Fazit",
        "summary": "Zusammenfassung",
    },
    "pt-BR": {
        "bound": "🔗 Conectado ao chat em grupo “{name}”. As mensagens dos painéis aparecem aqui; o que você enviar aqui é a sua fala no chat em grupo. Use {at}nome para chamar um painel.",
        "unbound": "🔌 Este chat foi desconectado do chat em grupo “{name}”; as próximas mensagens não irão mais para ele.",
        "deleted": "🔌 O chat em grupo “{name}” foi excluído, então este chat foi desconectado.",
        "taken_by_group": "Este chat já está conectado ao chat em grupo “{name}”; desconecte-o lá primeiro",
        "text_only": "O chat em grupo aceita apenas mensagens de texto.",
        "not_sent": "⚠️ Não foi enviado ao chat em grupo. Envie de novo.",
        "media_dropped": "Imagens e arquivos não foram passados ao chat em grupo; ele aceita apenas texto.",
        "commands": "Aqui você pode usar /verbosity (quanto é encaminhado) e /unlink (desconectar). Qualquer outra coisa que escrever entra no chat em grupo.",
        "line": "[{who}] {text}",
        "line_tag": "[{who} · {tag}] {text}",
        "you": "Você",
        "system": "Sistema",
        "plugin": "Plugin do Navide {name}",
        "conclusion": "Conclusão",
        "summary": "Resumo",
    },
    "ru-RU": {
        "bound": "🔗 Подключено к групповому чату «{name}». Сообщения панелей появляются здесь; то, что вы пишете здесь, — ваше сообщение в групповом чате. Обратитесь к панели через {at}имя.",
        "unbound": "🔌 Этот чат отключён от группового чата «{name}»; новые сообщения туда больше не попадут.",
        "deleted": "🔌 Групповой чат «{name}» удалён, поэтому этот чат отключён.",
        "taken_by_group": "Этот чат уже подключён к групповому чату «{name}»; сначала отключите его там",
        "text_only": "Групповой чат принимает только текстовые сообщения.",
        "not_sent": "⚠️ Не отправлено в групповой чат. Отправьте ещё раз.",
        "media_dropped": "Изображения и файлы не переданы в групповой чат: он принимает только текст.",
        "commands": "Здесь можно использовать /verbosity (сколько пересылать) и /unlink (отключить). Всё остальное, что вы напишете, попадёт в групповой чат.",
        "line": "[{who}] {text}",
        "line_tag": "[{who} · {tag}] {text}",
        "you": "Вы",
        "system": "Система",
        "plugin": "Плагин Navide {name}",
        "conclusion": "Итог",
        "summary": "Сводка",
    },
    "vi-VN": {
        "bound": "🔗 Đã kết nối với cuộc trò chuyện nhóm “{name}”. Tin nhắn của các khung sẽ hiện ở đây; tin bạn gửi ở đây là lời bạn nói trong cuộc trò chuyện nhóm. Dùng {at}tên để gọi một khung.",
        "unbound": "🔌 Cuộc trò chuyện này đã ngắt kết nối với cuộc trò chuyện nhóm “{name}”; các tin nhắn sau sẽ không gửi vào đó nữa.",
        "deleted": "🔌 Cuộc trò chuyện nhóm “{name}” đã bị xóa nên cuộc trò chuyện này đã ngắt kết nối.",
        "taken_by_group": "Cuộc trò chuyện này đã kết nối với cuộc trò chuyện nhóm “{name}”; hãy ngắt kết nối ở đó trước",
        "text_only": "Cuộc trò chuyện nhóm chỉ nhận tin nhắn văn bản.",
        "not_sent": "⚠️ Chưa gửi vào cuộc trò chuyện nhóm. Hãy gửi lại.",
        "media_dropped": "Hình ảnh và tệp không được chuyển vào cuộc trò chuyện nhóm; chỉ nhận văn bản.",
        "commands": "Tại đây bạn có thể dùng /verbosity (chuyển tiếp bao nhiêu) và /unlink (ngắt kết nối). Mọi nội dung khác bạn viết sẽ được gửi vào cuộc trò chuyện nhóm.",
        "line": "[{who}] {text}",
        "line_tag": "[{who} · {tag}] {text}",
        "you": "Bạn",
        "system": "Hệ thống",
        "plugin": "Plugin Navide {name}",
        "conclusion": "Kết luận",
        "summary": "Tóm tắt",
    },
}
DEFAULT_LANGUAGE = "zh-TW"


def text(lang: str, key: str, **kw: Any) -> str:
    return STRINGS.get(lang, STRINGS[DEFAULT_LANGUAGE])[key].format(at="@", **kw)


def format_message(lang: str, message: dict[str, Any]) -> str:
    """One group chat message as its chat shows it: who said it, then the text."""
    sender = str(message.get("sender") or "")
    kind = str(message.get("kind") or "message")
    if sender == USER_SENDER:
        who = str(message.get("sender_name") or "") or text(lang, "you")
    elif not sender:
        who = text(lang, "system")
    elif sender.startswith(PLUGIN_SENDER_PREFIX):
        # Under the plugin's own label, whatever it calls itself.
        who = text(lang, "plugin", name=str(message.get("sender_name") or "") or sender[len(PLUGIN_SENDER_PREFIX):])
    else:
        who = str(message.get("sender_name") or "") or sender
    body = str(message.get("text") or "")
    if kind in ("conclusion", "summary"):
        return text(lang, "line_tag", who=who, tag=text(lang, kind), text=body)
    return text(lang, "line", who=who, text=body)


class ReplyWindow:
    """For ``replies``: after the user speaks, each member's first message is a reply."""

    def __init__(self) -> None:
        self._open: dict[str, set[str]] = {}  # group chat id -> members that replied since

    def user_spoke(self, chat_id: str) -> None:
        self._open[chat_id] = set()

    def take(self, chat_id: str, sender: str) -> bool:
        replied = self._open.get(chat_id)
        if replied is None or sender in replied:
            return False
        replied.add(sender)
        return True

    def forget(self, chat_id: str) -> None:
        self._open.pop(chat_id, None)


def wanted(level: str, message: dict[str, Any], is_reply: bool) -> bool:
    """Whether a binding at ``level`` receives ``message``."""
    kind = str(message.get("kind") or "")
    if kind in _KINDS.get(level, _KINDS[GROUP_CHAT_DEFAULT_VERBOSITY]):
        return True
    return level == "replies" and kind == "message" and is_reply


def _engine() -> "GroupChatEngine":
    from .. import group_chat_ws

    return group_chat_ws.engine()


class GroupChatBridge:
    """The manager's group chat bindings: binding, mirroring out, posting in."""

    def __init__(self, manager: "ChannelManager",
                 engine: Callable[[], "GroupChatEngine"] = _engine) -> None:
        self.m = manager
        self._engine = engine
        self.replies = ReplyWindow()
        #: (group chat id, sender id) -> when that sender's recent messages went in, for
        #: the per-sender rate the user set for chats (none by default).
        self._sends: dict[tuple[str, str], list[float]] = {}

    # --- lifecycle ----------------------------------------------------------------

    def start(self) -> None:
        from .. import group_chat_ws

        if self.on_event not in group_chat_ws.event_listeners:
            group_chat_ws.event_listeners.append(self.on_event)

    def stop(self) -> None:
        from .. import group_chat_ws

        if self.on_event in group_chat_ws.event_listeners:
            group_chat_ws.event_listeners.remove(self.on_event)

    # --- bindings -----------------------------------------------------------------

    def bindings(self) -> list[Binding]:
        return self.m.store.group_chat_bindings()

    def binding_of(self, group_chat_id: str) -> Binding | None:
        return next((b for b in self.bindings() if b.group_chat_id == group_chat_id), None)

    def binding_at(self, location_key: str) -> Binding | None:
        return next((b for b in self.bindings() if b.location().key() == location_key), None)

    def chat_now(self, group_chat_id: str) -> Any:
        """The group chat itself, read in place (for a synchronous listing), or None."""
        try:
            return self._engine().store.get(group_chat_id)
        except LookupError:
            return None

    async def bot_going(self, platform: str, account: str) -> None:
        """A bot about to be removed: each group chat chat it carries hears it is no
        longer connected while the bot can still say so."""
        lang = await self.m._lang()
        for binding in await run_in_db_thread(self.m.store.group_chat_bindings):
            if binding.platform != platform or binding.account != account:
                continue
            self.replies.forget(binding.group_chat_id)
            adapter = self.m._adapters.get((platform, account))
            if adapter is None:
                continue
            name = await self.chat_name(binding.group_chat_id) or binding.title
            try:
                await asyncio.wait_for(self.m._notice(adapter, binding.location(),
                                                      text(lang, "unbound", name=name)), BOT_GOING_NOTICE_S)
            except Exception as exc:  # noqa: BLE001 — the bot goes either way
                log.warning("channels: telling %s its group chat is gone failed: %s", binding.location().key(), exc)

    async def chat_name(self, group_chat_id: str) -> str:
        try:
            chat = await run_in_db_thread(self._engine().store.get, group_chat_id)
        except LookupError:
            return ""
        return chat.name

    async def bind(self, group_chat_id: str, platform: str, mode: str, chat_id: str, thread_id: str = "",
                   title: str = "", *, verbosity: str = "", account: str) -> dict[str, Any]:
        """Bind ``group_chat_id`` to a chat. Without a level a re-bind keeps the binding's
        and a new one gets GROUP_CHAT_DEFAULT_VERBOSITY (standard)."""
        from .manager import normalize_verbosity

        if not group_chat_id or not chat_id:
            return {"ok": False, "error": "group_chat_id and chat_id are required"}
        level = normalize_verbosity(verbosity) if verbosity else None
        if verbosity and level is None:
            return {"ok": False, "error": f"verbosity must be one of {', '.join(VERBOSITIES)} (got {verbosity!r})"}
        name = await self.chat_name(group_chat_id)
        if not name:
            return {"ok": False, "error": "no such group chat"}
        adapter = self.m._adapters.get((platform, account))
        if adapter is None:
            return {"ok": False, "error": f"{platform} is not connected"}
        lang = await self.m._lang()
        if mode == "new":
            if not adapter.capabilities.create_location:
                return {"ok": False, "error": f"{platform} cannot create topics"}
            try:
                loc = await adapter.create_location(chat_id, title or name)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}
        elif mode == "existing":
            loc = Location(platform, account, str(chat_id), str(thread_id or ""), title or name)
        else:
            return {"ok": False, "error": f"unknown mode {mode!r}"}
        previous = self.binding_of(group_chat_id)
        level = level or (previous.verbosity if previous else GROUP_CHAT_DEFAULT_VERBOSITY)
        try:
            # The holder check and the write are one transaction: a pane's bind cannot slip between.
            binding, left = await run_in_db_thread(self.m.store.bind_group_chat, group_chat_id, loc,
                                                   verbosity=level)
        except LocationTaken as taken:
            holder = taken.holder
            if holder.group_chat_id:
                other = await self.chat_name(holder.group_chat_id) or holder.title
                return {"ok": False, "error": text(lang, "taken_by_group", name=other)}
            # A pane's chat (its pane open, closed and kept for a wake, or its commander
            # archived) is never silently taken from it.
            return {"ok": False, "error": notices.text(lang, "chat_taken"), "holder_pane_id": holder.pane_id}
        await self.m._changed()
        if left is not None:
            # Moved to another chat: the old one hears it is no longer connected.
            self._tell(left, text(lang, "unbound", name=name))
        self.m._enqueue(loc.key(), lambda: self.m._notice(adapter, loc, text(lang, "bound", name=name)))
        return {"ok": True, "binding": binding.public()}

    def _tell(self, binding: Binding, note: str) -> None:
        """One line to the location ``binding`` names, when its bot is running."""
        adapter = self.m._adapters.get((binding.platform, binding.account))
        if adapter is None:
            return
        loc = binding.location()
        self.m._enqueue(loc.key(), lambda: self.m._notice(adapter, loc, note))

    async def unbind(self, group_chat_id: str, *, reason: str = "") -> dict[str, Any]:
        name = await self.chat_name(group_chat_id)
        removed = await run_in_db_thread(self.m.store.unbind_group_chat, group_chat_id)
        if removed is None:
            return {"ok": True, "removed": False}
        self.replies.forget(group_chat_id)
        await self.m._changed()
        lang = await self.m._lang()
        name = name or removed.title or group_chat_id
        self._tell(removed, text(lang, "deleted" if reason == "deleted" else "unbound", name=name))
        return {"ok": True, "removed": True}

    async def set_verbosity(self, group_chat_id: str, verbosity: str) -> dict[str, Any]:
        from .manager import normalize_verbosity

        level = normalize_verbosity(verbosity)
        if level is None:
            return {"ok": False, "error": f"verbosity must be one of {', '.join(VERBOSITIES)} (got {verbosity!r})"}
        binding = await run_in_db_thread(self.m.store.set_group_chat_verbosity, group_chat_id, level)
        if binding is None:
            return {"ok": False, "error": "this group chat is not connected to a chat"}
        await self.m._changed()
        return {"ok": True, "binding": binding.public()}

    # --- out: the group chat's messages to its chat -------------------------------------

    def on_event(self, event: dict[str, Any]) -> None:
        """group_chat_ws.event_listeners: called on the engine's loop. Never raises."""
        loop = self.m._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._handle_event(event, _FROM_CHAT.get())
        else:
            loop.call_soon_threadsafe(self._handle_event, event, "")

    def _handle_event(self, event: dict[str, Any], from_chat: str) -> None:
        kind = event.get("type")
        chat_id = str(event.get("chat_id") or "")
        if kind == "group_chat.changed" and event.get("chat") is None:
            if self.binding_of(chat_id) is not None:
                self.m._spawn(self.unbind(chat_id, reason="deleted"))
            else:
                self.replies.forget(chat_id)
            return
        if kind != "group_chat.message" or not isinstance(event.get("message"), dict):
            return
        message: dict[str, Any] = event["message"]
        sender = str(message.get("sender") or "")
        if sender == USER_SENDER:
            self.replies.user_spoke(chat_id)
            if from_chat == chat_id:
                return  # already in the chat it was typed in
        binding = self.binding_of(chat_id)
        if binding is None:
            return
        is_reply = (str(message.get("kind") or "") == "message" and sender not in ("", USER_SENDER)
                    and self.replies.take(chat_id, sender))
        if not wanted(binding.verbosity, message, is_reply):
            return
        self.m.mirror.post(binding.location(), format_message(self.m.chat_lang, message), first=is_reply)

    # --- in: an allowed sender in the chat speaks as the user ---------------------------

    async def handle_inbound(self, msg: "InboundMessage") -> bool:
        """True when ``msg`` came from a group chat's chat (handled here, whatever the outcome)."""
        binding = self.binding_at(msg.location_key())
        if binding is None:
            return False
        from .manager import (
            CHAT_RATE_WINDOW_S, UNLINK_CONFIRM_CALLBACK, UNLINK_CONFIRM_WORDS, UNLINK_KEEP_CALLBACK,
            UNLINK_WORDS, VERBOSITY_WORDS, _command_word, _words,
        )

        lang = await self.m._lang()
        name = await self.chat_name(binding.group_chat_id) or binding.title
        body = quick_menu.strip_mention(msg.text or "", self.m._identity(msg)).strip()
        if not body:
            self.m._not_to_pane(msg, "not text, for a group chat")
            await self.m._reply(msg, text(lang, "text_only"))
            return True
        word = _command_word(body)
        if word in _words(msg.platform, UNLINK_WORDS | UNLINK_CONFIRM_WORDS):
            self.m._not_to_pane(msg, "an unlink")
            if word in _words(msg.platform, UNLINK_CONFIRM_WORDS):
                await self.unbind(binding.group_chat_id)
            else:
                await self.m._reply(msg, wake.text(lang, "unlink_ask", name=name),
                                    buttons=[(wake.text(lang, "unlink_yes"), UNLINK_CONFIRM_CALLBACK),
                                             (wake.text(lang, "unlink_keep"), UNLINK_KEEP_CALLBACK)],
                                    typed_hint=wake.text(lang, "typed_hint", commands="{commands}"))
            return True
        first, _, arg = body.partition(" ")
        if _command_word(first) in VERBOSITY_WORDS:
            self.m._not_to_pane(msg, "a verbosity command")
            await self._verbosity_command(msg, binding, arg.strip().lower(), lang)
            return True
        if _PANE_COMMAND.fullmatch(_command_word(body)):
            # A pane's command (/status, /stop ...) has no pane here: say what this chat takes.
            self.m._not_to_pane(msg, "a pane command, for a group chat")
            await self.m._reply(msg, text(lang, "commands"))
            return True
        now = self.m._clock()
        cap = self.m.store.chat_rate_max()
        key = (binding.group_chat_id, msg.sender_id)
        sends = [t for t in self._sends.get(key, []) if now - t < CHAT_RATE_WINDOW_S]
        if cap is not None and len(sends) >= cap:
            self._sends[key] = sends
            self.m._not_to_pane(msg, "rate limit, for a group chat")
            wait = math.ceil(min(sends) + CHAT_RATE_WINDOW_S - now)
            await self.m._reply(msg, notices.text(lang, "chat_rate", max=cap, wait=wait))
            return True
        self._sends[key] = [*sends, now]
        if msg.unsupported_kind or msg.attachments:
            await self.m._reply(msg, text(lang, "media_dropped"))  # the text still goes in
        token = _FROM_CHAT.set(binding.group_chat_id)
        try:
            await self._engine().post_user(binding.group_chat_id, body,
                                           sender_name=f"{msg.platform}:{msg.sender_name or msg.sender_id}")
        except LookupError:
            self.m._not_to_pane(msg, "its group chat is gone")
            await self.unbind(binding.group_chat_id, reason="deleted")
        except Exception as exc:  # noqa: BLE001 — the sender is told, the chat goes on
            log.warning("channels: posting to group chat %s failed: %s", binding.group_chat_id, exc)
            await self.m._reply(msg, text(lang, "not_sent"))
        else:
            log.info("channels: %s message %s: posted to group chat %s", msg.location_key(), msg.message_id,
                     binding.group_chat_id)
        finally:
            _FROM_CHAT.reset(token)
        return True

    async def _verbosity_command(self, msg: "InboundMessage", binding: Binding, arg: str, lang: str) -> None:
        """/verbosity in a group chat's chat: the same words and buttons as a pane's."""
        from .manager import VERBOSITY_CALLBACK_PREFIX, normalize_verbosity

        def level_name(level: str) -> str:
            return notices.text(lang, f"verbosity_level_{level}")

        if arg:
            res = await self.set_verbosity(binding.group_chat_id, arg)
            if not res.get("ok"):
                await self.m._reply(msg, notices.text(lang, "verbosity_unknown", levels=" · ".join(
                    f"{v} ({level_name(v)})" for v in VERBOSITIES)))
                return
            await self.m._reply(msg, notices.text(lang, "verbosity_set",
                                                  level=level_name(normalize_verbosity(arg) or arg)))
            return
        current = normalize_verbosity(binding.verbosity) or GROUP_CHAT_DEFAULT_VERBOSITY
        await self.m._reply(msg, notices.text(lang, "verbosity_now", level=level_name(current)),
                            buttons=[(("✓ " if v == current else "") + level_name(v), VERBOSITY_CALLBACK_PREFIX + v)
                                     for v in VERBOSITIES])
