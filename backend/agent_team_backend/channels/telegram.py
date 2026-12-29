"""Telegram adapter: Bot API ``getUpdates`` long polling (reference implementation).

Receive loop (OpenClaw polling-session.ts):
- ``deleteWebhook`` first (``drop_pending_updates=false``) — getUpdates is refused
  while a webhook is set.
- The update offset is persisted per bot id; a stored offset for a different bot
  id (token changed) is discarded.
- 409 means another consumer is polling the same bot (e.g. Claude Code
  ``--channels``): report it and back off, never crash.
- 401/404 mean the token is rejected: lifecycle ``blocked``, polling stops, and getMe is
  asked again every ``AUTH_RECHECK_S``; once it answers, the session starts over (a token
  Telegram rejected for a while, or one BotFather revoked and the user restored, comes back
  without a restart).
- 429 honours ``retry_after`` capped at 60s.
- A getUpdates call that does not finish within the stall watchdog restarts.

Sends are not idempotent: they are retried only on 429 or when the connection
provably never carried the request (connect errors).

Forum topics are pane locations. The General topic (id 1) must be addressed
without ``message_thread_id``, and its inbound messages carry no topic flag, so
it maps to ``thread_id == ""``.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import os
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, BinaryIO, Callable, Protocol
from urllib.parse import unquote, urlsplit

import httpx

from .base import (
    RETRY_AFTER_CAP_S,
    STALL_WATCHDOG_S,
    TELEGRAM_SHARED_SENDER_IDS,
    AdapterStatus,
    Capabilities,
    ChannelAuthError,
    ChannelSendError,
    Emit,
    InboundAttachment,
    InboundMessage,
    Location,
    MediaTooLarge,
    backoff_delay,
)
from . import proxy, redact, relay
from .inbound import chat_hash
from .adapter_runtime import (
    READY_STABLE_S, DownloadError, cancel_and_wait, download_error, download_in_tries, download_once,
    download_refused, media_client, number_after, refused,
)
from .report import Caption
from .text import TEXT_LIMITS, chunk_text, is_telegram_parse_error, markdown_to_telegram_html

log = logging.getLogger(__name__)
# httpx logs every request URL at INFO, and the Bot API puts the token in the URL.
redact.install()

DEFAULT_BASE_URL = "https://api.telegram.org"
# https://core.telegram.org/bots/api#sending-files: "Post the file using multipart/form-data
# ... 10 MB max size for photos, 50 MB for other files."
UPLOAD_MAX_BYTES = 50 * 1024 * 1024
CAPTION_LIMIT = 1024  # sendDocument caption, characters
# Sent inline (send_file): sendPhoto takes pictures up to 10 MB, sendVideo MPEG4 videos.
PHOTO_MAX_BYTES = 10 * 1024 * 1024
PHOTO_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
VIDEO_EXTENSIONS = (".mp4", ".m4v", ".mov")
# The file kinds a Message may carry that are taken as attachments (stickers are not).
# An animation also fills ``document`` "for backward compatibility", so it comes first.
_FILE_KINDS = ("animation", "document", "video", "audio", "voice", "video_note")
# Messages a person sends that no pane can take: the chat is told it did not go in.
# A rich_message is here for the one with no text in it (only a divider, a map): its text goes in.
UNSUPPORTED_KINDS = ("poll", "dice", "story", "game", "invoice", "checklist", "paid_media", "giveaway",
                     "rich_message")
POLL_TIMEOUT_S = 30
# getMe is the short request that proves the token, quick add included: bounded on its own
# (connect, TLS and the answer each within this), not by the long poll's read timeout, and
# retried at once when the network failed, so a first connection that stalls (an IPv6 route
# that drops packets, a slow DNS or proxy) gets a second, fresh try well inside quick add's wait.
GET_ME_TIMEOUT = httpx.Timeout(10.0)
GET_ME_NETWORK_RETRIES = 1
# How often a blocked bot (token rejected) asks getMe whether the token works again.
AUTH_RECHECK_S = 600.0
GENERAL_TOPIC_ID = "1"
SEND_CONNECT_RETRIES = 2
# A 409 means another getUpdates consumer holds the bot; retrying at the first
# step would only fight it for messages. Attempt 4 is base x 8 (~40s).
CONFLICT_MIN_ATTEMPT = 4
# An update_id gap is told to the chats only when the previous update came within this long
# (after a week without updates Telegram picks the next id at random) ...
MISSED_NOTICE_RECENT_S = 24 * 3600.0
# ... and at most once per this interval per bot; every gap is still logged and counted.
MISSED_NOTICE_EVERY_S = 3600.0
# Added to the bot's "/" menu when missing (never replacing the user's own); every one
# is handled by the channel manager.
BOT_COMMANDS = [
    {"command": "pending", "description": "列出等待確認的分格"},
    {"command": "sync", "description": "列出其他裝置同步過來、等你確認的項目"},
    {"command": "prompts", "description": "Prompt 技能清單"},
    {"command": "skills", "description": "技能清單"},
    {"command": "mcp", "description": "MCP server 清單"},
    {"command": "status", "description": "分格狀態"},
    {"command": "stop", "description": "中斷分格"},
    {"command": "cancel", "description": "撤回還沒送進分格的訊息"},
    {"command": "resume", "description": "恢復被中斷的分格"},
    {"command": "model", "description": "切換分格的模型"},
    {"command": "account", "description": "切換 CLI 帳號"},
    {"command": "cli", "description": "把分格換成另一種 CLI"},
    {"command": "verbosity", "description": "鏡像詳細度"},
    {"command": "diff", "description": "尚未提交的變更"},
    {"command": "shipped", "description": "最近上線了什麼"},
    {"command": "update", "description": "換到已下載的新版"},
    {"command": "restart_tools", "description": "重新啟動 Navide 工具服務"},
    {"command": "reconnect", "description": "讓分格重新連上 Navide 工具"},
]
# BOT_COMMANDS's descriptions in each Navide language (zh-TW is BOT_COMMANDS itself).
BOT_COMMAND_DESCRIPTIONS: dict[str, dict[str, str]] = {
    "zh-TW": {c["command"]: c["description"] for c in BOT_COMMANDS},
    "en-US": {
        "pending": "List panes waiting for confirmation",
        "sync": "List items synced from other devices, waiting for you",
        "prompts": "Prompt list",
        "skills": "Skill list",
        "mcp": "MCP server list",
        "status": "Pane status",
        "stop": "Interrupt the pane",
        "cancel": "Withdraw messages not yet sent to the pane",
        "resume": "Resume an interrupted pane",
        "model": "Switch the pane's model",
        "account": "Switch the CLI account",
        "cli": "Switch the pane to another CLI",
        "verbosity": "Mirror detail",
        "diff": "Uncommitted changes",
        "shipped": "What shipped recently",
        "update": "Install the downloaded update",
        "restart_tools": "Restart Navide's tool service",
        "reconnect": "Reconnect a pane to the Navide tools",
    },
    "ja-JP": {
        "pending": "確認待ちの pane を一覧表示",
        "sync": "ほかのデバイスから同期され確認待ちの項目を一覧表示",
        "prompts": "プロンプト一覧",
        "skills": "スキル一覧",
        "mcp": "MCP server 一覧",
        "status": "pane の状態",
        "stop": "pane を中断",
        "cancel": "まだ pane に送っていないメッセージを取り消す",
        "resume": "中断した pane を再開",
        "model": "pane のモデルを切り替え",
        "account": "CLI のアカウントを切り替え",
        "cli": "pane を別の CLI に切り替え",
        "verbosity": "ミラーの詳細度",
        "diff": "未コミットの変更",
        "shipped": "最近リリースされた変更",
        "update": "ダウンロード済みの新バージョンに更新",
        "restart_tools": "Navide のツールサービスを再起動",
        "reconnect": "ペインを Navide ツールに再接続",
    },
    "zh-CN": {
        "pending": "列出等待确认的分格",
        "sync": "列出其他设备同步过来、等你确认的项目",
        "prompts": "Prompt 技能列表",
        "skills": "技能列表",
        "mcp": "MCP server 列表",
        "status": "分格状态",
        "stop": "中断分格",
        "cancel": "撤回还没送进分格的消息",
        "resume": "恢复被中断的分格",
        "model": "切换分格的模型",
        "account": "切换 CLI 账号",
        "cli": "把分格换成另一种 CLI",
        "verbosity": "镜像详细度",
        "diff": "尚未提交的变更",
        "shipped": "最近上线了什么",
        "update": "更新到已下载的新版本",
        "restart_tools": "重启 Navide 工具服务",
        "reconnect": "让分格重新连上 Navide 工具",
    },
    "ko-KR": {
        "pending": "확인 대기 중인 pane 목록",
        "sync": "다른 기기에서 동기화되어 확인을 기다리는 항목 목록",
        "prompts": "프롬프트 목록",
        "skills": "스킬 목록",
        "mcp": "MCP 서버 목록",
        "status": "pane 상태",
        "stop": "pane 중단",
        "cancel": "아직 pane에 보내지 않은 메시지 철회",
        "resume": "중단된 pane 재개",
        "model": "pane 모델 전환",
        "account": "CLI 계정 전환",
        "cli": "pane을 다른 CLI로 전환",
        "verbosity": "미러링 상세도",
        "diff": "커밋하지 않은 변경 사항",
        "shipped": "최근 배포된 변경",
        "update": "다운로드한 새 버전으로 업데이트",
        "restart_tools": "Navide 도구 서비스 다시 시작",
        "reconnect": "창을 Navide 도구에 다시 연결",
    },
    "es-ES": {
        "pending": "Panes en espera de confirmación",
        "sync": "Elementos sincronizados de otros dispositivos que esperan tu confirmación",
        "prompts": "Lista de prompts",
        "skills": "Lista de skills",
        "mcp": "Lista de servidores MCP",
        "status": "Estado del pane",
        "stop": "Interrumpir el pane",
        "cancel": "Retirar mensajes aún no enviados al pane",
        "resume": "Reanudar un pane interrumpido",
        "model": "Cambiar el modelo del pane",
        "account": "Cambiar la cuenta de la CLI",
        "cli": "Cambiar el pane a otra CLI",
        "verbosity": "Detalle del reflejo",
        "diff": "Cambios sin confirmar",
        "shipped": "Qué se ha publicado últimamente",
        "update": "Instalar la actualización descargada",
        "restart_tools": "Reiniciar el servicio de herramientas de Navide",
        "reconnect": "Reconectar un panel a las herramientas de Navide",
    },
    "fr-FR": {
        "pending": "Lister les panes en attente de confirmation",
        "sync": "Lister les éléments synchronisés depuis d’autres appareils, en attente",
        "prompts": "Liste des prompts",
        "skills": "Liste des skills",
        "mcp": "Liste des serveurs MCP",
        "status": "État du pane",
        "stop": "Interrompre le pane",
        "cancel": "Retirer les messages pas encore envoyés au pane",
        "resume": "Reprendre un pane interrompu",
        "model": "Changer le modèle du pane",
        "account": "Changer le compte de la CLI",
        "cli": "Passer le pane à une autre CLI",
        "verbosity": "Niveau de détail du miroir",
        "diff": "Modifications non validées",
        "shipped": "Ce qui a été mis en production récemment",
        "update": "Installer la mise à jour téléchargée",
        "restart_tools": "Redémarrer le service d’outils de Navide",
        "reconnect": "Reconnecter un panneau aux outils Navide",
    },
    "de-DE": {
        "pending": "Panes auflisten, die auf Bestätigung warten",
        "sync": "Von anderen Geräten synchronisierte Elemente auflisten, die warten",
        "prompts": "Prompt-Liste",
        "skills": "Skill-Liste",
        "mcp": "MCP-Server-Liste",
        "status": "pane-Status",
        "stop": "Das pane unterbrechen",
        "cancel": "Noch nicht an das pane gesendete Nachrichten zurückziehen",
        "resume": "Ein unterbrochenes pane fortsetzen",
        "model": "Das Modell des pane wechseln",
        "account": "Das CLI-Konto wechseln",
        "cli": "Den pane auf eine andere CLI umstellen",
        "verbosity": "Detailgrad der Spiegelung",
        "diff": "Nicht committete Änderungen",
        "shipped": "Was zuletzt ausgeliefert wurde",
        "update": "Das heruntergeladene Update installieren",
        "restart_tools": "Navides Werkzeugdienst neu starten",
        "reconnect": "Einen Bereich neu mit den Navide-Werkzeugen verbinden",
    },
    "pt-BR": {
        "pending": "Panes aguardando confirmação",
        "sync": "Itens sincronizados de outros dispositivos aguardando você",
        "prompts": "Lista de prompts",
        "skills": "Lista de skills",
        "mcp": "Lista de servidores MCP",
        "status": "Status do pane",
        "stop": "Interromper o pane",
        "cancel": "Retirar mensagens ainda não enviadas ao pane",
        "resume": "Retomar um pane interrompido",
        "model": "Trocar o modelo do pane",
        "account": "Trocar a conta da CLI",
        "cli": "Trocar o pane para outra CLI",
        "verbosity": "Detalhe do espelhamento",
        "diff": "Alterações sem commit",
        "shipped": "O que foi entregue recentemente",
        "update": "Instalar a atualização baixada",
        "restart_tools": "Reiniciar o serviço de ferramentas do Navide",
        "reconnect": "Reconectar um painel às ferramentas do Navide",
    },
    "ru-RU": {
        "pending": "Pane, ожидающие подтверждения",
        "sync": "Синхронизированное с других устройств и ждущее подтверждения",
        "prompts": "Список промптов",
        "skills": "Список skills",
        "mcp": "Список серверов MCP",
        "status": "Состояние pane",
        "stop": "Прервать pane",
        "cancel": "Отозвать сообщения, ещё не отправленные в pane",
        "resume": "Возобновить прерванный pane",
        "model": "Сменить модель pane",
        "account": "Сменить аккаунт CLI",
        "cli": "Переключить pane на другую CLI",
        "verbosity": "Подробность зеркалирования",
        "diff": "Незафиксированные изменения",
        "shipped": "Что недавно выпущено",
        "update": "Установить загруженное обновление",
        "restart_tools": "Перезапустить службу инструментов Navide",
        "reconnect": "Переподключить панель к инструментам Navide",
    },
    "vi-VN": {
        "pending": "Liệt kê các pane đang chờ xác nhận",
        "sync": "Liệt kê mục đồng bộ từ thiết bị khác đang chờ bạn xác nhận",
        "prompts": "Danh sách prompt",
        "skills": "Danh sách skill",
        "mcp": "Danh sách máy chủ MCP",
        "status": "Trạng thái pane",
        "stop": "Ngắt pane",
        "cancel": "Rút lại tin nhắn chưa gửi vào pane",
        "resume": "Tiếp tục pane bị ngắt",
        "model": "Đổi mô hình của pane",
        "account": "Đổi tài khoản CLI",
        "cli": "Chuyển pane sang CLI khác",
        "verbosity": "Mức chi tiết khi phản chiếu",
        "diff": "Thay đổi chưa commit",
        "shipped": "Những gì vừa được phát hành",
        "update": "Cài bản cập nhật đã tải",
        "restart_tools": "Khởi động lại dịch vụ công cụ của Navide",
        "reconnect": "Kết nối lại một khung với công cụ Navide",
    },
}
# Errors shown in Navide's channel settings, in the Navide language; the English
# original stays in brackets for lookup (mirror matches "not a forum").
ERROR_STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "topic_rights": "bot 需要是群組管理員並有「管理主題」權限 (not enough rights to create a topic)",
        "not_forum": "這個群組沒有開啟主題功能 (the chat is not a forum)",
        "conflict": "另一個程式也在用這個 bot（409 Conflict: another getUpdates consumer）",
    },
    "en-US": {
        "topic_rights": "The bot must be a group admin with the “Manage topics” permission (not enough rights to create a topic)",
        "not_forum": "Topics are not turned on in this group (the chat is not a forum)",
        "conflict": "Another program is also using this bot (409 Conflict: another getUpdates consumer)",
    },
    "ja-JP": {
        "topic_rights": "bot をグループの管理者にし、「トピックの管理」権限を付与してください (not enough rights to create a topic)",
        "not_forum": "このグループではトピック機能がオンになっていません (the chat is not a forum)",
        "conflict": "別のプログラムもこの bot を使っています（409 Conflict: another getUpdates consumer）",
    },
    "zh-CN": {
        "topic_rights": "bot 需要是群组管理员并拥有“管理话题”权限 (not enough rights to create a topic)",
        "not_forum": "这个群组没有开启话题功能 (the chat is not a forum)",
        "conflict": "另一个程序也在用这个 bot（409 Conflict: another getUpdates consumer）",
    },
    "ko-KR": {
        "topic_rights": "bot이 그룹 관리자이면서 '주제 관리' 권한이 있어야 해요 (not enough rights to create a topic)",
        "not_forum": "이 그룹은 주제 기능이 켜져 있지 않아요 (the chat is not a forum)",
        "conflict": "다른 프로그램도 이 bot을 사용하고 있어요 (409 Conflict: another getUpdates consumer)",
    },
    "es-ES": {
        "topic_rights": "El bot debe ser administrador del grupo con el permiso «Gestionar temas» (not enough rights to create a topic)",
        "not_forum": "Este grupo no tiene activados los temas (the chat is not a forum)",
        "conflict": "Otro programa también está usando este bot (409 Conflict: another getUpdates consumer)",
    },
    "fr-FR": {
        "topic_rights": "Le bot doit être administrateur du groupe avec le droit «\u00a0Gérer les sujets\u00a0» (not enough rights to create a topic)",
        "not_forum": "Les sujets ne sont pas activés dans ce groupe (the chat is not a forum)",
        "conflict": "Un autre programme utilise aussi ce bot (409 Conflict\u00a0: another getUpdates consumer)",
    },
    "de-DE": {
        "topic_rights": "Der bot muss Gruppenadmin mit dem Recht „Themen verwalten“ sein (not enough rights to create a topic)",
        "not_forum": "In dieser Gruppe sind Themen nicht aktiviert (the chat is not a forum)",
        "conflict": "Ein anderes Programm verwendet diesen bot ebenfalls (409 Conflict: another getUpdates consumer)",
    },
    "pt-BR": {
        "topic_rights": "O bot precisa ser administrador do grupo com a permissão “Gerenciar tópicos” (not enough rights to create a topic)",
        "not_forum": "Os tópicos não estão ativados neste grupo (the chat is not a forum)",
        "conflict": "Outro programa também está usando este bot (409 Conflict: another getUpdates consumer)",
    },
    "ru-RU": {
        "topic_rights": "Bot должен быть администратором группы с правом «Управление темами» (not enough rights to create a topic)",
        "not_forum": "В этой группе не включены темы (the chat is not a forum)",
        "conflict": "Этот bot использует ещё одна программа (409 Conflict: another getUpdates consumer)",
    },
    "vi-VN": {
        "topic_rights": "Bot cần là quản trị viên nhóm và có quyền “Quản lý chủ đề” (not enough rights to create a topic)",
        "not_forum": "Nhóm này chưa bật tính năng chủ đề (the chat is not a forum)",
        "conflict": "Một chương trình khác cũng đang dùng bot này (409 Conflict: another getUpdates consumer)",
    },
}


def error_text(lang: str, key: str) -> str:
    return ERROR_STRINGS.get(lang, ERROR_STRINGS["zh-TW"])[key]


# Descriptions earlier builds registered: a command still carrying one is ours to update.
_OLD_COMMAND_DESCRIPTIONS = {"menu": {"快速選單", "Prompt 與技能選單", "Prompts and skills menu", "プロンプトとスキルのメニュー"},
                             "prompts": {"Prompt 清單", "Prompt 列表"}}
# Commands earlier builds registered and this one no longer offers: one still carrying a
# description of ours is removed; worded otherwise it is the user's and stays.
_RETIRED_COMMANDS = {"menu"}
# A flat button list (prompt options, the busy buttons) is laid out a few to a row, so
# labels show whole on a phone; a label too long for a shared row gets its own.
ROW_MAX_BUTTONS = 3
ROW_MAX_CHARS = 24


class OffsetStore(Protocol):
    def get_offset(self, platform: str, account: str, bot_id: str) -> int | None: ...

    def set_offset(self, platform: str, account: str, bot_id: str, offset: int) -> None: ...

    def update_seen(self, platform: str, account: str, bot_id: str, update_id: int) -> bool: ...

    def mark_update_seen(self, platform: str, account: str, bot_id: str, update_id: int) -> None: ...


@dataclass
class TelegramStatus(AdapterStatus):
    # getMe's User.can_manage_bots (Bot API 9.6): Bot Management Mode is on in BotFather,
    # so this bot can create bots through t.me/newbot links. False until getMe answered.
    can_manage_bots: bool = False
    # update_id gaps seen this session: how many updates in all, and when the last one was
    missed_updates: int = 0
    last_missed_at: float | None = None
    # Token rejected: when it was first rejected, and when getMe is asked next (wall clock).
    # Both clear once the token works again; recovered_at then says when that was.
    blocked_at: float | None = None
    next_auth_check_at: float | None = None
    recovered_at: float | None = None


class TelegramApiError(Exception):
    def __init__(self, code: int, description: str, retry_after: float | None = None) -> None:
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description
        self.retry_after = retry_after


class TelegramAdapter:
    # getMe answering sets the identity: the token is accepted even while getUpdates
    # still fails (another poller holds it, 409), so quick add need not wait for ready
    # (it only waits for the first poll, to warn of that conflict).
    identity_confirms_credential = True
    platform = "telegram"
    capabilities = Capabilities(
        threads=True, create_location=True, edit=True, typing=True, buttons=True,
        text_limit=TEXT_LIMITS["telegram"], reply_to=True,
    )
    # Groups allow about 20 messages a minute; the mirror outbox paces to this.
    rate_per_min = 20.0

    def __init__(
        self,
        token: str,
        *,
        account: str = "default",
        base_url: str = DEFAULT_BASE_URL,
        offset_store: OffsetStore | None = None,
        backoff: Callable[[int, float], float] = backoff_delay,
        stall_timeout_s: float = STALL_WATCHDOG_S,
        poll_timeout_s: int = POLL_TIMEOUT_S,
        stable_s: float = READY_STABLE_S,
        auth_recheck_s: float = AUTH_RECHECK_S,
    ) -> None:
        self._token = token.strip()
        redact.add_secret(self._token)
        self.account = account
        self._base = f"{base_url.rstrip('/')}/bot{self._token}"
        # getFile hands back a path to fetch from <base>/file/bot<token>/<file_path>.
        self._file_base = f"{base_url.rstrip('/')}/file/bot{self._token}"
        self.upload_max_bytes = UPLOAD_MAX_BYTES
        self._media_transport: httpx.AsyncBaseTransport | None = None  # tests swap in a mock
        self._offsets = offset_store
        self._backoff = backoff
        self._attempt = 0
        self._stall_timeout_s = stall_timeout_s
        self._poll_timeout_s = poll_timeout_s
        self._stable_s = stable_s
        self._auth_recheck_s = auth_recheck_s
        self.status = TelegramStatus()
        # Receives each ManagedBotUpdated (a bot this one manages was created, re-tokened
        # or changed owner); the manager decides what it means. None: such updates are skipped.
        self.on_managed_bot: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        # Told how many updates were confirmed by someone else (an update_id gap): the
        # manager tells the bot's chats. None: only logged.
        self.on_missed_updates: Callable[[int], Awaitable[None]] | None = None
        self._last_update_at: float | None = None  # wall clock of the latest update since start
        self._last_missed_notice_at: float | None = None
        # Returns the Navide language (one of prompt_skills.LANGUAGES) the "/" menu is described
        # in, read at each session; set by the manager. None: zh-TW.
        self.command_language: Callable[[], str] | None = None
        self.bot_id = self._token.split(":", 1)[0]
        self._limited_until = 0.0  # monotonic: Telegram asked for no more calls before this
        self._client: httpx.AsyncClient | None = None
        self._transport: httpx.AsyncBaseTransport | None = None  # tests swap in a fake network
        # Nothing from Telegram has come back since the last network failure (or since start):
        # quick add reports such a bot as unreachable rather than as a slow answer.
        self.unreachable = True
        # The last getUpdates was refused with 409: another program polls this bot.
        self.conflict = False
        # The session's first getUpdates answered (or was refused): quick add waits for it to
        # tell a bot another program holds from one that is free.
        self.polled = False
        self._task: asyncio.Task[None] | None = None
        self._emit: Emit | None = None
        self._offset: int | None = None
        # chat_id -> {chat_id, title, kind, supports_topics}; feeds the "existing chat" picker.
        self._known_chats: dict[str, dict[str, Any]] = {}

    # --- lifecycle ------------------------------------------------------------

    def token_fingerprint(self) -> str:
        return hashlib.sha256(self._token.encode()).hexdigest()

    async def start(self, emit: Emit) -> None:
        if self._task and not self._task.done():
            return
        self._emit = emit
        # trust_env (httpx's default) picks up a fixed system proxy: HTTP(S)_PROXY, or macOS and
        # Windows proxy settings through urllib.request.getproxies(); a PAC file is resolved
        # by the Host (channels/proxy.py).
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(20.0, read=self._poll_timeout_s + 15.0),
                                         **proxy.client_options(self._transport))
        self.unreachable = True
        self.conflict = False
        self.polled = False
        self.status.lifecycle = "starting"
        self.status.last_error = ""
        self._task = asyncio.create_task(self._run(), name="channels-telegram")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task:
            await cancel_and_wait(task)
        if self._client:
            await self._client.aclose()
            self._client = None
        self.status.lifecycle = "stopped"
        self.status.connected = False

    async def _run(self) -> None:
        self._attempt = 0
        while True:
            try:
                await self._session()
                return
            except asyncio.CancelledError:
                raise
            except ChannelAuthError as exc:
                self.status.lifecycle = "blocked"
                self.status.connected = False
                self.status.last_error = self._redact(str(exc))
                if self.status.blocked_at is None:
                    self.status.blocked_at = time.time()
                log.warning("telegram[%s]: token rejected, polling stopped; checking again every %.0fs: %s",
                            self.account, self._auth_recheck_s, self.status.last_error)
                await self._wait_for_token()
                self.status.blocked_at = None
                self.status.next_auth_check_at = None
                self.status.recovered_at = time.time()
                self.status.lifecycle = "starting"
                self.status.last_error = ""
                self._attempt = 0
                log.info("telegram[%s]: token accepted again; polling restarts", self.account)
                continue
            except Exception as exc:  # noqa: BLE001 — every other failure is transient
                self._attempt += 1
                if isinstance(exc, TelegramApiError) and exc.code == 409:
                    self._attempt = max(self._attempt, CONFLICT_MIN_ATTEMPT)
                    self.conflict = True
                    self.polled = True
                self.status.lifecycle = "recovering"
                self.status.connected = False
                self.status.reconnect_attempts = self._attempt
                self.status.last_error = self._redact(_describe_failure(exc, await self._navide_language()))
                delay = self._backoff(self._attempt, random.random())
                log.info("telegram[%s]: poll failed (%s); retry in %.1fs", self.account,
                         self.status.last_error, delay)
                await asyncio.sleep(delay)

    async def _wait_for_token(self) -> None:
        """Return once getMe answers again, asking every ``_auth_recheck_s``. A rejection
        or a network failure only waits for the next check."""
        while True:
            self.status.next_auth_check_at = time.time() + self._auth_recheck_s
            await asyncio.sleep(self._auth_recheck_s)
            try:
                await self._call("getMe", timeout=GET_ME_TIMEOUT)
                return
            except asyncio.CancelledError:
                raise
            except ChannelAuthError as exc:
                self.status.last_error = self._redact(str(exc))
            except Exception as exc:  # noqa: BLE001 — not an answer either way: wait again
                log.info("telegram[%s]: token check failed (%s); next in %.0fs", self.account,
                         self._redact(_describe_failure(exc)), self._auth_recheck_s)

    async def _add_commands(self) -> None:
        """Add ours to the bot's "/" menu without touching the user's own commands: theirs
        keep their place and wording, and a list that cannot be read is not written. One of
        ours already there (a description this or an earlier build wrote) is reworded in
        place to the Navide language, and a retired one of ours is dropped; a same-named
        command worded otherwise is the user's and is left as is. A failure only loses the
        menu."""
        try:
            current = await self._call("getMyCommands")
            if not isinstance(current, list):
                return
            lang = await self._navide_language()
            ours = {c["command"]: c["description"] for c in bot_commands(lang)}
            updated = [
                {**c, "description": ours[name]}
                if isinstance(c, dict) and (name := str(c.get("command") or "").lower()) in ours
                and c.get("description") in _known_descriptions(name) else c
                for c in current
                if not (isinstance(c, dict) and (name := str(c.get("command") or "").lower()) in _RETIRED_COMMANDS
                        and c.get("description") in _known_descriptions(name))
            ]
            have = {str(c.get("command") or "").lower() for c in current if isinstance(c, dict)}
            missing = [{"command": k, "description": v} for k, v in ours.items() if k not in have]
            if not missing and updated == current:
                return
            await self._call("setMyCommands", {"commands": [*updated, *missing]})
            log.info("telegram: bot commands set (%s); added: %s", lang or "default",
                     ", ".join(c["command"] for c in missing) or "none")
        except Exception as exc:  # noqa: BLE001
            log.info("telegram: updating the bot's commands failed: %s", exc)

    async def refresh_commands(self) -> None:
        """Reword ours in the "/" menu now (the chat language changed); before connecting, the
        connect itself writes them."""
        if self.status.connected:
            await self._add_commands()

    async def _navide_language(self) -> str:
        """The Navide language from ``command_language``; "" (zh-TW) when unset or unreadable."""
        if self.command_language is None:
            return ""
        try:
            return await asyncio.to_thread(self.command_language)
        except Exception as exc:  # noqa: BLE001 — the default wording still works
            log.info("telegram: reading the Navide language failed: %s", exc)
            return ""

    async def _get_me(self) -> dict[str, Any]:
        failures = 0
        while True:
            try:
                return await self._call("getMe", timeout=GET_ME_TIMEOUT)
            except httpx.TransportError as exc:
                failures += 1
                if failures > GET_ME_NETWORK_RETRIES:
                    raise
                log.info("telegram[%s]: getMe failed (%s); retrying now", self.account,
                         self._redact(_describe_failure(exc)))

    async def _session(self) -> None:
        me = await self._get_me()
        username = me.get("username") or ""
        self.status.identity = f"@{username}" if username else str(me.get("id", ""))
        self.status.display_name = str(me.get("first_name") or "")
        self.status.can_manage_bots = me.get("can_manage_bots") is True
        if me.get("id"):
            self.bot_id = str(me["id"])
        await self._call("deleteWebhook", {"drop_pending_updates": False})
        await self._add_commands()
        if self._offsets is not None:
            self._offset = self._offsets.get_offset(self.platform, self.account, self.bot_id)
        self.status.lifecycle = "ready"
        self.status.connected = True
        self.status.last_connected_at = time.time()
        ready_at = time.monotonic()
        first = True
        while True:
            params: dict[str, Any] = {
                # The first poll answers at once: whether another program holds the bot shows now.
                "timeout": 0 if first else self._poll_timeout_s,
                # managed_bot only ever arrives for a bot in Bot Management Mode.
                "allowed_updates": ["message", "callback_query", "managed_bot"],
            }
            if self._offset is not None:
                params["offset"] = self._offset
            try:
                updates = await asyncio.wait_for(
                    self._call("getUpdates", params), timeout=self._stall_timeout_s
                )
            except asyncio.TimeoutError as exc:
                raise RuntimeError("getUpdates stalled; restarting") from exc
            first = False
            self.conflict = False
            self.polled = True
            # A session that stayed up (ReceiveLoop's rule): the next failure is a fresh
            # drop, not one more in a series. A shorter one keeps backing off.
            if time.monotonic() - ready_at >= self._stable_s:
                self._attempt = 0
            self.status.lifecycle = "ready"
            self.status.connected = True
            self.status.reconnect_attempts = 0
            self.status.last_error = ""
            for update in updates or []:
                uid = int(update.get("update_id", 0))
                log.info("telegram[%s]: update %d %s", self.account, uid, _describe_update(update))
                if self._offset is not None and uid > self._offset:
                    await self._missed(uid - self._offset, self._offset, uid)
                self._last_update_at = time.time()
                # Handled before a crash that came ahead of the offset write: only move past it.
                if self._offsets is not None and self._offsets.update_seen(
                        self.platform, self.account, self.bot_id, uid):
                    log.info("telegram[%s]: update %d already handled; skipped", self.account, uid)
                else:
                    try:
                        await self._handle_update(update)
                    except Exception:  # noqa: BLE001 — one bad update must not stop polling
                        log.exception("telegram: update %s failed", uid)
                    if self._offsets is not None:
                        self._offsets.mark_update_seen(self.platform, self.account, self.bot_id, uid)
                self._offset = uid + 1
                if self._offsets is not None:
                    self._offsets.set_offset(self.platform, self.account, self.bot_id, self._offset)

    async def _missed(self, count: int, expected: int, got: int) -> None:
        """update_ids are sequential per bot: a jump past the stored offset means ``count``
        updates were confirmed by another consumer of this token (or expired after 24 h).
        Always logged and counted; the chats are told only right after a recent update (a
        week's silence makes the next id random) and at most once per MISSED_NOTICE_EVERY_S."""
        now = time.time()
        log.warning("telegram[%s]: update_id jumped from %d to %d: %d update(s) never reached Navide",
                    self.account, expected, got, count)
        self.status.missed_updates += count
        self.status.last_missed_at = now
        if self.on_missed_updates is None:
            return
        if self._last_update_at is None or now - self._last_update_at > MISSED_NOTICE_RECENT_S:
            return
        if self._last_missed_notice_at is not None and now - self._last_missed_notice_at < MISSED_NOTICE_EVERY_S:
            return
        self._last_missed_notice_at = now
        try:
            await self.on_missed_updates(count)
        except Exception:  # noqa: BLE001 — telling the chats must not stop polling
            log.exception("telegram[%s]: reporting missed updates failed", self.account)

    # --- inbound --------------------------------------------------------------

    async def _handle_update(self, update: dict[str, Any]) -> None:
        managed = update.get("managed_bot")
        if managed:
            if self.on_managed_bot is not None:
                await self.on_managed_bot(managed)
            return
        cb = update.get("callback_query")
        if cb:
            msg = cb.get("message") or {}
            chat = msg.get("chat") or {}
            self._remember_chat(chat)
            try:
                await self._call("answerCallbackQuery", {"callback_query_id": cb.get("id")})
            except Exception:  # noqa: BLE001 — cosmetic (stops the button spinner)
                pass
            await self._deliver(
                chat=chat, sender=cb.get("from") or {}, text="", thread=_thread_of(msg),
                message_id=f"cb:{cb.get('id')}", ts=time.time(),
                callback_data=str(cb.get("data") or ""),
            )
            return
        msg = update.get("message")
        if not msg:
            return
        chat = msg.get("chat") or {}
        self._remember_chat(chat)
        text = msg.get("text") or msg.get("caption") or _rich_message_text(msg) or _content_text(msg)
        attachments = _attachments(msg)
        if (msg.get("from") or {}).get("is_bot"):
            log.info("telegram[%s]: message %s dropped: sent by a bot", self.account, msg.get("message_id"))
            return
        unsupported = ""
        if not (text or attachments):
            # Only its field names are logged, never its content.
            unsupported = next((k for k in UNSUPPORTED_KINDS if k in msg), "")
            log.info("telegram[%s]: message %s dropped: unsupported content (fields: %s)%s", self.account,
                     msg.get("message_id"), ",".join(sorted(msg)), "; the chat is told" if unsupported else "")
            if not unsupported:
                return  # a service message (a pin, a member joining, ...): nobody sent it to a pane
        # Sent on behalf of a chat (a channel, an anonymous admin): ``from`` is a stand-in
        # that names no one, so the message carries no sender id the gate could admit.
        sender_chat = msg.get("sender_chat")
        sender = {"first_name": sender_chat.get("title") or ""} if sender_chat else msg.get("from") or {}
        await self._deliver(
            chat=chat, sender=sender, text=text, thread=_thread_of(msg),
            message_id=f"{chat.get('id')}:{msg.get('message_id')}",
            ts=float(msg.get("date") or time.time()),
            reply_to_id=str((msg.get("reply_to_message") or {}).get("message_id") or ""),
            reply_quote=_reply_quote(msg, self.bot_id), attachments=attachments,
            unsupported_kind=unsupported,
        )

    async def _deliver(
        self, *, chat: dict[str, Any], sender: dict[str, Any], text: str, thread: str,
        message_id: str, ts: float, callback_data: str = "", reply_to_id: str = "",
        reply_quote: tuple[str, str, str, bool] = ("", "", "", False),
        attachments: list[InboundAttachment] | None = None, unsupported_kind: str = "",
    ) -> None:
        self.status.last_inbound_at = time.time()
        if self._emit is None:
            return
        await self._emit(InboundMessage(
            platform=self.platform, account=self.account, chat_id=str(chat.get("id", "")),
            thread_id=thread, sender_id=str(sender.get("id", "")), sender_name=_display_name(sender),
            text=text, message_id=message_id, is_direct=chat.get("type") == "private", ts=ts,
            callback_data=callback_data, reply_to_id=reply_to_id,
            reply_to_text=reply_quote[0], reply_to_sender=reply_quote[1],
            reply_to_sender_id=reply_quote[2], reply_to_self=reply_quote[3],
            attachments=attachments or [], unsupported_kind=unsupported_kind,
            sender_username=str(sender.get("username") or ""),
            sender_display=" ".join(str(p) for p in (sender.get("first_name"), sender.get("last_name")) if p),
        ))

    def _remember_chat(self, chat: dict[str, Any]) -> None:
        cid = chat.get("id")
        if cid is None:
            return
        title = chat.get("title") or chat.get("username") or chat.get("first_name") or str(cid)
        self._known_chats[str(cid)] = {
            "chat_id": str(cid), "title": title, "kind": chat.get("type") or "",
            "supports_topics": bool(chat.get("is_forum")),
        }

    def known_locations(self) -> list[dict[str, Any]]:
        return list(self._known_chats.values())

    def link_url(self, code: str, target: str) -> str:
        """Deep link that sends ``/start <code>`` (https://core.telegram.org/bots/features#deep-linking)."""
        username = self.status.identity[1:] if self.status.identity.startswith("@") else ""
        if not username:
            return ""
        return f"https://t.me/{username}?{'startgroup' if target == 'group' else 'start'}={code}"

    async def managed_bot_token(self, bot_user_id: int) -> str:
        """The token of bot ``bot_user_id``, which this bot manages (getManagedBotToken)."""
        token = str(await self._call("getManagedBotToken", {"user_id": bot_user_id}) or "")
        if not token:
            raise TelegramApiError(0, "getManagedBotToken returned no token")
        redact.add_secret(token)
        return token

    # --- outbound -------------------------------------------------------------

    def _target(self, loc: Location) -> dict[str, Any]:
        params: dict[str, Any] = {"chat_id": loc.chat_id}
        if loc.thread_id and loc.thread_id != GENERAL_TOPIC_ID:
            params["message_thread_id"] = int(loc.thread_id)
        return params

    async def send_text(
        self, loc: Location, text: str, *, buttons: list[tuple[str, str]] | None = None,
        reply_to: str = "", plain: bool = False,
    ) -> list[str]:
        """``plain``: no parse_mode, so the text shows exactly as given."""
        ids: list[str] = []
        chunks = chunk_text(text, self.capabilities.text_limit) or [text or "…"]
        for i, chunk in enumerate(chunks):
            params = self._target(loc)
            if reply_to and i == 0:
                # Quote the message; still send if it was deleted meanwhile.
                params["reply_parameters"] = {"message_id": int(reply_to), "allow_sending_without_reply": True}
            if buttons and i == len(chunks) - 1:
                params["reply_markup"] = self._keyboard(self._button_rows(buttons))
            if plain:
                result = await self._send_call("sendMessage", {**params, "text": chunk})
            else:
                result = await self._send_rich("sendMessage", params, chunk)
            ids.append(str(result.get("message_id", "")))
        return ids

    def written_after(self, message_id: str, msg: InboundMessage) -> bool | None:
        """adapter_runtime.OrderedAdapter: Telegram orders a chat's messages by id
        (https://core.telegram.org/api/updates); ``date`` has whole seconds only."""
        return number_after(message_id, msg.message_id.rpartition(":")[2])

    async def edit_text(self, loc: Location, message_id: str, text: str, *, wait: bool = True) -> None:
        """``wait`` False: under a rate limit it raises (``retry_after``) instead of waiting it out."""
        params = {"chat_id": loc.chat_id, "message_id": int(message_id)}
        text = text[: self.capabilities.text_limit]
        try:
            await self._send_rich("editMessageText", params, text, wait)
        except ChannelSendError as exc:
            if "message is not modified" in str(exc).lower():
                return
            raise

    @staticmethod
    def _button_rows(buttons: list[tuple[str, str]]) -> list[list[tuple[str, str]]]:
        if relay.one_per_row(buttons):
            # A permission card's buttons (更多選項 swaps them): one to a row, as the card reads.
            return [[button] for button in buttons]
        rows: list[list[tuple[str, str]]] = []
        for label, data in buttons:
            row = rows[-1] if rows else None
            if (row is not None and len(row) < ROW_MAX_BUTTONS
                    and sum(len(lb) for lb, _ in row) + len(label) <= ROW_MAX_CHARS):
                row.append((label, data))
            else:
                rows.append([(label, data)])
        return rows

    @staticmethod
    def _keyboard(rows: list[list[tuple[str, str]]]) -> dict[str, Any]:
        return {"inline_keyboard": [[{"text": label, "callback_data": data} for label, data in row] for row in rows]}

    async def edit_buttons(self, loc: Location, message_id: str, buttons: list[tuple[str, str]]) -> None:
        """Replace the message's buttons only (a multi-select question's ticks)."""
        params = {"chat_id": loc.chat_id, "message_id": int(message_id),
                  "reply_markup": self._keyboard(self._button_rows(buttons))}
        try:
            await self._call("editMessageReplyMarkup", params)
        except TelegramApiError as exc:
            if "message is not modified" in exc.description.lower():
                return
            raise

    async def send_menu(self, loc: Location, text: str, rows: list[list[tuple[str, str]]]) -> str:
        """One message carrying ``rows`` of buttons (the quick menu); its id."""
        params = {**self._target(loc), "reply_markup": self._keyboard(rows)}
        result = await self._send_rich("sendMessage", params, text[: self.capabilities.text_limit])
        return str(result.get("message_id", ""))

    async def edit_menu(self, loc: Location, message_id: str, text: str, rows: list[list[tuple[str, str]]]) -> None:
        params = {"chat_id": loc.chat_id, "message_id": int(message_id), "reply_markup": self._keyboard(rows)}
        try:
            await self._send_rich("editMessageText", params, text[: self.capabilities.text_limit])
        except ChannelSendError as exc:
            if "message is not modified" in str(exc).lower():
                return
            raise

    async def send_typing(self, loc: Location) -> None:
        await self._send_call("sendChatAction", {**self._target(loc), "action": "typing"}, wait=False)

    async def create_location(self, chat_id: str, title: str) -> Location:
        try:
            result = await self._send_call(
                "createForumTopic", {"chat_id": chat_id, "name": (title or "Navide")[:128]}
            )
        except ChannelSendError as exc:
            low = str(exc).lower()
            if "not enough rights" in low or "not_enough_rights" in low:
                raise ChannelSendError(error_text(await self._navide_language(), "topic_rights")) from exc
            if "not a forum" in low:
                raise ChannelSendError(error_text(await self._navide_language(), "not_forum")) from exc
            raise
        thread = str(result.get("message_thread_id", ""))
        return Location(self.platform, self.account, str(chat_id), thread, result.get("name") or title)

    async def _send_rich(self, method: str, params: dict[str, Any], markdown: str,
                         wait: bool = True) -> dict[str, Any]:
        """Send as HTML; on a markup parse error resend the plain text."""
        try:
            return await self._send_call(
                method, {**params, "text": markdown_to_telegram_html(markdown), "parse_mode": "HTML"}, wait
            )
        except ChannelSendError as exc:
            if not is_telegram_parse_error(str(exc)):
                raise
            return await self._send_call(method, {**params, "text": markdown}, wait)

    def _rate_limited(self, method: str, retry_after: float | None) -> float:
        """How long to wait on a 429. Logged once per wait, however many calls run into it."""
        wait_s = min(retry_after or 1.0, RETRY_AFTER_CAP_S)
        now = time.monotonic()
        if now >= self._limited_until:
            log.warning("telegram: rate limited: %s, waiting %.0fs", method, wait_s)
        self._limited_until = max(self._limited_until, now + wait_s)
        return wait_s

    async def _send_call(self, method: str, params: dict[str, Any], wait: bool = True) -> Any:
        """``wait`` False: a call that yields to the others. While the bot is rate limited it
        is not made; it raises with the seconds left."""
        connect_failures = 0
        while True:
            left = self._limited_until - time.monotonic()
            if not wait and left > 0:
                raise ChannelSendError("rate limited", retryable=True, retry_after=left)
            try:
                return await self._call(method, params)
            except TelegramApiError as exc:
                if exc.code == 429:
                    wait_s = self._rate_limited(method, exc.retry_after)
                    if wait:
                        await asyncio.sleep(wait_s)
                    continue
                raise ChannelSendError(exc.description, refused=refused(exc.code)) from exc
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                # The request never left: safe to retry.
                connect_failures += 1
                if connect_failures > SEND_CONNECT_RETRIES:
                    raise ChannelSendError(self._redact(f"connect failed: {exc}"), retryable=True) from exc
                await asyncio.sleep(0.5 * connect_failures)
            except ChannelAuthError as exc:
                raise ChannelSendError(str(exc), refused=True) from exc
            except httpx.HTTPError as exc:
                raise ChannelSendError(self._redact(f"{type(exc).__name__}: {exc}")) from exc

    # --- media ----------------------------------------------------------------

    async def download(self, att: InboundAttachment, dest: Path, max_bytes: int) -> int:
        """getFile, then fetch the path it names. The Bot API serves at most 20 MB this way.
        Both steps share the tries; the path, once known, is not asked for again."""
        url = ""

        async def once(answer_s: float) -> int:
            nonlocal url
            url = url or await self._file_url(att, max_bytes, answer_s)
            return await download_once(client, url, dest, max_bytes, answer_s)

        async with media_client(self._media_transport) as client:
            return await download_in_tries(once, dest, f"telegram[{self.account}]")

    async def _file_url(self, att: InboundAttachment, max_bytes: int, answer_s: float) -> str:
        try:
            async with asyncio.timeout(answer_s):
                info = await self._call("getFile", {"file_id": att.ref}) or {}
        except (httpx.HTTPError, TimeoutError) as exc:
            raise download_error(exc) from None
        except TelegramApiError as exc:
            raise download_refused(exc.code, self._redact(unquote(exc.description))) from None
        except ChannelAuthError as exc:
            raise DownloadError(self._redact(unquote(str(exc))), type(exc).__name__, again=False) from None
        # getFile reports the size: refuse before fetching anything.
        if isinstance(info.get("file_size"), int) and info["file_size"] > max_bytes:
            raise MediaTooLarge(f"{info['file_size']} bytes")
        file_path = str(info.get("file_path") or "")
        # A local-mode Bot API server answers with a path on its own disk: never fetched.
        if not file_path or file_path.startswith("/") or ".." in file_path.split("/"):
            raise ChannelSendError("unusable file_path")
        return f"{self._file_base}/{file_path}"

    async def send_file(self, loc: Location, fh: BinaryIO, filename: str,
                        caption: Caption | None = None) -> list[str]:
        """A picture goes as a photo and a video as a video, so the chat shows them
        inline; anything else, or one Telegram refuses that way, as a document."""
        data = {key: str(value) for key, value in self._target(loc).items()}
        if caption is not None:
            # Plain text: no parse_mode, so nothing in a title can fail to parse.
            data["caption"] = caption.plain()[:CAPTION_LIMIT]
        content = await asyncio.to_thread(fh.read)
        ext = os.path.splitext(filename)[1].lower()
        inline = (("sendPhoto", "photo") if ext in PHOTO_EXTENSIONS and len(content) <= PHOTO_MAX_BYTES
                  else ("sendVideo", "video") if ext in VIDEO_EXTENSIONS else None)
        if inline is not None:
            try:
                extra = {"supports_streaming": "true"} if inline[0] == "sendVideo" else {}
                return await self._upload(inline[0], inline[1], {**data, **extra}, io.BytesIO(content), filename)
            except ChannelSendError as exc:
                # A timeout or a dropped connection after the upload left may have delivered it:
                # sending it again as a document could post it twice.
                cause = exc.__cause__
                if isinstance(cause, httpx.HTTPError) and not isinstance(cause, (httpx.ConnectError,
                                                                                  httpx.ConnectTimeout)):
                    raise
                log.info("telegram: %s refused %s, sending it as a document: %s", inline[0],
                         redact.redact_failure(filename), redact.redact_failure(str(exc)))
        return await self._upload("sendDocument", "document", data, io.BytesIO(content), filename)

    async def send_photo(self, loc: Location, fh: BinaryIO, filename: str) -> list[str]:
        """Post the already-open PNG ``fh`` as an inline photo (a report's first figure)."""
        data = {key: str(value) for key, value in self._target(loc).items()}
        return await self._upload("sendPhoto", "photo", data, fh, filename)

    async def _upload(self, method: str, field: str, data: dict[str, str], fh: BinaryIO,
                      filename: str) -> list[str]:
        content = await asyncio.to_thread(fh.read)
        async with media_client(self._media_transport) as client:
            for _attempt in range(3):
                try:
                    resp = await client.post(f"{self._base}/{method}", data=data,
                                             files={field: (filename, content)})
                except httpx.HTTPError as exc:
                    raise ChannelSendError(self._redact(str(exc))) from exc
                try:
                    body = resp.json()
                except ValueError:
                    body = {"ok": False, "description": f"HTTP {resp.status_code}"}
                if body.get("ok"):
                    return [str((body.get("result") or {}).get("message_id", ""))]
                retry_after = (body.get("parameters") or {}).get("retry_after")
                if body.get("error_code") == 429 and retry_after is not None:
                    await asyncio.sleep(self._rate_limited(method, float(retry_after)))
                    continue
                break
        raise ChannelSendError(str(body.get("description") or f"HTTP {resp.status_code}"))

    # --- transport ------------------------------------------------------------

    def _redact(self, text: str) -> str:
        # The token is part of every request URL; keep it out of status and logs.
        return text.replace(self._token, "***") if self._token else text

    async def _call(self, method: str, params: dict[str, Any] | None = None,
                    timeout: httpx.Timeout | None = None) -> Any:
        client = self._client
        own = client is None
        if own:
            client = httpx.AsyncClient(timeout=20.0, **proxy.client_options(self._transport))
        try:
            try:
                resp = await client.post(f"{self._base}/{method}", json=params or {},
                                         timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT)
            except httpx.TransportError:
                self.unreachable = True
                raise
            self.unreachable = False
        finally:
            if own:
                await client.aclose()
        try:
            body = resp.json()
        except ValueError:
            body = {}  # not Telegram's answer but a page from something in between: its status only
        if body.get("ok"):
            return body.get("result")
        code = int(body.get("error_code") or resp.status_code)
        desc = str(body.get("description") or f"HTTP {resp.status_code}")
        if code in (401, 404) or (code == 403 and method in ("getMe", "getUpdates")):
            raise ChannelAuthError(f"Telegram rejected the bot token ({code}: {desc})")
        retry_after = (body.get("parameters") or {}).get("retry_after")
        err = TelegramApiError(code, desc, float(retry_after) if retry_after is not None else None)
        if code == 429 and method == "getUpdates":
            await asyncio.sleep(min(err.retry_after or 1.0, RETRY_AFTER_CAP_S))
            return []
        raise err


def bot_commands(lang: str) -> list[dict[str, str]]:
    """BOT_COMMANDS described in ``lang``; an unknown language falls back to zh-TW."""
    texts = BOT_COMMAND_DESCRIPTIONS.get(lang) or BOT_COMMAND_DESCRIPTIONS["zh-TW"]
    return [{"command": c["command"], "description": texts[c["command"]]} for c in BOT_COMMANDS]


def _known_descriptions(command: str) -> set[str]:
    """Every description Navide has given ``command``, in any language or earlier build."""
    return ({t[command] for t in BOT_COMMAND_DESCRIPTIONS.values() if command in t}
            | _OLD_COMMAND_DESCRIPTIONS.get(command, set()))


def create_adapter(config: dict[str, Any], secret: dict[str, Any], *, store: OffsetStore | None = None) -> TelegramAdapter:
    token = str(secret.get("token") or "").strip()
    if not token:
        raise ValueError("missing bot token")
    # A self-hosted Bot API server (https://github.com/tdlib/telegram-bot-api) may replace the public one.
    base_url = str(config.get("api_base") or "").strip() or DEFAULT_BASE_URL
    parsed = urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"api_base must be an http(s) URL, got {base_url!r}")
    return TelegramAdapter(
        token, account=str(config.get("account") or "default"), base_url=base_url, offset_store=store
    )


def _thread_of(msg: dict[str, Any]) -> str:
    # Only forum topic messages carry a meaningful thread; General (id 1) has no flag.
    if msg.get("is_topic_message") and msg.get("message_thread_id") is not None:
        return str(msg["message_thread_id"])
    return ""


def _attachments(msg: dict[str, Any]) -> list[InboundAttachment]:
    """The files a Message carries: the largest size of a photo, plus one file kind."""
    found: list[InboundAttachment] = []
    sizes = msg.get("photo") or []
    if sizes:
        best = sizes[-1]  # PhotoSize array, smallest first
        found.append(InboundAttachment("photo", "", best.get("file_size"), "image/jpeg", str(best.get("file_id", ""))))
    for kind in _FILE_KINDS:
        obj = msg.get(kind)
        if isinstance(obj, dict) and obj.get("file_id"):
            found.append(InboundAttachment(kind, str(obj.get("file_name") or ""), obj.get("file_size"),
                                           str(obj.get("mime_type") or ""), str(obj["file_id"])))
            break
    return found


def _content_text(msg: dict[str, Any]) -> str:
    """A contact, venue, location or sticker as a line of text for the pane; "" otherwise.
    A contact keeps its phone number: the user sent it to their own pane."""
    contact = msg.get("contact")
    if isinstance(contact, dict):
        name = " ".join(str(p) for p in (contact.get("first_name"), contact.get("last_name")) if p)
        return " ".join(p for p in ("[Contact]", name, str(contact.get("phone_number") or "")) if p)
    venue = msg.get("venue")
    if isinstance(venue, dict):
        where = venue.get("location") or {}
        coords = f"({where.get('latitude')}, {where.get('longitude')})" if where else ""
        return " ".join(p for p in ("[Venue]", str(venue.get("title") or ""), str(venue.get("address") or ""),
                                    coords) if p)
    location = msg.get("location")
    if isinstance(location, dict):
        return f"[Location] {location.get('latitude')}, {location.get('longitude')}"
    sticker = msg.get("sticker")
    if isinstance(sticker, dict):
        return " ".join(p for p in ("[Sticker]", str(sticker.get("emoji") or "")) if p)
    return ""


def _rich_message_text(msg: dict[str, Any]) -> str:
    """A rich message (Bot API 10.1) as plain text: clients send a message with a list or a
    table this way, with no ``text`` at all. Markdown-like, so the pane still sees headings,
    list labels, tables and quotes; media blocks give their captions, not their files."""
    rich = msg.get("rich_message")
    if not isinstance(rich, dict):
        return ""
    return _rich_blocks(rich.get("blocks")).strip()


def _rich_text(value: Any) -> str:
    """A RichText: a string, a list of RichText, or an object wrapping one."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_rich_text(part) for part in value)
    if not isinstance(value, dict):
        return ""
    kind = value.get("type")
    if kind == "custom_emoji":
        return str(value.get("alternative_text") or "")
    if kind == "mathematical_expression":
        return str(value.get("expression") or "")
    if kind == "button":
        return _rich_text((value.get("button") or {}).get("text"))
    inner = _rich_text(value.get("text"))
    url = value.get("url")
    if kind == "url" and isinstance(url, str) and url and url != inner:
        return f"{inner} ({url})" if inner else url
    return inner


def _rich_caption(caption: Any) -> str:
    """A media block's RichBlockCaption (text and credit), or a table's plain RichText."""
    if not isinstance(caption, dict) or "type" in caption:
        return _rich_text(caption)
    text, credit = _rich_text(caption.get("text")), _rich_text(caption.get("credit"))
    return f"{text} — {credit}" if text and credit else text or credit


def _quoted(body: str, credit: str) -> str:
    lines = [*body.split("\n"), *([f"— {credit}"] if credit else [])] if body or credit else []
    return "\n".join(f"> {line}" for line in lines)


def _rich_blocks(blocks: Any) -> str:
    if not isinstance(blocks, list):
        return ""
    return "\n".join(part for part in (_rich_block(b) for b in blocks if isinstance(b, dict)) if part)


def _rich_block(block: dict[str, Any]) -> str:
    kind = block.get("type")
    text = _rich_text(block.get("text"))
    if kind == "heading":
        size = block.get("size")
        size = size if isinstance(size, int) and 1 <= size <= 6 else 1
        return f"{'#' * size} {text}" if text else ""
    if kind == "pre":
        return f"```{block.get('language') or ''}\n{text}\n```"
    if kind == "divider":
        return "---"
    if kind == "mathematical_expression":
        return str(block.get("expression") or "")
    if kind == "list":
        lines = []
        for item in block.get("items") or []:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or "")
            body = _rich_blocks(item.get("blocks")).split("\n")
            lines.append(f"{label} {body[0]}".strip())
            lines.extend(f"  {line}" for line in body[1:])
        return "\n".join(lines)
    if kind == "table":
        rows = [" | ".join(_rich_text(cell.get("text")) if isinstance(cell, dict) else "" for cell in row)
                for row in block.get("cells") or [] if isinstance(row, list)]
        return "\n".join(part for part in (*rows, _rich_caption(block.get("caption"))) if part)
    if kind in ("blockquote", "expandable_blockquote", "pullquote"):
        # expandable_blockquote carried ``text`` before Bot API 10.5 and ``blocks`` since.
        body = _rich_blocks(block["blocks"]) if "blocks" in block else text
        return _quoted(body, _rich_text(block.get("credit")))
    if kind == "details":
        return "\n".join(part for part in (_rich_text(block.get("summary")), _rich_blocks(block.get("blocks")))
                         if part)
    if kind == "buttons":
        return " | ".join(t for t in (_rich_text((b or {}).get("text")) for b in block.get("buttons") or []
                                      if isinstance(b, dict)) if t)
    # Paragraph, footer, media (caption only), collage, slideshow, and kinds added later.
    parts = (text, _rich_blocks(block.get("blocks")), _rich_caption(block.get("caption")))
    return "\n".join(part for part in parts if part)


def _display_name(user: dict[str, Any]) -> str:
    return user.get("username") or " ".join(
        p for p in (user.get("first_name"), user.get("last_name")) if p
    ) or str(user.get("id", ""))


def _reply_quote(msg: dict[str, Any], bot_id: str) -> tuple[str, str, str, bool]:
    """(quoted text, its sender's name, id, written by this bot) for a native reply; the
    part the user selected wins."""
    reply = msg.get("reply_to_message") or {}
    # A forum topic's messages all "reply" to the topic's creation message.
    if not reply or reply.get("forum_topic_created") or (
            msg.get("is_topic_message") and reply.get("message_id") == msg.get("message_thread_id")):
        return "", "", "", False
    text = ((msg.get("quote") or {}).get("text") or reply.get("text") or reply.get("caption")
            or _rich_message_text(reply))
    if not text:
        return "", "", "", False
    author, own = _content_author(reply)
    author_id = str(author.get("id") or "")
    is_self = own and bool(author_id) and author_id == bot_id
    return str(text), _display_name(author) if author else "", author_id, is_self


# ``from`` ids that stand for many people: anonymous group admins, channel posts and
# Telegram's service account. They identify no one, so they are never a quote's author.
SHARED_SENDER_IDS = {int(i) for i in TELEGRAM_SHARED_SENDER_IDS}


def _content_author(reply: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """(who wrote the replied-to message's words, whether it is ``from`` itself).

    A forward's ``from`` is whoever forwarded it, so the origin user is the author, and an
    origin with no user id (hidden user, chat, channel) has none. A message sent on behalf
    of a chat (``sender_chat``) or by a shared id has none either. No author means the
    manager will not quote it.
    """
    origin = reply.get("forward_origin")
    if origin is not None:
        return (origin.get("sender_user") or {}) if origin.get("type") == "user" else {}, False
    if reply.get("forward_from") is not None:
        return reply.get("forward_from") or {}, False
    if reply.get("forward_date") is not None or reply.get("sender_chat"):
        return {}, False
    author = reply.get("from") or {}
    if author.get("id") in SHARED_SENDER_IDS:
        return {}, False
    return author, True


def _describe_update(update: dict[str, Any]) -> str:
    """What an update is, for the log: its kind, a hash of its chat and the message id,
    never its text or the chat id itself."""
    for kind in ("message", "callback_query", "managed_bot"):
        body = update.get(kind)
        if body is None:
            continue
        msg = (body.get("message") or {}) if kind == "callback_query" else body
        chat = (msg.get("chat") or {}).get("id") if isinstance(msg, dict) else None
        mid = msg.get("message_id") if isinstance(msg, dict) else None
        chat_part = f" chat={chat_hash(str(chat))}" if chat is not None else ""
        mid_part = f" message={mid}" if mid is not None else ""
        return f"{kind}{chat_part}{mid_part}"
    return "other"


def _describe_failure(exc: Exception, lang: str = "") -> str:
    if isinstance(exc, TelegramApiError) and exc.code == 409:
        return error_text(lang, "conflict")
    # httpx's timeouts often carry no message: the class name alone, not "ConnectTimeout: ".
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
