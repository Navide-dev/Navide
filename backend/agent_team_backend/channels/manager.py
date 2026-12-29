"""ChannelManager: owns every chat-platform connection and both message pipelines.

One manager per backend process (OpenClaw's Gateway model): a bot token can
have only one consumer, so connections can never follow panes around.

Inbound:  dedup -> sender gate (allowlist by sender id; DM strangers get a
          pairing code, group strangers are dropped) -> binding lookup ->
          stop words interrupt the pane -> delivery through the same seam
          cli_send uses (``_dispatch_delivery``).
Outbound: after a message is injected into pane P, the first ``turn_complete``
          activity for P goes back to P's bound location. Replies never pick
          their own destination: an MSG block addressed to a chat sender
          ("telegram:alice") only narrows what is posted to the blocks' bodies.

Everything that touches the rest of the backend goes through ``Seams`` so the
pipeline is testable with fakes; ``default_seams()`` wires the real ones.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import inspect
import io
import json
import logging
import math
import os
import re
import secrets
import time
import unicodedata
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence
from urllib.parse import quote

from . import account_menu, app_update, cli_menu, group_chat_bridge, held, inbound, media, model_menu, notice_actions, notice_buttons, notice_text, notices, outgoing, pdf, plugin_cmds, prompt_action, quick_menu, redact, relay, report, resend, secret_values, share_cmds, shipped_cmds, status_card, sync_menu, wake
from .. import error_ledger, login_panes, pane_model_queue, prompt_skills
from ..db_executor import run_in_db_thread
from . import outbound
from .outbound import OutboundRetry
from .group_chat_bridge import GroupChatBridge
from .mirror import (
    parse_command as parse_mirror_command,
    Mirror, chat_text, normalize_verbosity, result_text, shows, source_chat, source_pane, status_word,
)
from .base import (RETRY_AFTER_CAP_S, ChannelAdapter, ChannelSendError, InboundMessage, Location, MediaTooLarge,
                   is_shared_sender)
from .pairing import LinkInvites, SenderGate, normalize_code, parse_link_code
from .registry import PLATFORMS, all_platforms, is_plugin_platform, load_module, plugin_platform
from .store import (
    DEFAULT_ACCOUNT, DEFAULT_VERBOSITY, GROUP_CHAT_PANE_PREFIX, VERBOSITIES, Binding, ChannelStore, LocationTaken,
    PairingRequest,
)
from .text import chunk_for, msg_blocks, strip_msg_markers

log = logging.getLogger(__name__)

STOP_WORDS = {"stop", "停止", "/stop", "esc"}
CANCEL_WORDS = {"/cancel"}
RESUME_WORDS = {"/resume"}
# The busy acknowledgement's and the stop reply's buttons; a press is handled exactly as
# the typed command.
CANCEL_CALLBACK = "nv4:cancel"
STOP_CALLBACK = "nv4:stop"
RESUME_CALLBACK = "nv4:resume"
PROMPTS_CALLBACK = "nv4:prompts"
SKILLS_CALLBACK = "nv4:skills"
MCP_CALLBACK = "nv4:mcp"
WAKE_CALLBACK = "nv4:wake"
WAKE_WORDS = {"/wake"}
# Mattermost's client takes a leading "/" for one of its own slash commands and, finding no
# "wake" among them, never posts the message; it has no buttons either. So there the bare word
# wakes too, and is what the hint names.
MATTERMOST_WAKE_WORD = "wake"
# A binding outlives its pane (store.park): the chat can start a new conversation in the same
# CLI and workspace when the old one cannot be resumed, or unlink the chat for good, asked
# once more first. The keep button only answers; it has no typed form.
FRESH_CALLBACK = "nv4:wake-new"
FRESH_WORDS = {"/wake_new"}
UNLINK_CALLBACK = "nv4:unlink"
UNLINK_WORDS = {"/unlink"}
UNLINK_CONFIRM_CALLBACK = "nv4:unlink-yes"
UNLINK_CONFIRM_WORDS = {"/unlink_confirm"}
UNLINK_KEEP_CALLBACK = "nv4:unlink-keep"
# The critical-memory notice's button (resource_monitor, S5): reclaim the idle panes. Pressed
# only; nothing is reclaimed unless the user presses it.
RESOURCE_RECLAIM_CALLBACK = "nv4:res-reclaim"
# Pressing it first asks in place, "close N idle panes now?"; only OK reclaims.
RESOURCE_RECLAIM_YES_CALLBACK = "nv4:res-reclaim-yes"
RESOURCE_RECLAIM_NO_CALLBACK = "nv4:res-reclaim-no"
# A CLI account's sign-in notice's button (identity_notice): ask the Navide window to open that
# account's sign-in. Pressed only; "<prefix><agent>:<profile id>".
RELOGIN_CALLBACK_PREFIX = "nv4:relogin:"
#: A change-confirmation card's button: "nv4:cg:<single-use token>" (change_gate).
CHANGE_CALLBACK_PREFIX = "nv4:cg:"
#: Platforms whose direct messages from an allowed sender count as the user
#: in person (``counts_as_user``): the ones with buttons to answer a card.
USER_PLATFORMS = ("telegram", "discord", "slack")


def user_chat(platform: str, direct: bool) -> bool:
    """Whether a chat is one where the user can be speaking in person: a direct
    chat on a USER_PLATFORMS platform. counts_as_user adds the sender's check;
    a relay card offers its "don't ask again" rows only in such a chat."""
    return platform in USER_PLATFORMS and direct


#: Error diagnostics that also go to the main bot's direct chats (notify_app_error).
APP_ERROR_CODES = ("toast.error", "renderer.reload_limit")
APP_RELOAD_GAVE_UP = "renderer.reload_limit"
APP_ERROR_REPEAT_S = 600.0
APP_ERROR_TEXT_MAX = 300
#: The error toasts that may reach the chat in their own words: each names the i18n key its
#: text came from (the renderer's errorToastLedger), and the text is user-facing by design,
#: its fields names, counts or paths. Any other toast is told as app_error_unclear.
APP_TOAST_KEYS = frozenset({
    "pane.plans.delete-item-failed",
    "pane.plans.archive-item-failed",
    "pane.terminal.open-file-failed",
})
#: Error toasts that are no error of the user's: said as they are in the chat's own words
#: (notices key), whatever language the window showed them in, never as an action of the
#: user's that may not have finished. Where: "pane" only to chats related to the toast's
#: pane (none, no chat); "main" the main bot's direct chats (the whole computer's);
#: "told" nowhere, as a notice of the event's own already tells its chats.
APP_TOAST_NOTICES: dict[str, tuple[str, str]] = {
    "pane.terminal.mcp-disconnected-title": ("app_mcp_disconnected", "pane"),
    "pane.terminal.mcp-never-connected-title": ("app_mcp_never_connected", "pane"),
    "restore.session-not-found": ("app_restore_new_conversation", "pane"),
    "pane.terminal.unofficial-cli": ("app_unofficial_cli", "pane"),
    "label.plugin-backend-crash-loop": ("app_plugin_crash_loop", "main"),
    "cli-health.override-missing": ("app_cli_install_missing", "main"),
    "pipelineErrors.run.stalled": ("", "told"),  # pipeline_notices.stalled
    "cli-account.switch-interrupted": ("", "told"),  # notify_switch_interrupted
    "resource.disk-low-title": ("", "told"),  # notify_disk_low
}
# The restore-scope card a wake gets with the resume setting "ask every time":
# nv4:wks:<token>:<choice>, one card's buttons answering once.
WAKE_SCOPE_PREFIX = "nv4:wks:"
WAKE_SCOPE_CHOICES = ("single", "page", "tab", "all", "fresh")
#: Telegram's longest message, counted on the text as sent.
TELEGRAM_MESSAGE_MAX = 4096
# The update-downloaded notice's button (app_update): restart to update. Main-bot direct chats only,
# like the reclaim button; /update is its typed form.
UPDATE_INSTALL_CALLBACK = "nv4:update"
UPDATE_WORDS = {"/update"}
#: Restarts Navide's tool service from any chat, as the notice's button does.
RESTART_TOOLS_WORDS = {"/restart_tools"}
#: Reconnects a pane to Navide's tools from any chat, as the disconnected notice's button does.
RECONNECT_WORDS = {"/reconnect"}
# The queue-full notice's two buttons: switch the pane to an account with quota left
# (the quota failover's own ranking) so what is queued goes out, or show the pane.
QUEUE_SWITCH_CALLBACK = "nv4:qswitch"
STATUS_CALLBACK = "nv4:status"
QUEUE_SWITCH_WORDS = {"/switch_send"}
VERBOSITY_WORDS = {"/verbosity"}
DIFF_WORDS = {"/diff"}
#: /diff posts at most this much as text; past it, its head and the whole diff as diff.txt.
DIFF_TEXT_MAX = 3500
#: The /verbosity menu's buttons: "nv4:verb:<level>", typed as "/verbosity <level>".
VERBOSITY_CALLBACK_PREFIX = "nv4:verb:"
# Typed bare on Mattermost, as MATTERMOST_WAKE_WORD is.
_MATTERMOST_BARE = {WAKE_CALLBACK, FRESH_CALLBACK, UNLINK_CALLBACK, UNLINK_CONFIRM_CALLBACK,
                    model_menu.OPEN_CALLBACK, account_menu.OPEN_CALLBACK, cli_menu.OPEN_CALLBACK}
_CALLBACK_COMMANDS = {CANCEL_CALLBACK: "/cancel", STOP_CALLBACK: "stop", RESUME_CALLBACK: "/resume",
                      PROMPTS_CALLBACK: "/prompts", SKILLS_CALLBACK: "/skills", MCP_CALLBACK: "/mcp",
                      WAKE_CALLBACK: "/wake", model_menu.OPEN_CALLBACK: "/model",
                      account_menu.OPEN_CALLBACK: "/account", cli_menu.OPEN_CALLBACK: "/cli",
                      FRESH_CALLBACK: "/wake_new",
                      UNLINK_CALLBACK: "/unlink", UNLINK_CONFIRM_CALLBACK: "/unlink_confirm",
                      QUEUE_SWITCH_CALLBACK: "/switch_send", STATUS_CALLBACK: "/status",
                      **{VERBOSITY_CALLBACK_PREFIX + v: f"/verbosity {v}" for v in VERBOSITIES}}
DEDUP_MAX = 5000
# Messages waiting in one pane before the chat is told how many: a pane takes them one
# turn at a time, so with ten ahead the last waits through ten turns, long enough that the
# chat should hear it is waiting, not lost. Counts the whole queue, agents' messages too, as
# the window reports it. Said once until that pane's chat queue empties.
BACKLOG_NOTICE_AT = 10
# A chat message sent to a busy pane: how long its busy reply waits for the window to say
# where it stands in the queue, how often that is looked at meanwhile, and how often the
# line is refreshed while it waits its turn.
QUEUE_POSITION_WAIT_S = 1.0
QUEUE_POSITION_POLL_S = 0.05
QUEUE_POSITION_EVERY_S = 1.0
# A person's own cap on lines into one pane per CHAT_RATE_WINDOW_S: a user setting
# (store.chat_rate_max), no cap by default. Chat deliveries skip the window's agent-to-agent
# loop guard, which refused a person's sixth short line in a row.
CHAT_RATE_WINDOW_S = 60.0
# A resend loop: the same text from one sender into one pane more than REPEAT_LIMIT times
# within REPEAT_WINDOW_S. A person rarely sends one exact line four times in a minute on
# purpose; a relay or script stuck resending does. Its repeats are paused, said once, until
# that text has not come for a whole window; any other text goes in as usual.
REPEAT_LIMIT = 3
REPEAT_WINDOW_S = 60.0
STATUS_EDIT_MIN_INTERVAL_S = 1.0
STATUS_EDIT_MAX_FAILURES = 3
STATUS_EDIT_EVERY_S = 5.0
CANCEL_TOLD_S = 10.0  # how long "cancelled" waits for the waiting message still on its way
STATUS_SEND_WAIT_S = 5.0  # how long a turn's end waits for a status message still on its way
STATUS_YIELD_S = 1.0  # a rate-limited status edit is made this long after the limit: replies go first
TYPING_EVERY_S = 4.0
AWAITING_PROBE_EVERY_S = 5.0
AWAITING_RETRY_MAX = 3  # relay attempts per awaiting prompt before giving up
ASK_AGAIN_WAIT_S = 10.0  # how long a chat's message waits for a card another path is sending
ASK_AGAIN_POLL_S = 0.05
# What arrives this soon after a reconnect may have been written before it. Chosen, not measured.
RECONNECT_BACKLOG_S = 30.0
ANSWER_SETTLE_S = 10.0  # an answered prompt still on screen this soon is not asked again
LIMIT_PROBE_EVERY_S = 15.0  # a running chat run asks the window whether its CLI hit a usage limit
# Probes that may hold the usage-limit notice while a quota switch can still carry the pane
# on; the next one sends it anyway, so the chat is never left without an answer.
LIMIT_HOLD_MAX = 2
# Probes running on which the visible screen must end with the limit menu before the chat
# is told without the pane's quota flag (a screen replayed by a reload is seen only once).
LIMIT_SCREEN_PROBES = 2
RUN_TICK_S = 0.5
# Claude can write one message as two end_turn lines, thinking only and then the text; across
# 3912 such splits in local transcripts the text came 1.9 s later at the median, 26.6 s at p99
# and 110 s at most. A turn end with no text waits this long for its text before saying so.
EMPTY_TURN_GRACE_S = 120.0
# A message for a pane whose window just disconnected waits this long for the window to come
# back (its grace is agent_messaging.OFFLINE_GRACE_S, 90 s), checking every OFFLINE_POLL_S.
OFFLINE_HOLD_S = 100.0
OFFLINE_POLL_S = 1.0
# Per pane, only a memory guard: the chat's rate cap (when set) is what limits a burst.
OFFLINE_HOLD_MAX = 500
# A CLI hook (Claude's Stop) reports a turn end before the conversation log is read, and
# under load well before: its text comes from the log reader's turn end. Past this, the
# status says the reply is being read; past EMPTY_TURN_GRACE_S the chat is told it will
# follow, and it does, until RUN_WATCH_MAX_S.
LATE_TEXT_STATUS_AFTER_S = 10.0
LEFT_RUN_KEEP_S = 600.0  # a pane restarted later than this answers nobody's earlier question
RUN_WATCH_MAX_S = 1800.0  # stop typing/editing after this; a late turn_complete still replies
HOOK_REPLIED_REMEMBERED = 16  # per pane: turn texts a Stop hook answered, for the log's late copy
VERDICT_POLL_S = 5.0
# Right after a restart a platform hands over what queued while Navide was down, before the
# windows have registered their panes again: a pane that does not resolve yet is waited for
# this long after start instead of being answered offline.
STARTUP_GRACE_S = 60.0
STARTUP_POLL_S = 1.0
HELD_NOTICE_AFTER_S = 600.0
STATUS_LAST_CHARS = 200  # of a pane's last turn text, on one line, in /status
HOLD_FAILURE_KEYS = {"gone", "not-ready"}
HOLD_FAILURE_AFTER_S = 60.0
VERDICT_WATCH_MAX_S = 3600.0
STATUS_POLL_S = 1.0
DEBOUNCE_S = 0.5  # lines from one sender to one location within this window become one message
DEBOUNCE_MAX_S = 3.0
JOB_STALL_WARN_S = 60.0  # an inbound job running longer than this is logged: the chat's next ones wait
TELEGRAM_DIRECT_KINDS = ("private", "direct")  # the adapter's chat type; what _remember_chat stores
REPLY_QUOTE_MAX_CHARS = 500  # a native reply's quoted message, cut before it reaches the pane
REPLY_QUOTE_NAME_MAX_CHARS = 64
# Fixed wording: an untrusted author's display name is attacker-controlled text too.
REPLY_QUOTE_OMITTED = "[Replying to a message from a sender who is not allowed here; quote omitted]"

def wake_buttons(lang: str) -> list[tuple[str, str]]:
    """WAKE_BUTTONS in the Navide language."""
    return [(wake.text(lang, "button"), WAKE_CALLBACK), (wake.text(lang, "unlink_button"), UNLINK_CALLBACK)]


def resume_buttons(lang: str) -> list[tuple[str, str]]:
    return [(notices.text(lang, "resume_button"), RESUME_CALLBACK)]


def busy_buttons(lang: str) -> list[tuple[str, str]]:
    return [(notices.text(lang, "cancel_button"), CANCEL_CALLBACK), (notices.text(lang, "stop_button"), STOP_CALLBACK)]


def queue_full_buttons(lang: str) -> list[tuple[str, str]]:
    return [(notices.text(lang, "switch_send_button"), QUEUE_SWITCH_CALLBACK),
            (notices.text(lang, "status_button"), STATUS_CALLBACK)]


# The zh-TW originals; what a chat is told goes through notices.text in the Navide language.
_ZH = notices.STRINGS[notices.DEFAULT_LANGUAGE]
MSG_RECEIVED_BUSY = _ZH["received_busy"]
MSG_WORKING = _ZH["working"]
MSG_NOT_BOUND = _ZH["not_bound"]
MSG_INTERRUPTED = _ZH["interrupted"]
MSG_INTERRUPTED_QUEUED = _ZH["interrupted_queued"]
MSG_CANCELLED = _ZH["cancelled"]
MSG_CANCEL_NONE = _ZH["cancel_none"]
MSG_CANCEL_LATE = _ZH["cancel_late"]
MSG_CANCEL_UNSURE = _ZH["cancel_unsure"]
MSG_RESUMED = _ZH["resumed"]
MSG_NOT_STOPPED = _ZH["not_stopped"]
RESUME_BUTTONS = resume_buttons(notices.DEFAULT_LANGUAGE)
# A pane that is not online but can be woken onto its own conversation.
WAKE_BUTTONS = wake_buttons(wake.DEFAULT_LANGUAGE)
# /menu and a bare /start point to the three commands that replaced the quick menu.
MENU_MOVED_BUTTONS = [("💬 Prompts", PROMPTS_CALLBACK), ("🧩 Skills", SKILLS_CALLBACK), ("🔌 MCP", MCP_CALLBACK)]
# Where a platform has no buttons, the reply names the commands they stand for.
MSG_TYPED_HINT = wake.STRINGS[wake.DEFAULT_LANGUAGE]["typed_hint"]
BUSY_BUTTONS = busy_buttons(notices.DEFAULT_LANGUAGE)
QUEUE_FULL_BUTTONS = queue_full_buttons(notices.DEFAULT_LANGUAGE)
MSG_UNBOUND = _ZH["unbound"]
MSG_BOUND = _ZH["bound"]
MSG_BOUND_NEEDS_APPROVAL = _ZH["bound_needs_approval"]
MSG_APPROVE_CODE = _ZH["approve_code"]
MSG_APPROVE_SEND_FIRST = _ZH["approve_send_first"]
MSG_CHAT_TAKEN = _ZH["chat_taken"]
MSG_LOGIN_PANE = _ZH["login_pane"]
MSG_UNBOUND_CLOSED = _ZH["unbound_closed"]
MSG_NOT_DELIVERED = _ZH["not_delivered"]
MSG_RESEND_EXPIRED = _ZH["resend_expired"]
MSG_BACKLOG = _ZH["backlog"]
MSG_SWITCH_NO_HEADROOM = _ZH["switch_no_headroom"]
MSG_CHAT_RATE = _ZH["chat_rate"]
MSG_REPEAT_PAUSED = _ZH["repeat_paused"]
MSG_EMPTY_REPLY = _ZH["empty_reply"]
MSG_READING_REPLY = _ZH["reading_reply"]
MSG_STILL_RUNNING = _ZH["still_running"]
MSG_USAGE_LIMIT = _ZH["usage_limit"]
MSG_USAGE_LIMIT_NO_RESET = _ZH["usage_limit_no_reset"]
MSG_USAGE_LIMIT_MENU = _ZH["usage_limit_menu"]
MSG_USAGE_LIMIT_KEPT = _ZH["usage_limit_kept"]
_LIMIT_RESETS_RE = re.compile(r"hit your .{0,40}?limit\W{0,5}resets\s+(.{3,60}?\([^)]+\))")
MSG_OFFLINE = wake.text(wake.DEFAULT_LANGUAGE, "offline")
MSG_RELAY_EXPIRED = _ZH["relay_expired"]
MSG_RELAY_PROMPT_CHANGED = _ZH["relay_prompt_changed"]
# Appended to a relay prompt whose request lapsed, when the platform can edit it.
MSG_RELAY_DONE_LOCALLY = _ZH["relay_done_locally"]
MSG_RELAY_SUPERSEDED = _ZH["relay_superseded"]
MSG_RELAY_TURN_ENDED = _ZH["relay_turn_ended"]
MSG_RELAY_PANE_GONE = _ZH["relay_pane_gone"]
MSG_RELAY_ANSWERED_IN_CHAT = _ZH["relay_answered_in_chat"]  # + the answer
MSG_RELAY_PERMANENT = _ZH["relay_permanent"]
MSG_RELAY_NONE_TICKED = _ZH["relay_none_ticked"]
MSG_RELAY_NEEDS_LOCAL = _ZH["relay_needs_local"]
MSG_AWAITING_LOCAL = _ZH["awaiting_local"]
MSG_RELAY_PLUGIN_NO_ALLOW = _ZH["relay_plugin_no_allow"]
MSG_PENDING_NONE = _ZH["pending_none"]
MSG_PENDING_RELISTED = _ZH["pending_relisted"]
MSG_HELD_BY_PROMPT = _ZH["held_by_prompt"]
MSG_LINKED = _ZH["linked"]
MSG_LINK_FAILED = _ZH["link_failed"]
MSG_LINK_PENDING = _ZH["link_pending"]
MSG_LINK_DM_ONLY = _ZH["link_dm_only"]
LINK_TARGETS = ("direct", "group")
# Platforms whose "direct" code travels only in a DM deep link (a separate "group"
# code exists): seeing one in a group means it leaked, so it links nothing there.
DM_ONLY_LINK_PLATFORMS = frozenset({"telegram"})
# How long a quick add waits for the platform to accept the credential: a first connection
# may need DNS, a fallback from a dead IPv6 route, TLS and a retry (Telegram's getMe is
# bounded at 10 s a try and retried once on a network failure).
QUICK_ADD_TIMEOUT_S = 25.0
QUICK_ADD_POLL_S = 0.1
# Once the credential is proven, how long a quick add waits for the first poll to say whether
# another program holds the bot (an adapter that reports ``polled``); then it succeeds anyway.
QUICK_ADD_CONFLICT_CHECK_S = 5.0
# A whole quick add, the channels lock included: under the window's 60 s (QUICK_ADD_TIMEOUT_MS)
# with room for the undo of a failure (a Keychain delete, up to 10 s) and the round trips.
QUICK_ADD_DEADLINE_S = 45.0
# Telegram Managed Bots (Bot API 9.6): how long a t.me/newbot link waits for its bot.
MANAGED_REQUEST_TTL_S = 600.0
MANAGED_DEFAULT_NAME = "Navide bot"
# Telegram's username limit for bots made in BotFather; unverified for managed bots.
TELEGRAM_USERNAME_MAX = 32
_TELEGRAM_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]+$")


# A bot is (platform, account). "default" is every bot from before several bots
# per platform; added bots get a generated slug that never changes on rename.
BotKey = tuple[str, str]
_ACCOUNT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


def _secret_name(platform: str, account: str = DEFAULT_ACCOUNT) -> str:
    return f"channel-{platform}-{account}"


def _legacy_secret_name(platform: str) -> str:
    """Where the one bot per platform kept its secret before accounts; still read for "default"."""
    return f"channel-{platform}"


async def _no_turn_text() -> str:
    return ""


#: commander_migrations.kind of a chat binding moved onto a commander.
COMMANDER_MIGRATION_KIND = "channel_binding"


def _commander_body(commander_id: str) -> Any:
    """The commander's current body, else its latest one (for a wake); None when the
    commander is unknown or has never had one. A failed read leaves the binding as is."""
    from .. import commander_service

    try:
        service = commander_service.current()
        body = service.body(commander_id)
        if body is None:
            bodies = service.store.bodies(commander_id)
            body = bodies[-1] if bodies else None
        return body
    except Exception as exc:  # noqa: BLE001 - routing falls back to the stored pane
        log.warning("channels: commander %s unreadable: %s", commander_id, exc)
        return None


@dataclass
class Seams:
    """Everything the manager needs from the rest of the backend."""

    # (pane_id, text, from_display, msg_key=...) -> {ok, msg_key, pane_id, error?}; a msg_key
    # given is reused, so a window that already took it does not take it twice
    deliver: Callable[..., Awaitable[dict[str, Any]]]
    # (msg_key, timeout) -> {status: queued|delivered|failed|cancelled, reason, hold, age_s}
    await_verdict: Callable[[str, float], Awaitable[dict[str, Any]]]
    interrupt: Callable[[str], Awaitable[dict[str, Any]]]
    # pane_id -> {exists, busy, display_status}; cheap, no UI round trip
    pane_state: Callable[[str], dict[str, Any]]
    # pane_id -> {kind: "permission"|"question"|"", prompt: str, options: [str]}, via the UI probe
    awaiting_info: Callable[[str], Awaitable[dict[str, Any]]]
    # (pane_id, answer, expected?) -> {ok, error?, error_code?}; answer is the ui.pane.sendKeys
    # payload, expected the {prompt, options} the window must still show before it presses
    answer: Callable[..., Awaitable[dict[str, Any]]]
    resolve_pane: Callable[[str], str]  # alias -> current pane id ("" if unknown)
    broadcast: Callable[[str, dict[str, Any]], Awaitable[None]]
    read_secret: Callable[[str], Awaitable[str | None]]
    write_secret: Callable[[str, str | None], Awaitable[None]]
    # pane_id -> its workspace path ("" if unknown); scopes Navide Guard's paths
    pane_workspace: Callable[[str], str] = lambda _pane_id: ""
    # pane_id -> the folder the pane's CLI runs in (its terminal's cwd: a worktree, say); "" unknown
    pane_cwd: Callable[[str], str] = lambda _pane_id: ""
    # () -> every mirrored pane as {pane_id, name, qualified_name, spawned_by, display_status};
    # lineage for two-way mirroring, straight from the messaging registry (no I/O)
    pane_directory: Callable[[], list[dict[str, Any]]] = lambda: []
    # (child_pane_id, parent_pane_id): a child of a tainted pane is tainted too
    inherit_taint: Callable[[str, str], None] = lambda _child, _parent: None
    # () -> the renderer's ui settings (prompt skills, language); blocking, run off the loop
    ui_settings: Callable[[], dict[str, Any]] = lambda: {}
    # pane_id -> its CLI vendor key ("" if unknown)
    pane_agent: Callable[[str], str] = lambda _pane_id: ""
    # agent_key -> skill names that CLI can run (quick_menu.agent_skills); blocking
    agent_skills: Callable[[str], list[str]] = lambda _agent_key: []
    # () -> where inbound chat files are kept (channels.media)
    media_root: Callable[[], Path] = lambda: _default_media_root()
    # () -> where HTML attachments are printed to PDF (channels.pdf)
    pdf_root: Callable[[], Path] = lambda: _default_pdf_root()
    # (html_path, pdf_path, timeout_ms) -> {ok, error_code?}: the Host prints a PDF
    render_pdf: Callable[..., Awaitable[dict[str, Any]]] = pdf.request_host
    # pane_id -> {until: ms | None, buffer: str}: the pane's usage-limit reading and screen
    # tail, via the UI probe; read-only, never a quota fetch
    limit_info: Callable[[str], Awaitable[dict[str, Any]]] = lambda _pane_id: _no_limit()
    # agent_key -> whether an automatic quota switch is under way or can still move its panes
    # to another account (quota_failover.holds_limit_notice); False holds nothing
    limit_hold: Callable[[str], Awaitable[bool]] = lambda _agent_key: _no_hold()
    # pane_id -> {login_expired, login_step: bool}: whether the pane's CLI reports an expired
    # login, or is on a sign-in screen now, via
    # the UI probe; {} (never held) when the window does not say
    cli_health: Callable[[str], Awaitable[dict[str, Any]]] = lambda _pane_id: _no_health()
    # msg_key -> its status in the persisted message log (queued|delivered|failed), "" unknown
    handed_status: Callable[[str], str] = lambda _msg_key: ""
    # pane_id -> True for a CLI sign-in pane (login_panes): never bound, its screen
    # holds an authorization URL or code
    is_login_pane: Callable[[str], bool] = lambda _pane_id: False
    # msg_key -> its settled status after asking the window to withdraw it ("cancelled" when it
    # did; "delivered"/"failed" when too late; "queued" when no window answered; "unknown")
    cancel: Callable[[str], Awaitable[str]] = lambda _msg_key: _no_cancel()
    # {platform, account, code, label, chat_id}: a new pairing request; its card goes to the
    # user to press (channel_tools.file_pairing_card)
    pairing_card: Callable[[dict[str, Any]], Awaitable[None]] = lambda info: _no_pairing_card(info)
    # (platform, code, approved): a pairing request decided here (Settings), not on its
    # card; the card stops answering (channel_tools.pairing_decided)
    pairing_decided: Callable[[str, str, bool], Awaitable[None]] = lambda platform, code, approved: _no_decided()
    # pane_id -> {ok, error?}: clear the pane's stopped flag, as the user typing into it does
    resume: Callable[[str], Awaitable[dict[str, Any]]] = lambda _pane_id: _no_resume()
    # /mcp, read-only and allowlisted (channels.mcp_menu). agent_key -> that CLI's own
    # servers from its config file, never started; blocking
    agent_mcp: Callable[[str], list[dict[str, Any]]] = lambda _agent_key: []
    # () -> Navide's own servers as {name, status, tool_count}
    navide_mcp: Callable[[], Awaitable[list[dict[str, Any]]]] = lambda: _no_rows()
    # server name -> its tool names; [] when not running, None when tools/list timed out
    navide_mcp_tools: Callable[[str], Awaitable[list[str] | None]] = lambda _name: _no_tools()
    # pane_id -> {workspace_path, session_id} of an online pane, what a later wake resumes;
    # {} when unknown. Blocking (reads the workspace's pane records)
    wake_target: Callable[[str], dict[str, str]] = lambda _pane_id: {}
    # () -> whether any Navide window is connected
    windows_open: Callable[[], bool] = lambda: True
    # workspace_path -> asks the app to open a window onto it and waits for one to connect;
    # False when none came
    open_window: Callable[[str], Awaitable[bool]] = lambda _ws: _no_window_opened()
    # (workspace_path, session_id) -> whether waking that conversation runs on an API key
    # billed by use. Blocking
    wake_paid: Callable[[str, str], bool] = lambda _ws, _sid: False
    # pane_id -> whether it runs in a connected window: False for a restore placeholder
    # not yet opened, or a pane whose window closed (still registered, waiting out its grace)
    pane_live: Callable[[str], bool] = lambda _pane_id: True
    # pane_id -> whether it is a restore placeholder not yet opened: no CLI runs behind it,
    # so a message delivered to it would wait for good
    pane_placeholder: Callable[[str], bool] = lambda _pane_id: False
    # (pane_id, workspace_path, session_id) -> {ok, pane_id} with the pane back on that same
    # conversation, or {ok: False, code, started, detail?, agent?}; never a fresh conversation.
    # `started` is False when it was refused before anything was opened
    wake: Callable[[str, str, str], Awaitable[dict[str, Any]]] = lambda *_a: _no_wake()
    # (pane_id, workspace_path, agent, name) -> a new conversation in that CLI and workspace,
    # for a binding whose own conversation cannot be resumed: {ok, pane_id} or {ok: False, code}.
    wake_fresh: Callable[[str, str, str, str], Awaitable[dict[str, Any]]] = lambda *_a: _no_wake()
    # The text the pane's own log holds for its last turn since a wall-clock time ("" when
    # it holds none): a direct read, for a run whose log events never came.
    turn_text: Callable[[str, float], Awaitable[str]] = lambda *_a: _no_turn_text()
    # pane_id -> the earlier MSG-holding messages of the turn its last Stop hook ended
    # (app.take_hook_turn_msgs), used up by the call; "" when none
    hook_turn_msgs: Callable[[str], str] = lambda _pane_id: ""
    # pane_id -> when (wall time) the Stop it was handed a message at arrived, else None
    hook_stopped_at: Callable[[str], float | None] = lambda _pane_id: None
    # pane_id -> whether the turn a hook ends may be the handoff to another CLI, which no
    # chat hears: the log tells (its entry's "handoff")
    asked_for_handoff: Callable[[str], bool] = lambda _pane_id: False
    # pane_id -> {agent_key, model, effort, supports_model, efforts, known}: the recorded
    # model and effort, what the CLI accepts, and the models this workspace's panes of the
    # same CLI were recorded on; {} when unknown. Blocking (reads the pane records)
    pane_model: Callable[[str], dict[str, Any]] = lambda _pane_id: {}
    # (pane_id, model, effort, who, *, restart=True) -> cli_set_model's answer: {ok, pane_id,
    # method, fallback?} or {ok: False, error, error_code, hold?}; audited as from `who`.
    # restart=False answers error_code "needs-restart" instead of restarting the pane
    set_model: Callable[..., Awaitable[dict[str, Any]]] = lambda *_a, **_k: _no_set_model()
    # pane_id -> the models an idle claude pane's own /model picker lists (ui.pane.listModels):
    # {ok: True, models: [{id, label, current}]} or {ok: False, error_code}
    list_models: Callable[[str], Awaitable[dict[str, Any]]] = lambda _p: _no_list_models()
    # pane_id -> the window's account rows for the pane's CLI (ui.accounts.channelMenu):
    # {status: "ok", agentKey, activeId, fixedCount, rows: [{id, label, remaining, stale,
    # signedOut, active}], pane?: {name, fixed, profileId}}, {status: "unsupported"} for a
    # CLI a chat cannot switch, or {status: "no-window" | "pane-gone"}
    account_menu: Callable[[str], Awaitable[dict[str, Any]]] = lambda _p: _no_account()
    # (pane_id, profile_id, from_id, who, on_settled=None, *, scope="all") -> {status:
    # "switched" | "switched-signed-out" | "switched-pane", from, to, fixedCount} or {status:
    # "stale" | "needs-window" | "refused" | ..., code?}; the window's own switch, audited as
    # from `who`; scope "pane" / "follow" acts on the bound pane only. "needs-window": the
    # window would have asked the user (a live sign-in it cannot check); live_is_current=<the
    # account the user vouches is live> runs it again with that answer
    switch_account: Callable[..., Awaitable[dict[str, Any]]] = lambda *_a, **_k: _no_account()
    # pane_id -> what /status shows of one pane (channels.status_card): {agent, agent_label?,
    # model?, effort?, status?, prompt?, last?: {type, text?, age_seconds}, account?: {name,
    # email?}, quota?: {window, used_percent, resets_at, stale}}; {} when unknown. One window
    # probe plus cached reads, never a quota fetch; a sign-in pane's texts are left out
    pane_card: Callable[[str], Awaitable[dict[str, Any]]] = lambda _p: _no_pane_card()
    # agent_key -> the quota failover's ranked accounts (quota_failover.candidates): rows of
    # {slotId, excluded, ...}, eligible first; [] when unknown. Never a quota fetch
    failover_candidates: Callable[[str], Awaitable[list[dict[str, Any]]]] = lambda _a: _no_rows()
    # {agent_key: label} of the CLIs a pane can be switched to; {} when unknown. Blocking
    cli_labels: Callable[[], dict[str, str]] = lambda: {}
    # (pane_id, agent_key, who) -> pane_cli_switch's answer: {ok, pane_id, agent_key, note, ...}
    # or {ok: False, error, error_code, restored?}; audited as from `who`
    switch_cli: Callable[[str, str, str], Awaitable[dict[str, Any]]] = lambda *_a: _no_set_model()
    # (pane_id, the switch's id) -> it was called off, still waiting for the old CLI (pane_cli_switch.cancel)
    cancel_switch: Callable[[str, str], bool] = lambda *_a: False


async def _no_pane_card() -> dict[str, Any]:
    return {}


async def _no_set_model() -> dict[str, Any]:
    return {"ok": False, "error": "model switching is not available", "error_code": "unavailable"}


async def _no_list_models() -> dict[str, Any]:
    return {"ok": False, "error_code": "unavailable"}


async def _no_account() -> dict[str, Any]:
    return {"status": "no-window"}


async def _no_limit() -> dict[str, Any]:
    return {}


async def _no_health() -> dict[str, Any]:
    return {}


async def _no_hold() -> bool:
    return False


async def _no_cancel() -> str:
    return "unknown"


async def _no_pairing_card(_info: dict[str, Any]) -> None:
    return None


async def _no_decided() -> None:
    return None


async def _no_rows() -> list[dict[str, Any]]:
    return []


async def _no_tools() -> list[str] | None:
    return []


async def _no_wake() -> dict[str, Any]:
    return {"ok": False, "code": "no-window", "started": False}


async def _no_window_opened() -> bool:
    return False


async def _no_resume() -> dict[str, Any]:
    return {"ok": False, "error": "not supported"}


AdapterFactory = Callable[[dict[str, Any], dict[str, Any], ChannelStore], ChannelAdapter]


def _relay_buttons(adapter: ChannelAdapter, request: relay.RelayRequest, lang: str) -> list[tuple[str, str]] | None:
    """The request's buttons on this adapter: a multi-select question gets tick buttons
    only where they can be redrawn in place (``edit_buttons``)."""
    if not adapter.capabilities.buttons:
        return None
    if request.multi and request.kind == "question" and hasattr(adapter, "edit_buttons"):
        return relay.toggle_buttons(request, lang)
    return relay.buttons_for(request, lang, stacked=hasattr(adapter, "edit_buttons"))


def _bold(loc: Location) -> bool:
    """Whether ``loc``'s chat shows ``**bold**`` as bold (Markdown)."""
    return loc.platform in ("telegram", "discord")


def _direct_sender(platform: str, chat: dict[str, Any]) -> str:
    """Who a remembered direct chat is with; "" for a group or an unknown sender. A
    Telegram private chat's id is the person's own, so a row remembered before
    senders were kept still names them; on Discord and Slack the id is a channel's,
    and such a row waits for the next message to learn its sender."""
    if chat.get("kind") != "direct":
        return ""
    if chat.get("sender_id"):
        return str(chat["sender_id"])
    chat_id = str(chat.get("chat_id") or "")
    return chat_id if platform == "telegram" and chat_id.isdigit() else ""


def _block_rule(decision: Any) -> str:
    """The pattern of the user's own Guard block rule that refused ``decision``, "" if
    none did."""
    top = str(getattr(decision, "top_rule", "") or "")
    if not top.startswith("user-deny:"):
        return ""
    from ..guard import runtime as guard_runtime

    rule_id = top.split(":", 1)[1]
    try:
        rules = guard_runtime.store().rules_list()
    except Exception:  # noqa: BLE001
        rules = []
    return next((str(r.get("pattern") or "") for r in rules if str(r.get("id")) == rule_id), "") or rule_id


def _plugin_cannot_approve(request: relay.RelayRequest) -> bool:
    """A permission prompt mirrored to a Navide plugin's chat is answered at the computer
    (TA-4, shape 1): the plugin is the only witness of who spoke there, so an approval
    through it would be the plugin approving a command itself. Denying stays possible."""
    return request.kind == "permission" and is_plugin_platform(request.loc.platform)


#: Where a plugin bot's config keeps the hosts its token was sent to when the user
#: added (or last confirmed) it; not a declared field, so never sent to the plugin.
PLUGIN_HOSTS_KEY = "_hosts"


def _plugin_hosts_changed(platform: str, config: dict[str, Any]) -> list[str] | None:
    """The plugin's current token hosts when they differ from those the user accepted
    for this bot (or it has none recorded), else None."""
    spec = plugin_platform(platform) if is_plugin_platform(platform) else None
    if spec is None:
        return None
    hosts = sorted(spec.hosts)
    return None if config.get(PLUGIN_HOSTS_KEY) == ",".join(hosts) else hosts


def _bot_key(adapter: ChannelAdapter) -> str:
    """Which bot saw a chat: a short prefix of the token fingerprint (the lease key)."""
    return adapter.token_fingerprint()[:16]


def default_adapter_factory(platform: str) -> AdapterFactory | None:
    """``channels.<platform>.create_adapter(config, secret, *, store)``, else the
    module's ``<Platform>Adapter(token, account=...)`` for single-token platforms.
    A plugin platform's bot is a ``plugin_bridge.PluginChannelAdapter``."""
    if is_plugin_platform(platform):
        from . import plugin_bridge

        return lambda config, secret, store: plugin_bridge.create_plugin_adapter(platform, config, secret)
    mod = load_module(platform)
    if mod is None:
        return None
    create = getattr(mod, "create_adapter", None)
    if create is not None:
        return lambda config, secret, store: create(config, secret, store=store)
    cls = getattr(mod, f"{platform.capitalize()}Adapter", None)
    if cls is None:
        return None

    def build(config: dict[str, Any], secret: dict[str, Any], store: ChannelStore) -> ChannelAdapter:
        token = secret.get("token")
        if not token:
            raise ValueError("missing token")
        return cls(token, account=str(config.get("account") or "default"))

    return build


@dataclass
class _Pending:
    """A pane that owes its bound location a reply."""

    loc: Location
    armed_at: float | None = None  # monotonic time the message went in; None while queued
    status_id: str = ""
    status_send: asyncio.Task[str] | None = None  # the status message's send, while its id is not back
    status_failures: int = 0
    last_edit: float = 0.0
    status_text: str = ""  # what the status message should say now
    status_first: bool = False  # it went out with the replies, not with the pane's activity
    started: float = field(default_factory=time.monotonic)
    awaiting_posted: bool = False
    task: asyncio.Task[None] | None = None
    # Two-way mirroring: what started the turn ("💬 alice" / "🖥 本機" / "🤖 pane"), the
    # child name when the pane rides its ancestor's chat, and how much of the run to show.
    source: str = ""
    chat: bool = False  # a chat message started this run: a delegation does not relabel it
    child: str = ""
    quiet: bool = False  # no typing / status message (replies/minimal, or a child in the parent chat)
    silent: bool = False  # no result either (replies, or a child at minimal verbosity)
    owner: str = ""  # pane whose messages these are, for reply-to routing
    limit_noticed: bool = False  # the chat was told this run's pane hit a usage limit
    limit_deferred: int = 0  # probes that held the notice while a quota switch could carry on
    limit_screen_seen: int = 0  # probes running that saw the limit menu end the visible screen
    next_limit_probe: float = 0.0
    # The queued message whose place in the pane's queue the status message shows, and the
    # line last shown; cleared once a message of this chat goes in.
    position_key: str = ""
    position_text: str = ""
    # The turn the log brought, and the chat was sent, while a Stop hook was being decided
    # and this run's message was not confirmed yet: for that Stop hook's reply only.
    told: str = ""
    # How the last _post_reply that did not go ended: it may be in the chat all the same,
    # or the platform refused it, with this left where the start of it is in the chat.
    unsure: bool = False
    unsent: str = ""


@dataclass
class _AwaitText:
    """A run whose turn end came from a CLI hook, waiting for the conversation log's text."""

    pending: _Pending
    timer: asyncio.Task[None] | None = None
    log_ended: bool = False  # the log reported this turn's end, with no text (yet)
    hook_wall: float | None = None  # when the hook's turn end arrived (wall clock)
    since: float = 0.0  # self._clock() then
    held_msgs: str = ""  # MSG messages the log's textless turn end carried (its turn_msgs)


@dataclass
class _ManagedRequest:
    """A t.me/newbot link handed out for ``manager`` (a Telegram bot account), awaiting its bot."""

    request_id: str
    manager: str
    username: str
    timer: asyncio.Task[None] | None = None


@dataclass
class _Shown:
    """The awaiting prompt a pane last showed its chat."""

    prompt: str
    request_id: str = ""  # its live relay id; "" for a notice, or once answered
    answered_at: float | None = None  # when a chat answered it (manager clock)
    card: relay.RelayRequest | None = None  # the last card sent, until it is answered


@dataclass
class _Worker:
    jobs: deque[Callable[[], Awaitable[None]]] = field(default_factory=deque)
    task: asyncio.Task[None] | None = None


@dataclass
class _Debounce:
    """Lines from one sender to one location, waiting to be joined."""

    msg: InboundMessage
    binding: Binding
    pane_id: str
    texts: list[str]
    first_at: float
    task: asyncio.Task[None] | None = None
    attachments: list[Any] = field(default_factory=list)
    inbound_ids: list[int] = field(default_factory=list)


def _chat_of(loc: Location) -> tuple[str, str, str]:
    """The chat of ``loc``: all its topics are one."""
    return loc.platform, loc.account, loc.chat_id


def _with_skipped(lang: str, text: str, result: dict[str, Any]) -> str:
    """``text`` and, below it, the panes a chat's reclaim kept and why (0.2.59 Q10)."""
    line = quick_menu.reclaim_skipped_text(lang, [r for r in result.get("skipped") or [] if isinstance(r, dict)])
    return f"{text}\n{line}" if line else text


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


class ChannelManager:
    def __init__(
        self,
        store: ChannelStore,
        seams: Seams,
        *,
        factory_for: Callable[[str], AdapterFactory | None] = default_adapter_factory,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.store = store
        self.gate = SenderGate(store)
        self.invites = LinkInvites()
        # Invite codes redeemed by someone not yet allowed, by (platform, pairing code):
        # (the invite code, the redeeming message). Approving that pairing code links the chat.
        self._pending_links: dict[tuple[str, str], tuple[str, InboundMessage]] = {}
        self._seams = seams
        self._factory_for = factory_for
        self._clock = clock
        self._app_errors: dict[tuple[str, str], float] = {}  # notify_app_error: last told
        # A change card's message that carries its buttons, by request id (_drop_card_buttons).
        self._card_buttons_at: dict[str, tuple[Location, str]] = {}
        # The panes /reconnect last listed in each chat, in order: a typed number is one of these.
        self._reconnect_lists: dict[str, list[str]] = {}
        # The last critical-memory notice in each chat (location key -> its message id and
        # text), so pressing its button can turn that message into the question in place.
        self._reclaim_notices: dict[str, tuple[str, str]] = {}
        self._started_at = clock()
        self._adapters: dict[BotKey, ChannelAdapter] = {}
        self._lease: dict[str, BotKey] = {}  # token fingerprint -> bot
        self._errors: dict[BotKey, str] = {}  # bot -> config error shown in status
        self._secret_hints: dict[BotKey, str] = {}
        self._dedup: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._pending: dict[str, _Pending] = {}
        # pane_id -> a run whose turn ended with no text, and the timer that answers it empty
        # pane -> (run, grace timer, the textless turn end's earlier MSG messages)
        self._textless: dict[str, tuple[_Pending, asyncio.Task[Any], str]] = {}
        # pane_id -> runs a hook's turn end closed, oldest first, waiting for the log's text
        self._await_text: dict[str, list[_AwaitText]] = {}
        # pane_id -> (when, text) of the last turns a Stop hook's own text answered, so
        # the log's end of each of those turns (arriving later) is not posted a second
        # time; an entry is used up by the log turn end it matches
        self._hook_replied: dict[str, deque[tuple[float, str]]] = {}
        self._queued: dict[str, set[str]] = {}  # pane_id -> msg_keys still queued
        self._queued_loc: dict[str, str] = {}  # msg_key -> the chat location that sent it
        self._backlog_told: set[str] = set()  # panes whose chat was told its backlog
        self._chat_sends: dict[tuple[str, str], list[float]] = {}  # (pane_id, sender_id) -> send times
        # (pane_id, sender_id) -> (time, text) of each fresh line within REPEAT_WINDOW_S
        self._chat_recent: dict[tuple[str, str], list[tuple[float, str]]] = {}
        self._repeat_told: set[tuple[str, str, str]] = set()  # loops the chat was told of
        # channel_inbound row -> the msg_key it was handed to a window under before a restart
        self._handed: dict[int, str] = {}
        self._last_status: dict[BotKey, dict[str, Any]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._status_task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = asyncio.Lock()
        self._quick_adding: set[BotKey] = set()  # bots a quick add is storing and verifying
        # Undos of half-added bots: apart from _tasks so stop() does not cut one short.
        self._quick_add_undos: dict[BotKey, asyncio.Task[None]] = {}
        # Credential writes still running: a cancelled caller stops waiting for one,
        # not the vault write itself, so an undo waits for it before deleting.
        self._secret_writes: dict[BotKey, asyncio.Task[None]] = {}
        # Memory only: a backend restart forgets them, and a later managed_bot update is ignored.
        self._managed: dict[str, _ManagedRequest] = {}  # request_id -> open t.me/newbot request
        self.relay = relay.RelayTable(clock=clock, on_expired=self._relay_expired)
        self.quick = quick_menu.QuickMenus(clock=clock)
        self.models = model_menu.ModelMenus(clock=clock)
        self.sync_menus = sync_menu.SyncMenus(clock=clock)
        self.accounts = account_menu.AccountMenus(clock=clock)
        self.cli_menus = cli_menu.CliMenus(clock=clock)
        self._switch_waits: dict[str, cli_menu.SwitchWait] = {}  # by the switch's own id
        self.share_buttons = share_cmds.RevokeButtons(clock=clock)
        self.resend_buttons = resend.ResendButtons(clock=clock)
        self._debounce: dict[tuple[str, str], _Debounce] = {}
        self._media_pruned_at: float | None = None
        # One serial worker per location: order kept within a chat, chats never block each other.
        self._workers: dict[str, _Worker] = {}
        self._known_panes: set[str] = set()
        #: pane id that went away -> (when, the chat's run it was working on), for the pane
        #: it is restarted as.
        self._left_runs: dict[str, tuple[float, _Pending]] = {}
        self._awaiting_posted: set[str] = set()
        # Chat location -> the usage limit it was last told of, so one limit is told once
        # however many runs (new chat messages, panes rebuilt by a reload) see it.
        self._limit_told: dict[str, str] = {}
        # (chat, CLI) -> the last notice there that accounts ran out.
        # Notices of spent accounts and stopped runs: when a chat last heard one, the topic
        # (Location.key()) each CLI's went to, and the chats that still have to hear one.
        self._spent_last: dict[tuple[str, str, str], float] = {}
        self._spent_topic: dict[tuple[tuple[str, str, str], str], str] = {}
        self._spent_held: dict[str, dict[tuple[str, str, str], float]] = {}  # and from when it may
        # (chat, CLI) -> sends that failed since one went, and when the last one went.
        self._spent_failed: dict[tuple[tuple[str, str, str], str], int] = {}
        self._spent_at: dict[tuple[tuple[str, str, str], str], float] = {}
        # (chat, one running out of an account) -> notices there that spoke of it.
        self._spent_count: dict[tuple[tuple[str, str, str], str], int] = {}
        self._awaiting_failures: dict[str, int] = {}
        self._awaiting_shown: dict[str, _Shown] = {}
        self._awaiting_busy: set[str] = set()  # panes whose prompt is being read or relayed
        # Panes whose last card the chat answered: only then is the next one an ordinary card
        # (relay.RelayRequest.reissued).
        self._awaiting_answered: set[str] = set()
        # Panes a card that had run out was sent again for (_ask_again), until their turn ends.
        self._asked_again: set[str] = set()
        self._last_tick = 0.0
        # The Navide language as last read, for the few sync paths that cannot await a read.
        self.chat_lang = prompt_skills.DEFAULT_LANGUAGE
        self._wake_limits = wake.WakeLimits(clock=clock)
        # location -> (kept at, message): what reached a pane that was not online, for its wake
        self._wake_kept: dict[str, list[tuple[float, InboundMessage]]] = {}
        self._kept_watching: set[str] = set()  # locations whose kept messages are being watched
        # location -> the message its pane opens for once the wake limits let it (_open_next)
        self._wake_next: dict[str, InboundMessage] = {}
        # Open restore-scope cards: token -> (the card's chat, the wake it answers, asked at,
        # whether that wake's unclear key account was already confirmed, and whether waking it
        # although it is open in another pane was).
        self._wake_scopes: dict[str, tuple[str, InboundMessage, float, bool, bool]] = {}
        # Messages held, in order, for a pane whose window disconnected (see _hold_for_window).
        self._offline_held: dict[str, list[tuple[InboundMessage, Binding, float]]] = {}  # + held at
        self._offline_retried: set[str] = set()
        # pane_id -> (kept at, message, binding): what a chat sent while the pane waited on a
        # permission prompt, sent in once the prompt clears (channels.held)
        self._prompt_held: dict[str, list[tuple[float, InboundMessage, Binding]]] = {}
        self._held_watching: set[str] = set()  # panes whose kept messages are being watched
        # pane_id -> (message, its job): on their chat's queue but not through it yet, so still
        # ahead of whatever comes later (_go_in)
        self._going_in: dict[str, list[tuple[InboundMessage, Callable[[], Awaitable[Any]]]]] = {}
        # pane_id -> (kept at, message, binding): what a chat sent while the pane's CLI reported
        # an expired login, sent in once it is signed in again (channels.inbound)
        self._cli_held: dict[str, list[tuple[float, InboundMessage, Binding]]] = {}
        self._cli_watching: set[str] = set()
        # channel_inbound rows this backend holds: in flight (live) and, of those, kept for
        # later (parked: debounced, or held for a prompt or a login) and so not yet settled
        self._live_inbound: set[int] = set()
        self._parked: set[int] = set()
        self._last_turn_text: dict[str, str] = {}  # pane_id -> its last turn's text, for /status
        # (conversation, chat) told once that a reply could not be sent (app._SEND_LATE_REPLIES)
        self._held_told: set[tuple[str, str]] = set()
        self.mirror = Mirror(self)
        self.outbound = OutboundRetry(self)
        self.group_chats = GroupChatBridge(self)

    # --- lifecycle --------------------------------------------------------------

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        from .. import sync_approvals

        if self._on_sync_hold not in sync_approvals.listeners:
            sync_approvals.listeners.append(self._on_sync_hold)
        self._started_at = self._clock()
        # No conversion outlives a backend: whatever is there was left by a crash.
        await asyncio.to_thread(pdf.clear, self._seams.pdf_root())
        await self._lang()  # warm chat_lang for the sync paths
        if self._status_task is None:
            self._status_task = asyncio.create_task(self._status_watch(), name="channels-status")
        self._adopt_lost_kept()
        self._adopt_lost_replies()
        self._register_commander_hooks()
        self.group_chats.start()
        if self.store.global_enabled():
            for (platform, account), acct in self.store.accounts().items():
                if acct["enabled"]:
                    await self._start_bot(platform, account)
        self.mirror.schedule_sync()
        self.outbound.start()  # messages kept from before a restart go out again

    async def stop(self) -> None:
        self._unregister_commander_hooks()
        self.group_chats.stop()
        from .. import sync_approvals

        if self._on_sync_hold in sync_approvals.listeners:
            sync_approvals.listeners.remove(self._on_sync_hold)
        if self._status_task:
            self._status_task.cancel()
            self._status_task = None
        for platform, account in list(self._adapters):
            await self._stop_bot(platform, account)
        self._workers.clear()
        self._going_in.clear()
        self._debounce.clear()
        self.mirror.stop()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    # --- per-location workers ---------------------------------------------------------

    def _enqueue(self, location_key: str, job: Callable[[], Awaitable[None]]) -> None:
        worker = self._workers.get(location_key)
        if worker is None:
            worker = _Worker()
            self._workers[location_key] = worker
        worker.jobs.append(job)
        if worker.task is None:
            worker.task = self._spawn(self._run_worker(location_key, worker))

    async def _run_worker(self, location_key: str, worker: _Worker) -> None:
        loop = asyncio.get_running_loop()
        chat = inbound.chat_hash(location_key)
        while worker.jobs:
            job = worker.jobs.popleft()
            started = time.monotonic()
            # Logged while it runs, not only after: a job that never ends must still show.
            stall = loop.call_later(JOB_STALL_WARN_S, lambda: log.warning(
                "channels: inbound job for chat=%s still running after %.0fs; %d job(s) waiting behind it",
                chat, time.monotonic() - started, len(worker.jobs)))
            try:
                await job()
            except asyncio.CancelledError:
                log.info("channels: inbound worker for chat=%s cancelled; %d job(s) not run to the end "
                         "(kept messages replay on the next start)", chat, len(worker.jobs) + 1)
                raise
            except Exception:  # noqa: BLE001 — one bad message must not stall the chat
                log.exception("channels: inbound job for %s failed", location_key)
            finally:
                stall.cancel()
            elapsed = time.monotonic() - started
            if elapsed >= JOB_STALL_WARN_S:
                log.warning("channels: inbound job for chat=%s finished after %.0fs", chat, elapsed)
        # Idle: retire. No await between the empty check above and this removal,
        # so a job enqueued from here on starts a fresh worker.
        if self._workers.get(location_key) is worker:
            del self._workers[location_key]

    def _cancel_workers(self) -> None:
        for worker in self._workers.values():
            if worker.task:
                worker.task.cancel()
        self._workers.clear()
        self._going_in.clear()
        for buf in self._debounce.values():
            if buf.task:
                buf.task.cancel()
        self._debounce.clear()

    async def wait_idle(self) -> None:
        """Until every queued inbound job has run (tests, orderly shutdown)."""
        while self._workers or self._debounce:
            pending = [w.task for w in self._workers.values() if w.task]
            pending += [b.task for b in self._debounce.values() if b.task]
            if not pending:
                return
            await asyncio.wait(pending)

    def _spawn(self, coro: Awaitable[Any]) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            log.error("channels: background task %s failed", task.get_name(), exc_info=exc)

    def adapter_for(self, platform: str, account: str = DEFAULT_ACCOUNT) -> ChannelAdapter | None:
        """The running bot ``account`` on ``platform``; None when it is not connected."""
        return self._adapters.get((platform, account))

    async def _load_secret(self, platform: str, account: str) -> dict[str, Any] | None:
        raw = await self._seams.read_secret(_secret_name(platform, account))
        if not raw and account == DEFAULT_ACCOUNT:
            raw = await self._seams.read_secret(_legacy_secret_name(platform))
        if not raw:
            return None
        try:
            secret = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return secret if isinstance(secret, dict) else None

    def _build(self, platform: str, account: str, config: dict[str, Any], secret: dict[str, Any]) -> ChannelAdapter:
        factory = self._factory_for(platform)
        if factory is None:
            raise ValueError(f"{platform} adapter is not available in this build")
        adapter = factory({**config, "account": account}, secret, self.store)
        # Every location, inbound message and offset carries the adapter's account:
        # a bot that ignored it would route into another bot's bindings.
        if str(getattr(adapter, "account", DEFAULT_ACCOUNT)) != account:
            raise ValueError(f"{platform} adapter did not take account {account!r}")
        return outgoing.wrap(adapter)  # whatever it sends is masked

    def _lease_holder(self, fingerprint: str, bot: BotKey) -> str | None:
        holder = self._lease.get(fingerprint)
        return _bot_label(holder) if holder and holder != bot else None

    async def _start_bot(self, platform: str, account: str, secret: dict[str, Any] | None = None) -> str | None:
        """Start (or restart) one bot. Returns an error string or None."""
        bot = (platform, account)
        await self._stop_bot(platform, account)
        acct = self.store.accounts().get(bot)
        if acct is None:
            return "not configured"
        changed_hosts = _plugin_hosts_changed(platform, acct["config"])
        if changed_hosts is not None:
            # Reinstalled with other hosts: the user confirms them before the token goes there.
            err = notices.text(await self._lang(), "plugin_hosts_changed", hosts=", ".join(changed_hosts))
            self._errors[bot] = err
            return err
        try:
            if secret is None:
                secret = await self._load_secret(platform, account)
            if not secret:
                raise ValueError(notices.text(await self._lang(), "no_credential"))
            self._secret_hints[bot] = _mask_secret(secret)
            for value in secret.values():
                if isinstance(value, str):
                    redact.add_secret(value)
            adapter = self._build(platform, account, acct["config"], secret)
        except Exception as exc:  # noqa: BLE001 — surfaced as the bot's status
            self._errors[bot] = str(exc)
            return str(exc)
        fp = adapter.token_fingerprint()
        holder = self._lease_holder(fp, bot)
        if holder:
            err = notices.text(await self._lang(), "token_leased", holder=holder)
            self._errors[bot] = err
            return err
        self._lease[fp] = bot
        self._errors.pop(bot, None)
        self._adapters[bot] = adapter
        try:
            await run_in_db_thread(self.store.adopt_chats, platform, _bot_key(adapter))
        except Exception as exc:  # noqa: BLE001 — only the picker's list depends on it
            log.warning("channels: adopting seen chats for %s failed: %s", platform, exc)

        async def emit(msg: InboundMessage) -> None:
            await self.handle_inbound(msg)

        if hasattr(adapter, "on_managed_bot"):
            async def on_managed_bot(update: dict[str, Any]) -> None:
                self._on_managed_bot(platform, account, adapter, update)

            adapter.on_managed_bot = on_managed_bot
        if hasattr(adapter, "on_missed_updates"):
            async def on_missed_updates(count: int) -> None:
                self._on_missed_updates(bot, count)

            adapter.on_missed_updates = on_missed_updates
        if hasattr(adapter, "command_language"):
            # Telegram describes its "/" menu in the language the rest of Navide speaks.
            adapter.command_language = lambda: self.chat_language(self._seams.ui_settings())
        await adapter.start(emit)
        await self._replay_inbound(bot)
        await self._report_lost_kept(bot)
        await self._report_lost_replies(bot)
        return None

    async def _stop_bot(self, platform: str, account: str) -> None:
        bot = (platform, account)
        adapter = self._adapters.pop(bot, None)
        if adapter is None:
            return
        for fp, holder in list(self._lease.items()):
            if holder == bot:
                del self._lease[fp]
        try:
            await adapter.stop()
        except Exception:  # noqa: BLE001
            log.exception("channels: stopping %s failed", _bot_label(bot))

    async def refresh_plugin_platforms(self) -> None:
        """The Host announced the plugin platforms again: start the enabled bots of one
        that arrived (or whose plugin changed version), stop those whose plugin left."""
        changed = False
        async with self._lock:
            for (platform, account), acct in self.store.accounts().items():
                if not is_plugin_platform(platform):
                    continue
                bot = (platform, account)
                spec = plugin_platform(platform)
                running = self._adapters.get(bot)
                if spec is None:
                    if running is not None:
                        await self._stop_bot(platform, account)
                    self._errors[bot] = notices.text(await self._lang(), "plugin_platform_gone")
                    changed = True
                elif (self.store.global_enabled() and acct["enabled"]
                      and (running is None or getattr(running, "plugin_version", "") != spec.plugin_version)):
                    await self._start_bot(platform, account)
                    changed = True
        if changed:
            await self._changed()
            await self.broadcast_status_changes()

    # --- status -----------------------------------------------------------------

    def _status_of(self, platform: str, account: str = DEFAULT_ACCOUNT) -> dict[str, Any]:
        bot = (platform, account)
        adapter = self._adapters.get(bot)
        if adapter is not None:
            return dataclasses.asdict(adapter.status)
        status: dict[str, Any] = {
            "lifecycle": "stopped", "connected": False, "reconnect_attempts": 0,
            "last_error": "", "last_connected_at": None, "last_inbound_at": None, "identity": "",
            "display_name": "",
        }
        if bot in self._errors:
            status["lifecycle"] = "blocked"
            status["last_error"] = self._errors[bot]
        return status

    async def _status_watch(self) -> None:
        while True:
            await asyncio.sleep(STATUS_POLL_S)
            try:
                await self.broadcast_status_changes()
            except Exception:  # noqa: BLE001
                log.exception("channels: status broadcast failed")

    async def broadcast_status_changes(self) -> None:
        bots = {(p, DEFAULT_ACCOUNT) for p in all_platforms()} | set(self._adapters) | set(self._errors) | set(self._last_status)
        for platform, account in sorted(bots):
            status = self._status_of(platform, account)
            if self._last_status.get((platform, account)) != status:
                self._last_status[(platform, account)] = status
                await self._seams.broadcast("channels.status",
                                            {"platform": platform, "account": account, "status": status})

    # unbind_many holds channels.changed so a batch goes out as one event.
    _changed_hold = 0
    _changed_missed = False

    async def _changed(self) -> None:
        if self._changed_hold:
            self._changed_missed = True
            return
        await self._seams.broadcast("channels.changed", {})

    # --- WS-facing API ------------------------------------------------------------

    def _sync_bindings(self) -> bool:
        """Follow panes to their current ids (an app restart re-registers every
        pane under a new id with its old ones as aliases). True if any moved."""
        changed = False
        bindings = self.store.bindings()
        taken = {b.pane_id for b in bindings}
        for b in bindings:
            current = self._seams.resolve_pane(b.pane_id)
            if current and current != b.pane_id and current not in taken:
                if self.store.rename_pane(b.pane_id, current):
                    self.mirror.rename_pane(b.pane_id, current)
                    self._take_run(b.pane_id, current)
                    taken.discard(b.pane_id)
                    taken.add(current)
                    changed = True
        if changed and self._loop is not None:
            self._spawn(self._changed())
        return changed

    def _bot_state(self, platform: str, account: str, acct: dict[str, Any] | None,
                   bindings: list[Binding] | None = None,
                   directory: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
        adapter = self._adapters.get((platform, account))
        config = acct["config"] if acct else {}
        status = self._status_of(platform, account)
        summary = [self._binding_summary(b, directory or {}) for b in bindings or []]
        seen = self.store.chats_last_seen(platform, _bot_key(adapter)) if adapter is not None else None
        activity = [t for t in (status.get("last_inbound_at"), seen, *(b["created_at"] for b in summary)) if t]
        return {
            "account": account,
            "name": str(config.get("name") or ""),
            "configured": acct is not None,
            "enabled": bool(acct and acct["enabled"]),
            "status": status,
            "config": {**config, "secret_hint": self._secret_hints.get((platform, account), "")},
            "capabilities": dataclasses.asdict(adapter.capabilities) if adapter is not None else None,
            "bot_id": str(getattr(adapter, "bot_id", "") or "") if platform == "telegram" else "",
            "bindings": summary,
            "last_activity_at": max(activity) if activity else None,
            **({"plugin_hosts_pending": pending}
               if acct and (pending := _plugin_hosts_changed(platform, config)) is not None else {}),
        }

    def _binding_summary(self, binding: Binding, directory: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """Where one binding of a bot points, for its row in the Settings list."""
        pane = self._pane_info(binding, directory)
        workspace = pane["workspace_path"] or binding.workspace_path
        return {
            "pane_id": self._seams.resolve_pane(binding.pane_id) or binding.pane_id,
            "pane_name": pane["name"],
            "pane_exists": pane["exists"],
            "workspace_path": workspace,
            "workspace_name": os.path.basename(workspace.rstrip("/\\")) if workspace else "",
            "chat_title": binding.title,
            "created_at": binding.created_at,
        }

    def list(self) -> dict[str, Any]:
        """Per platform: its bots under ``accounts`` ("default" first), and the first
        bot's state flattened onto the platform as before several bots existed."""
        self._sync_bindings()
        accounts = self.store.accounts()
        directory = {str(p.get("pane_id")): p for p in self._seams.pane_directory()}
        by_bot: dict[BotKey, list[Binding]] = {}
        for b in self.store.bindings():
            by_bot.setdefault((b.platform, b.account), []).append(b)
        platforms = []
        # A plugin platform whose plugin is gone still lists its bots, so they can be removed.
        orphaned = sorted({p for p, _a in accounts if is_plugin_platform(p) and p not in all_platforms()})
        for platform in (*all_platforms(), *orphaned):
            bots = [self._bot_state(platform, a, acct, by_bot.get((p, a)), directory)
                    for (p, a), acct in accounts.items() if p == platform]
            first = bots[0] if bots else self._bot_state(platform, DEFAULT_ACCOUNT, None)
            spec = plugin_platform(platform)
            platforms.append({
                "platform": platform,
                "configured": bool(bots),
                "enabled": any(b["enabled"] for b in bots),
                "status": first["status"],
                "config": first["config"],
                "capabilities": first["capabilities"],
                "accounts": bots,
                **({"plugin": spec.public() if spec else None} if is_plugin_platform(platform) else {}),
            })
        return {"enabled": self.store.global_enabled(), "platforms": platforms}

    async def configure(self, platform: str, config: dict[str, Any], secret: dict[str, Any] | None,
                        account: str = DEFAULT_ACCOUNT) -> dict[str, Any]:
        _check_platform(platform)
        _check_account(account)
        bot = (platform, account)
        config = {k: v for k, v in (config or {}).items() if k not in ("secret_hint", "account", PLUGIN_HOSTS_KEY)}
        spec = plugin_platform(platform) if is_plugin_platform(platform) else None
        if spec is not None:
            # Adding or editing the bot showed these hosts ("This bot's token is sent to").
            config[PLUGIN_HOSTS_KEY] = ",".join(sorted(spec.hosts))
        async with self._lock:
            if secret is not None:
                # Refuse a token another bot already polls with before storing anything.
                try:
                    probe = self._build(platform, account, config, secret)
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "error": str(exc)}
                holder = self._lease_holder(probe.token_fingerprint(), bot)
                if holder:
                    return {"ok": False, "error": notices.text(await self._lang(), "token_leased", holder=holder)}
                write = asyncio.ensure_future(self._seams.write_secret(
                    _secret_name(platform, account), json.dumps(secret, separators=(",", ":"), ensure_ascii=True)
                ))
                self._secret_writes[bot] = write
                write.add_done_callback(
                    lambda done, bot=bot: self._secret_writes.pop(bot, None)
                    if self._secret_writes.get(bot) is done else None
                )
                await asyncio.shield(write)
            await run_in_db_thread(self.store.upsert_account, platform, config, account=account)
            err = None
            acct = self.store.accounts()[bot]
            if self.store.global_enabled() and acct["enabled"]:
                err = await self._start_bot(platform, account, secret)
        await self._changed()
        await self.broadcast_status_changes()
        return {"ok": err is None, "platform": platform, "account": account, **({"error": err} if err else {})}

    async def quick_add(self, platform: str, config: dict[str, Any], secret: dict[str, Any] | None,
                        account: str, link_target: str = "") -> dict[str, Any]:
        """Add a new bot in one step: ``configure`` it, wait until the platform accepted
        its credential, name it after its identity when unnamed, and with ``link_target``
        hand back a link invite (as ``link_create``). Any failure removes everything this
        call stored; ``reason`` is "rejected" (credential refused), "network" (the platform
        could not be reached), "timeout" or "invalid" (refused before connecting). A success
        may carry ``warning`` "conflict": another program polls the same bot. The whole call
        ends within QUICK_ADD_DEADLINE_S."""
        _check_platform(platform)
        _check_account(account)
        try:
            return await asyncio.wait_for(self._quick_add(platform, config, secret, account, link_target),
                                          QUICK_ADD_DEADLINE_S)
        except asyncio.TimeoutError:
            bot = (platform, account)
            self._undo_quick_add(platform, account)  # e.g. cancelled after it succeeded, while naming it
            return {"ok": False, "reason": "timeout",
                    "error": f"adding {_bot_label(bot)} did not finish within {QUICK_ADD_DEADLINE_S:g}s"}

    async def _quick_add(self, platform: str, config: dict[str, Any], secret: dict[str, Any] | None,
                         account: str, link_target: str) -> dict[str, Any]:
        bot = (platform, account)
        if bot in self.store.accounts() or bot in self._quick_adding:
            return {"ok": False, "reason": "invalid", "error": f"{_bot_label(bot)} is already configured"}
        if not self.store.global_enabled():
            return {"ok": False, "reason": "invalid", "error": "chat channels are turned off"}
        self._quick_adding.add(bot)
        try:
            result = await self.configure(platform, config, secret, account)
            if not result.get("ok"):
                if bot in self.store.accounts():  # stored, but the bot could not start
                    await self._discard_bot(platform, account)
                return {"ok": False, "reason": "invalid", "error": result.get("error") or "configure failed"}
            adapter = self._adapters.get(bot)
            if adapter is None:  # stored but never started (channels turned off meanwhile): unverified
                await self._discard_bot(platform, account)
                return {"ok": False, "reason": "invalid", "error": "the bot did not start"}
            failure = await self._await_first_login(bot, adapter)
            if failure is not None and "reason" in failure:
                await self._discard_bot(platform, account)
                return {"ok": False, **failure}
        except BaseException:
            # Cancelled (the asking window went away, the deadline passed) or failed midway:
            # the caller never hears of this bot, so it must not stay.
            self._undo_quick_add(platform, account)
            raise
        finally:
            if bot not in self._quick_add_undos:
                self._quick_adding.discard(bot)
        # The name stays the user's own label: the handle is read live from the bot
        # (status.identity), so a later token change cannot leave a stale one behind.
        identity = adapter.status.identity
        await self._changed()
        name = str(((self.store.accounts().get(bot) or {}).get("config") or {}).get("name") or "")
        link = self.link_create(platform, link_target, account) if link_target else {}
        return {"ok": True, "platform": platform, "account": account, "name": name, "identity": identity,
                "link": {k: v for k, v in link.items() if k != "ok"} if link.get("ok") else None,
                **(failure or {})}

    async def _await_first_login(self, bot: BotKey, adapter: ChannelAdapter) -> dict[str, str] | None:
        """None once ``adapter`` reached ready, or reported an identity when it says that
        proves the credential (or never reports progress at all), and {"warning": "conflict"}
        when its first poll then found another program holding the bot; otherwise why it did
        not within QUICK_ADD_TIMEOUT_S ("network" when the adapter heard nothing back)."""
        status = adapter.status
        identity_proves = bool(getattr(adapter, "identity_confirms_credential", False))
        # An adapter that never left "stopped" has no login signal to wait for.
        if status.lifecycle == "stopped":
            return None
        loop = asyncio.get_running_loop()

        async def settled() -> dict[str, str] | None:
            proven_at: float | None = None
            while True:
                if status.lifecycle == "blocked":
                    return {"reason": "rejected", "error": status.last_error or "credential rejected"}
                if status.lifecycle == "ready" or (identity_proves and status.identity):
                    if getattr(adapter, "conflict", False):
                        return {"warning": "conflict"}
                    if getattr(adapter, "polled", True):
                        return None
                    proven_at = proven_at if proven_at is not None else loop.time()
                    if loop.time() - proven_at >= QUICK_ADD_CONFLICT_CHECK_S:
                        return None
                if self._adapters.get(bot) is not adapter:
                    return {"reason": "invalid", "error": "the bot was stopped while connecting"}
                await asyncio.sleep(QUICK_ADD_POLL_S)

        try:
            return await asyncio.wait_for(settled(), QUICK_ADD_TIMEOUT_S)
        except asyncio.TimeoutError:
            if status.lifecycle == "ready" or (identity_proves and status.identity):
                return None  # proven, only the first poll was still out
            detail = f": {status.last_error}" if status.last_error else ""
            reason = "network" if getattr(adapter, "unreachable", False) else "timeout"
            return {"reason": reason, "error": f"no answer from {bot[0]} within {QUICK_ADD_TIMEOUT_S:g}s{detail}"}

    def _undo_quick_add(self, platform: str, account: str) -> None:
        """Discard a half-added bot in the background, never waited for: the lock the undo
        needs may be what held the quick add up. The bot stays reserved in _quick_adding
        until it is gone, so adding it again cannot race the undo; a second call is a no-op."""
        bot = (platform, account)
        pending_write = self._secret_writes.get(bot)
        if bot in self._quick_add_undos or (
            bot not in self.store.accounts() and bot not in self._adapters and pending_write is None
        ):
            return
        self._quick_adding.add(bot)

        async def undo() -> None:
            try:
                if pending_write is not None:
                    # Cancelled mid-store: let the write land, then delete what it wrote.
                    with contextlib.suppress(Exception):
                        await pending_write
                await self._discard_bot(platform, account)
            except Exception:  # noqa: BLE001
                log.exception("channels: undoing the quick add of %s failed", _bot_label(bot))
            finally:
                self._quick_add_undos.pop(bot, None)
                self._quick_adding.discard(bot)

        self._quick_add_undos[bot] = asyncio.ensure_future(undo())

    async def _discard_bot(self, platform: str, account: str) -> None:
        """Undo a quick add: the connection, the stored credential and every row of the bot."""
        bot = (platform, account)
        async with self._lock:
            await self._stop_bot(platform, account)
            try:
                await self._seams.write_secret(_secret_name(platform, account), None)
            except Exception:  # noqa: BLE001 — the rows must go even when the vault fails
                log.exception("channels: deleting the credential of %s failed", _bot_label(bot))
            self._errors.pop(bot, None)
            self._secret_hints.pop(bot, None)
            await run_in_db_thread(self.store.remove_account, platform, account)
        await self._changed()
        await self.broadcast_status_changes()

    # --- Telegram Managed Bots ----------------------------------------------------------

    def managed_create(self, manager: str, username: str = "", name: str = "") -> dict[str, Any]:
        """A t.me/newbot link that creates a bot managed by Telegram bot ``manager``; once
        Telegram reports it (``_on_managed_bot``) it is quick added as a new Navide bot."""
        _check_account(manager)
        adapter = self._adapters.get(("telegram", manager))
        if adapter is None:
            return {"ok": False, "error": f"{_bot_label(('telegram', manager))} is not connected"}
        identity = adapter.status.identity
        if not identity.startswith("@"):
            return {"ok": False, "error": f"{_bot_label(('telegram', manager))} has not logged in yet"}
        if not getattr(adapter.status, "can_manage_bots", False):
            return {"ok": False, "error": f"Bot Management Mode is off for {identity}"}
        # Only a linked user's creation is ever added (_on_managed_bot), so without one the
        # link could only make a bot Navide then refuses.
        if not self.gate.has_linked("telegram", manager):
            return {"ok": False, "reason": "manager_not_linked",
                    "error": f"no user is linked to {identity} yet; link one before creating a bot through it"}
        manager_username = identity[1:]
        if username and not _TELEGRAM_USERNAME_RE.match(username):
            return {"ok": False, "error": f"invalid username {username!r}"}
        username = username or _default_managed_username(manager_username)
        name = name or MANAGED_DEFAULT_NAME
        request = _ManagedRequest(secrets.token_hex(8), manager, username)
        self._managed[request.request_id] = request
        request.timer = self._spawn(self._expire_managed(request))
        url = f"https://t.me/newbot/{manager_username}/{username}?name={quote(name, safe='')}"
        return {"ok": True, "request_id": request.request_id, "url": url}

    async def _expire_managed(self, request: _ManagedRequest) -> None:
        await asyncio.sleep(MANAGED_REQUEST_TTL_S)
        if self._managed.pop(request.request_id, None) is not None:
            await self._seams.broadcast("channels.managed_created", {
                "request_id": request.request_id, "ok": False, "reason": "timeout",
                "error": f"no bot was created within {MANAGED_REQUEST_TTL_S:g}s",
            })

    def _on_managed_bot(self, platform: str, manager: str, adapter: ChannelAdapter, update: dict[str, Any]) -> None:
        """A ManagedBotUpdated from ``manager``. It is taken only when ``manager`` has an open
        request and the creator is a user linked to ``manager``; a creator who is not linked
        ends the request at once (the bot exists in Telegram, so waiting it out would only
        prompt a retry and a second bot); anything else (a token or owner change of a bot
        already here, a bot with no request) is only logged."""
        creator = str((update.get("user") or {}).get("id") or "")
        bot = update.get("bot") or {}
        bot_id = str(bot.get("id") or "")
        label = _bot_label((platform, manager))
        if not bot_id:
            log.warning("channels: %s sent a managed_bot update without a bot", label)
            return
        if any(p == platform and str(getattr(ad, "bot_id", "")) == bot_id for (p, _a), ad in self._adapters.items()):
            log.info("channels: %s reported a token or owner change of bot %s, already added; ignored", label, bot_id)
            return
        open_requests = [r for r in self._managed.values() if r.manager == manager]
        if not open_requests:
            log.info("channels: %s reported bot %s with no open create request; ignored", label, bot_id)
            return
        username = str(bot.get("username") or "").lower()
        request = next((r for r in open_requests if r.username.lower() == username), open_requests[0])
        del self._managed[request.request_id]
        if request.timer is not None:
            request.timer.cancel()
        if not self.gate.is_allowed(platform, creator, manager):
            log.warning("channels: bot %s was created through %s by user %s, who is not linked to it; not added",
                        bot_id, label, creator)
            self._spawn(self._seams.broadcast("channels.managed_created", {
                "request_id": request.request_id, "ok": False, "created": True, "reason": "creator_not_linked",
                "error": f"bot {bot_id} was created by Telegram user {creator}, who is not linked to {label}",
            }))
            return
        self._spawn(self._managed_handoff(request, adapter, int(bot_id)))

    async def _managed_handoff(self, request: _ManagedRequest, adapter: Any, bot_id: int) -> None:
        # Past this point the bot exists in Telegram whatever happens here; Navide cannot delete it.
        event: dict[str, Any] = {"request_id": request.request_id, "created": True}
        try:
            token = await adapter.managed_bot_token(bot_id)
        except Exception as exc:  # noqa: BLE001 — reported to the window that asked
            log.warning("channels: reading the token of managed bot %s failed: %s", bot_id, exc)
            event.update(ok=False, reason="token_unavailable", error=redact.redact_always(str(exc)))
        else:
            account = self._new_account_id()
            try:
                result = await self.quick_add("telegram", {}, {"token": token}, account, "direct")
            except Exception as exc:  # noqa: BLE001 — the window waiting on this request must hear back
                log.exception("channels: adding managed bot %s failed", bot_id)
                result = {"ok": False, "reason": "invalid", "error": f"{type(exc).__name__}: {exc}"}
            if result.get("ok"):
                event.update(ok=True, account=account, name=result.get("name") or "", link=result.get("link"))
            else:
                event.update(ok=False, reason=result.get("reason") or "invalid", error=result.get("error") or "")
        await self._seams.broadcast("channels.managed_created", event)

    def _new_account_id(self) -> str:
        """A fresh bot id in the renderer's ``newAccountId`` shape."""
        taken = {a for (_p, a) in self.store.accounts()} | {a for (_p, a) in self._adapters}
        while True:
            account = f"bot-{secrets.token_hex(3)}"
            if account not in taken:
                return account

    async def rename_account(self, platform: str, account: str, name: str) -> dict[str, Any]:
        """A bot's display name only: its id, credential and connection stay as they are."""
        _check_platform(platform)
        _check_account(account)
        async with self._lock:
            acct = self.store.accounts().get((platform, account))
            if acct is None:
                return {"ok": False, "error": "not configured"}
            config = {**acct["config"], "name": name.strip()}
            if not config["name"]:
                del config["name"]
            await run_in_db_thread(self.store.upsert_account, platform, config, account=account)
        await self._changed()
        return {"ok": True}

    async def set_enabled(self, platform: str, enabled: bool, account: str = DEFAULT_ACCOUNT) -> dict[str, Any]:
        _check_platform(platform)
        _check_account(account)
        async with self._lock:
            if not await run_in_db_thread(self.store.set_account_enabled, platform, enabled, account):
                return {"ok": False, "error": "not configured"}
            err = None
            if not enabled:
                await self._stop_bot(platform, account)
                self._errors.pop((platform, account), None)
            elif self.store.global_enabled():
                err = await self._start_bot(platform, account)
        await self._changed()
        await self.broadcast_status_changes()
        return {"ok": err is None, **({"error": err} if err else {})}

    async def confirm_plugin_hosts(self, platform: str, account: str = DEFAULT_ACCOUNT) -> dict[str, Any]:
        """The user accepted the hosts a reinstalled plugin now sends this bot's token to:
        record them and start the bot if it is enabled."""
        _check_platform(platform)
        _check_account(account)
        bot = (platform, account)
        spec = plugin_platform(platform) if is_plugin_platform(platform) else None
        async with self._lock:
            acct = self.store.accounts().get(bot)
            if spec is None or acct is None:
                return {"ok": False, "error": "not configured"}
            config = {**acct["config"], PLUGIN_HOSTS_KEY: ",".join(sorted(spec.hosts))}
            await run_in_db_thread(self.store.upsert_account, platform, config, account=account)
            self._errors.pop(bot, None)
            err = None
            if self.store.global_enabled() and acct["enabled"]:
                err = await self._start_bot(platform, account)
        await self._changed()
        await self.broadcast_status_changes()
        return {"ok": err is None, **({"error": err} if err else {})}

    async def set_global_enabled(self, enabled: bool) -> dict[str, Any]:
        async with self._lock:
            await run_in_db_thread(self.store.set_global_enabled, enabled)
            if not enabled:
                self._cancel_workers()
                for platform, account in list(self._adapters):
                    await self._stop_bot(platform, account)
                for pending in self._pending.values():
                    if pending.task:
                        pending.task.cancel()
                self._pending.clear()
            else:
                for (platform, account), acct in self.store.accounts().items():
                    if acct["enabled"]:
                        await self._start_bot(platform, account)
        await self._changed()
        await self.broadcast_status_changes()
        return {"ok": True}

    async def remove(self, platform: str, account: str | None = None) -> dict[str, Any]:
        """Remove one bot (``account``), or with none the whole platform: every bot,
        its allowlist, pairing requests and seen chats."""
        _check_platform(platform)
        if account is not None:
            _check_account(account)
        async with self._lock:
            known = {a for (p, a) in self.store.accounts() if p == platform}
            known |= {a for (p, a) in self._adapters if p == platform}
            accounts = [account] if account is not None else sorted(known | {DEFAULT_ACCOUNT})
            for acc in accounts:
                await self.group_chats.bot_going(platform, acc)
                await self._stop_bot(platform, acc)
                await self._seams.write_secret(_secret_name(platform, acc), None)
                if acc == DEFAULT_ACCOUNT:
                    await self._seams.write_secret(_legacy_secret_name(platform), None)
                self._errors.pop((platform, acc), None)
                self._secret_hints.pop((platform, acc), None)
            if account is None:
                await run_in_db_thread(self.store.remove_platform, platform)
            else:
                await run_in_db_thread(self.store.remove_account, platform, account)
            self._forget_lost(f"{platform}:" if account is None else f"{platform}:{account}:", prefix=True)
            for pane_id, p in list(self._pending.items()):
                if p.loc.platform == platform and (account is None or p.loc.account == account):
                    self._drop_pending(pane_id)
        await self._changed()
        await self.broadcast_status_changes()
        return {"ok": True}

    def pairing_list(self, platform: str | None) -> dict[str, Any]:
        self.gate.prune()
        # "invite": the request came from a redeemed link code (see ``_link_chat``).
        return {"ok": True, "requests": [
            {**r.public(), "source": "invite" if (r.platform, r.code) in self._pending_links else "pairing"}
            for r in self.store.list_pairing(platform or None)]}

    async def pairing_approve(self, platform: str, code: str) -> dict[str, Any]:
        via_invite = (platform, normalize_code(code)) in self._pending_links
        req = self.gate.approve(platform, code, "invite" if via_invite else "pairing")
        if req is None:
            return {"ok": False, "error": notices.text(await self._lang(), "unknown_code")}
        pending_link = self._pending_links.pop((platform, req.code), None)
        if pending_link is not None:
            # An invite redeemed by this sender: approving it completes that link.
            invite_code, link_msg = pending_link
            adapter = self._adapters.get((platform, req.account))
            if adapter is None:
                await self._link_failed(platform, invite_code, f"{platform} is not connected")
                await self._changed()
            else:
                await self._complete_link(adapter, link_msg, invite_code)
            await self._seams.pairing_decided(platform, req.code, True)
            return {"ok": True, "sender_id": req.sender_id}
        # Only the bot the sender wrote to can DM them back (it is stored with the request).
        adapter = self._adapters.get((platform, req.account))
        # The approved sender's DM is a chat the pane picker can offer right away.
        # The approval above already stands, so a failed write must not undo it.
        if adapter is None:
            log.warning("channels: approval notice for %s not sent: %s is not connected",
                        req.sender_id, _bot_label((platform, req.account)))
        else:
            try:
                await run_in_db_thread(self.store.remember_chat, platform, _bot_key(adapter), req.chat_id, req.sender_name,
                                         "direct", False, int(time.time()))
            except Exception as exc:  # noqa: BLE001
                log.warning("channels: remembering approved DM on %s failed: %s", platform, exc)
        if adapter is not None:
            try:
                await adapter.send_text(Location(platform, req.account, req.chat_id),
                                        notices.text(await self._lang(), "pairing_approved"))
            except Exception:  # noqa: BLE001
                log.warning("channels: approval notice to %s failed", platform)
        await self._changed()
        await self._seams.pairing_decided(platform, req.code, True)
        return {"ok": True, "sender_id": req.sender_id}

    async def pairing_reject(self, platform: str, code: str) -> dict[str, Any]:
        req = self.gate.reject(platform, code)
        pending_link = self._pending_links.pop((platform, req.code), None) if req else None
        if pending_link is not None:
            await self._link_failed(platform, pending_link[0], "the link was rejected")
        await self._changed()
        if req is not None:
            await self._seams.pairing_decided(platform, req.code, False)
        return {"ok": req is not None, **({} if req else {"error": "unknown code"})}

    def link_create(self, platform: str, target: str, account: str = DEFAULT_ACCOUNT) -> dict[str, Any]:
        """A one-time code that links whoever sends it to the bot once the user approves
        them (see ``_link_chat``)."""
        _check_platform(platform)
        _check_account(account)
        target = target or "direct"
        if target not in LINK_TARGETS:
            return {"ok": False, "error": f"unknown target {target!r}"}
        adapter = self._adapters.get((platform, account))
        if adapter is None:
            return {"ok": False, "error": f"{_bot_label((platform, account))} is not connected"}
        invite = self.invites.create(platform, target, account)
        link_url = getattr(adapter, "link_url", None)
        url = link_url(invite.code, target) if callable(link_url) else ""
        return {"ok": True, "platform": platform, "code": invite.code, "target": target,
                "expires_at": invite.expires_at, "url": url or None}

    def allow_list(self, platform: str | None) -> dict[str, Any]:
        # "shared": a Telegram id that stands for many people; the gate refuses it, and the
        # UI offers to remove a row that names one (written before that rule).
        return {"ok": True, "entries": [{**e, "shared": is_shared_sender(e["platform"], e["sender_id"])}
                                        for e in self.store.list_allow(platform or None)]}

    async def allow_remove(self, platform: str, sender_id: str, account: str = DEFAULT_ACCOUNT) -> dict[str, Any]:
        _check_account(account)
        removed = await run_in_db_thread(self.store.remove_allow, platform, sender_id, account)
        await self._changed()
        return {"ok": removed, **({} if removed else {"error": "not found"})}

    def locations(self, platform: str, account: str = DEFAULT_ACCOUNT) -> dict[str, Any]:
        _check_account(account)
        adapter = self._adapters.get((platform, account))
        # Only the running bot's chats: another token's bot may not be in them.
        chats = self.store.chats(platform, _bot_key(adapter)) if adapter is not None else []
        merged: dict[str, dict[str, Any]] = {c["chat_id"]: c for c in chats}
        known = getattr(adapter, "known_locations", None)
        if callable(known):
            for loc in known():
                merged[str(loc.get("chat_id"))] = {**merged.get(str(loc.get("chat_id")), {}), **loc}
        return {"ok": True, "locations": list(merged.values())}

    def all_locations(self) -> dict[str, Any]:
        """locations() of every running bot in one answer, for a picker listing them all."""
        return {"ok": True, "bots": [{"platform": platform, "account": account,
                                      "locations": self.locations(platform, account)["locations"]}
                                     for platform, account in sorted(self._adapters)]}

    def _chat_usable(self, platform: str, account: str, chat_id: str, kind: str) -> bool:
        """Whether a message from this chat can pass the sender gate. A Telegram DM's chat
        id is its user's id, so that one sender is asked about. Any other chat (a group,
        another platform's DM, a kind not known) names no sender here: all that can be
        said is that a bot with nobody allowed refuses everyone."""
        if platform == "telegram" and kind in TELEGRAM_DIRECT_KINDS:
            return self.gate.is_allowed(platform, chat_id, account)
        return self.gate.has_linked(platform, account)

    def _bound_needs_approval(self, lang: str, name: str, loc: Location) -> str:
        """What a refused chat is told when bound: the code already waiting for it, else how to get one."""
        self.gate.prune()
        req = next((r for r in self.store.list_pairing(loc.platform, loc.account) if r.chat_id == loc.chat_id), None)
        how = (notices.text(lang, "approve_code", code=f"{req.code[:4]}-{req.code[4:]}") if req
               else notices.text(lang, "approve_send_first"))
        return notices.text(lang, "bound_needs_approval", name=name, how=how)

    async def bind(self, pane_id: str, pane_name: str, platform: str, mode: str,
                   chat_id: str, thread_id: str = "", title: str = "", *, verbosity: str = "",
                   account: str = DEFAULT_ACCOUNT) -> dict[str, Any]:
        """``verbosity`` is the level the user chose; without one a re-bind keeps the
        pane's level and a new binding gets DEFAULT_VERBOSITY (replies only).
        ``account`` is the bot the chat is reached through."""
        _check_platform(platform)
        _check_account(account)
        if not pane_id or not chat_id:
            return {"ok": False, "error": "pane_id and chat_id are required"}
        level = normalize_verbosity(verbosity) if verbosity else None
        if verbosity and level is None:
            return {"ok": False, "error": f"verbosity must be one of {', '.join(VERBOSITIES)} (got {verbosity!r})"}
        # Restore placeholders are registered too, so they still resolve and bind.
        current = self._seams.resolve_pane(pane_id)
        if not current:
            return {"ok": False, "error": "pane not found"}
        pane_id = current
        if self._seams.is_login_pane(pane_id):
            return {"ok": False, "error": notices.text(await self._lang(), "login_pane")}
        adapter = self._adapters.get((platform, account))
        if adapter is None:
            return {"ok": False, "error": f"{_bot_label((platform, account))} is not connected"}
        if mode == "new":
            if not adapter.capabilities.create_location:
                return {"ok": False, "error": f"{platform} cannot create topics"}
            try:
                loc = await adapter.create_location(chat_id, title or pane_name or "Navide")
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}
        elif mode == "existing":
            loc = Location(platform, account, str(chat_id), str(thread_id or ""), title or pane_name)
            # A chat belongs to one pane at a time: never silently take it from another.
            # A holder whose pane no longer resolves closed without its unbind
            # reaching us; it must not lock the chat away for good.
            holder = next((b for b in self.store.bindings()
                           if b.location().key() == loc.key()
                           and self._seams.resolve_pane(b.pane_id) not in ("", pane_id)), None)
            if holder is not None:
                return {"ok": False, "error": notices.text(await self._lang(), "chat_taken"), "holder_pane_id": holder.pane_id}
            group_holder = self.group_chats.binding_at(loc.key())
            if group_holder is not None:
                group_name = await self.group_chats.chat_name(group_holder.group_chat_id) or group_holder.title
                return {"ok": False, "error": group_chat_bridge.text(await self._lang(), "taken_by_group",
                                                                     name=group_name)}
        else:
            return {"ok": False, "error": f"unknown mode {mode!r}"}
        previous = next((b for b in self.store.bindings() if b.pane_id == pane_id), None)
        same = previous is not None and previous.location().key() == loc.key()
        level = level or (previous.verbosity if previous else DEFAULT_VERBOSITY)
        try:
            binding = await run_in_db_thread(self.store.bind, pane_id, loc, verbosity=level)
        except LocationTaken as taken:  # a group chat bound it since the check above
            group_name = await self.group_chats.chat_name(taken.holder.group_chat_id) or taken.holder.title
            return {"ok": False, "error": group_chat_bridge.text(await self._lang(), "taken_by_group",
                                                                 name=group_name)}
        if not same:
            # Kept for the pane this chat drove until now, and for this pane from its old chat.
            self._drop_kept(binding)
            if previous is not None:
                self._drop_kept(previous)
        await self._remember_wake_target(binding, pane_id)
        if previous is not None and previous.location().key() != loc.key():
            # Moved to another chat: child topics left in the old one would keep
            # posting there and let its members drive the children.
            await self.mirror.release_children(pane_id)
        await self._changed()
        self.mirror.schedule_sync()  # children the pane already has get their topics now
        # Tell the chat which pane it now drives; off the request path like unbind,
        # on the chat's worker so a quick unbind's notice cannot overtake it.
        name = pane_name or loc.title or pane_id
        kind = next((str(c.get("kind") or "") for c in self.locations(platform, account)["locations"]
                     if str(c.get("chat_id")) == loc.chat_id), "")
        usable = self._chat_usable(platform, account, loc.chat_id, kind)
        lang = await self._lang()
        text = notices.text(lang, "bound", name=name) if usable else self._bound_needs_approval(lang, name, loc)
        self._enqueue(loc.key(), lambda: self._notice(adapter, loc, text))
        return {"ok": True, "binding": binding.public(), **({} if usable else {"needs_approval": True})}

    async def unbind(self, pane_id: str, *, reason: str = "", pane_name: str = "") -> dict[str, Any]:
        removed = await run_in_db_thread(self.store.unbind, pane_id)
        self._drop_pending(pane_id)
        self._left_runs.pop(pane_id, None)
        self._drop_held(pane_id)
        if removed:
            # What was kept for the chat's wake goes with the binding it was kept for.
            self._drop_kept(removed)
            self._forget_lost(removed.location().key())
            await self.mirror.release_children(pane_id)
            await self._changed()
            # Tell the chat it is no longer connected; off the request path so the
            # window's unbind returns without waiting on the platform.
            adapter = self._adapters.get((removed.platform, removed.account))
            if adapter is not None:
                name = pane_name or removed.title or pane_id
                lang = await self._lang()
                if reason == "unlinked":
                    text = wake.text(lang, "unlinked", name=name)
                else:
                    text = notices.text(lang, "unbound_closed" if reason == "closed" else "unbound", name=name)
                loc = removed.location()
                self._enqueue(loc.key(), lambda: self._notice(adapter, loc, text))
        return {"ok": True, "removed": removed is not None}

    async def park(self, pane_id: str, *, pane_name: str = "", workspace_path: str = "", session_id: str = "",
                   agent: str = "") -> dict[str, Any]:
        """A pane really closed: keep its binding, dormant, for the chat to wake it back (or
        start a new conversation) until someone unlinks it. Its chat is told, with the
        buttons. A child topic the mirror opened for a sub-pane goes, as before."""
        bound = next((b for b in self.store.bindings() if b.pane_id == pane_id), None)
        if bound is None:
            return {"ok": True, "parked": False}
        if bound.auto:
            return {**await self.unbind(pane_id, reason="closed", pane_name=pane_name), "parked": False}
        parked = await run_in_db_thread(self.store.park, pane_id, workspace_path=workspace_path,
                                        session_id=session_id, agent=agent)
        self._drop_pending(pane_id)
        self._left_runs.pop(pane_id, None)
        self._drop_held(pane_id)
        if parked is None:
            return {"ok": True, "parked": False}
        await self.mirror.release_children(pane_id)
        await self._changed()
        adapter = self._adapters.get((parked.platform, parked.account))
        if adapter is not None:
            lang = await self._lang()
            text = wake.text(lang, "parked", name=pane_name or parked.title or pane_id)
            loc = parked.location()
            buttons = _offer_buttons(lang, parked)
            if not adapter.capabilities.buttons:
                text += _typed_hint(buttons, wake.text(lang, "typed_hint", commands="{commands}"), parked.platform)
                buttons = []
            self._enqueue(loc.key(), lambda: self._notice(adapter, loc, text, buttons or None))
        return {"ok": True, "parked": True, "binding": parked.public()}

    async def wake_from_app(self, pane_id: str, *, fresh: bool = False) -> dict[str, Any]:
        """The window's wake of a dormant (or offline) binding, from the channel overview: the
        same seams as the chat's, without the chat's limits (the user is at the computer).
        The chat is told when it worked; a refusal carries the chat's wording."""
        binding = next((b for b in self.store.bindings() if b.pane_id == pane_id), None)
        if binding is None:
            return {"ok": False, "error": "no such binding"}
        lang = await self._lang()
        if self._seams.resolve_pane(pane_id) and self._seams.pane_live(self._seams.resolve_pane(pane_id)):
            return {"ok": True, "pane_id": self._seams.resolve_pane(pane_id), "message": wake.text(lang, "already_online")}
        if fresh or not binding.session_id:
            result = await self._seams.wake_fresh(pane_id, binding.workspace_path, binding.agent,
                                                  self._binding_name(binding))
        else:
            result = await self._seams.wake(pane_id, binding.workspace_path, binding.session_id)
        if not result.get("ok"):
            # The window's channels call reads `error` as the text to show, `reason` as the code.
            return {"ok": False, "reason": str(result.get("code") or ""), "error": wake.outcome_text(lang, result)}
        new_pane_id = str(result.get("pane_id") or pane_id)
        if self._successor_bound_elsewhere(result, binding, new_pane_id):
            return {"ok": False, "reason": "successor-bound",
                    "error": wake.text(lang, "succeeded_bound", name=self._binding_name(binding),
                                       to=str(result.get("pane_name") or new_pane_id))}
        if new_pane_id != pane_id:
            await run_in_db_thread(self.store.rename_pane, pane_id, new_pane_id)
        else:
            await run_in_db_thread(self.store.activate, pane_id)
        await self._changed()
        adapter = self._adapters.get((binding.platform, binding.account))
        if adapter is not None:
            loc = binding.location()
            text = wake.text(lang, "woke_app", name=self._binding_name(binding))
            self._enqueue(loc.key(), lambda: self._notice(adapter, loc, text))
        return {"ok": True, "pane_id": new_pane_id}

    async def _unlink_from_chat(self, msg: InboundMessage, binding: Binding, *, confirmed: bool) -> None:
        """/unlink asks once more; /unlink_confirm (its button) unbinds, and unbind tells the chat."""
        lang = await self._lang()
        if not confirmed:
            await self._reply(msg, wake.text(lang, "unlink_ask", name=self._binding_name(binding)),
                              buttons=[(wake.text(lang, "unlink_yes"), UNLINK_CONFIRM_CALLBACK),
                                       (wake.text(lang, "unlink_keep"), UNLINK_KEEP_CALLBACK)],
                              typed_hint=wake.text(lang, "typed_hint", commands="{commands}"))
            return
        await self.unbind(binding.pane_id, reason="unlinked", pane_name=self._binding_name(binding))

    @staticmethod
    def _binding_name(binding: Binding) -> str:
        return binding.title.removeprefix("↳ ") or binding.pane_id

    async def rebind(self, from_pane_id: str, to_pane_id: str) -> dict[str, Any]:
        """Move a binding to the pane that replaced ``from_pane_id`` (rebuild)."""
        if not from_pane_id or not to_pane_id:
            return {"ok": False, "error": "from_pane_id and to_pane_id are required"}
        if from_pane_id == to_pane_id or not await run_in_db_thread(self.store.rename_pane, from_pane_id, to_pane_id):
            return {"ok": True}
        self.mirror.rename_pane(from_pane_id, to_pane_id)
        self._drop_held(from_pane_id)
        pending = self._pending.pop(from_pane_id, None)
        if pending is not None:
            if pending.task:
                pending.task.cancel()
                pending.task = None
            self._pending[to_pane_id] = pending
            if pending.armed_at is not None:
                pending.task = self._spawn(self._while_running(to_pane_id, pending))
        self._take_run(from_pane_id, to_pane_id)
        binding = next((b for b in self.store.bindings() if b.pane_id == to_pane_id), None)
        await self._changed()
        return {"ok": True, **({"binding": binding.public()} if binding else {})}

    def _successor_bound_elsewhere(self, result: dict[str, Any], binding: Binding, pane_id: str) -> bool:
        """A wake that went to the pane taking ``binding``'s pane over, which another chat
        already drives: following it would give one pane two bindings."""
        return bool(result.get("succeeded")) and pane_id != binding.pane_id and any(
            b.pane_id == pane_id for b in self.store.bindings())

    async def hand_over(self, from_pane_id: str, to_pane_id: str, *, from_name: str = "",
                        to_name: str = "") -> dict[str, Any]:
        """A closed pane was taken over by another (pane_succession): its binding, parked or
        not, follows the successor, and its chat is told which pane it now drives. A successor
        already bound to a chat keeps its own; the closed pane's binding is then left as it was."""
        bound = next((b for b in self.store.bindings() if b.pane_id == from_pane_id), None)
        if bound is None or not to_pane_id or from_pane_id == to_pane_id:
            return {"ok": True, "moved": False}
        if any(b.pane_id == to_pane_id for b in self.store.bindings()):
            log.info("channels: %s took over %s but is bound to a chat already; %s kept its binding",
                     to_pane_id, from_pane_id, from_pane_id)
            return {"ok": True, "moved": False, "reason": "successor-bound"}
        await self.rebind(from_pane_id, to_pane_id)
        log.info("channels: the binding of %s follows the pane that took it over: %s",
                 from_pane_id, to_pane_id)
        adapter = self._adapters.get((bound.platform, bound.account))
        if adapter is not None:
            lang = await self._lang()
            text = wake.text(lang, "succeeded", name=from_name or self._binding_name(bound),
                             to=to_name or to_pane_id)
            loc = bound.location()
            self._enqueue(loc.key(), lambda: self._notice(adapter, loc, text))
        return {"ok": True, "moved": True}

    async def set_binding_options(self, pane_id: str, verbosity: str) -> dict[str, Any]:
        """How much of the pane's activity its chat receives; auto child topics follow."""
        level = normalize_verbosity(verbosity)
        if level is None:
            return {"ok": False, "error": f"verbosity must be one of {', '.join(VERBOSITIES)} (got {verbosity!r})"}
        pane_id = self._seams.resolve_pane(pane_id) or pane_id
        binding = await run_in_db_thread(self.store.set_verbosity, pane_id, level)
        if binding is None:
            return {"ok": False, "error": "this pane is not connected to a chat"}
        self.mirror.drop_hidden(binding.location(), level)
        stack = [pane_id]
        while stack:
            parent = stack.pop()
            for b in self.store.bindings():
                if b.auto and b.parent_pane_id == parent and b.verbosity != level:
                    await run_in_db_thread(self.store.set_verbosity, b.pane_id, level)
                    self.mirror.drop_hidden(b.location(), level)
                    stack.append(b.pane_id)
        await self._changed()
        return {"ok": True, "binding": binding.public()}

    def bindings(self) -> dict[str, Any]:
        self._sync_bindings()
        return {"ok": True, "bindings": [b.public() for b in self.store.bindings()],
                "group_chat_bindings": [b.public() for b in self.store.group_chat_bindings()]}

    # --- pane activity (app.pane_activity_listeners) --------------------------------

    def on_pane_activity(self, pane_id: str, entry: dict[str, Any] | None) -> None:
        """Sync listener registered in app.pane_activity_listeners. Never raises."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._handle_activity(pane_id, entry)
        else:
            loop.call_soon_threadsafe(self._handle_activity, pane_id, entry)

    def on_hook_reply(self, pane_id: str, text: str, log_ended: bool) -> None:
        """Sync listener registered in app.hook_reply_listeners. Never raises."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._handle_hook_reply(pane_id, text, log_ended)
        else:
            loop.call_soon_threadsafe(self._handle_hook_reply, pane_id, text, log_ended)

    def _handle_hook_reply(self, pane_id: str, text: str, log_ended: bool) -> None:
        """A Claude Stop hook brought the turn's final text itself: the same message the
        log's turn end carries, so the chat run waiting on this turn is answered now, not
        when the log reader gets to the line (minutes behind on a loaded machine, and never
        when a blocked Stop hook had the log's end of the turn downgraded). The log's own
        end of the turn, when it comes, is recognised by its text and not posted again.
        A turn the log already ended was answered from there; a turn no chat message asked
        for is left to the log, which mirrors it at the binding's verbosity, as before."""
        earlier = self._seams.hook_turn_msgs(pane_id)
        if self._seams.asked_for_handoff(pane_id):
            return  # left to the log
        pending = self._pending.get(pane_id)
        told = ""
        if pending is not None:
            told, pending.told = pending.told, ""
        # A turn that ended without words replies with its earlier chat blocks, if any.
        reply = _with_turn_msgs(earlier, text)
        if log_ended or not reply.strip():
            return
        if text.strip():
            self._last_turn_text[pane_id] = text  # as it is: /status masks what it shows
        if pending is None or pending.armed_at is None:
            return
        stopped = self._seams.hook_stopped_at(pane_id)
        if stopped is not None and time.time() - (self._clock() - pending.armed_at) > stopped:
            # Armed while the hook asked the window for a message: that message's run, not
            # the turn that ended here. This turn's words are left to the log.
            return
        self._close_run(pane_id, pending)
        if reply.strip() == told:
            # The log was read while this Stop was being decided, and posted it.
            self._spawn(self._finish_status(pending))
            return
        replied = self._hook_replied.setdefault(pane_id, deque(maxlen=HOOK_REPLIED_REMEMBERED))
        replied.append((time.time(), text.strip()))
        self._spawn(self._send_reply(pending, reply))

    def _take_hook_replied(self, pane_id: str, text: str, wall: Any) -> bool:
        """Whether a log turn end with ``text``, stamped ``wall`` (None when unstamped), is
        the log's copy of a turn a Stop hook already answered — and use that entry up, so
        a later turn that happens to end with the same words goes its own way (the
        transcript is in order: the answered turn's log end comes first). A copy written
        before the hook fired is stamped no later than the hook's arrival."""
        replied = self._hook_replied.get(pane_id)
        if not replied:
            return False
        wanted = text.strip()
        for item in replied:
            when, said = item
            if said == wanted and (wall is None or float(wall) <= when):
                replied.remove(item)
                return True
        return False

    def _handle_activity(self, pane_id: str, entry: dict[str, Any] | None) -> None:
        if entry is None:
            # Unregistered is not closed: a rebuild, detach or workspace switch
            # unregisters too. Only the running watch goes; the binding stays
            # until channels.unbind / channels.rebind.
            self._keep_run(pane_id)
            self._drop_pending(pane_id)
            self._retire_relay(pane_id, "relay_pane_gone")
            self._known_panes.discard(pane_id)
            self._hook_replied.pop(pane_id, None)
            self._last_turn_text.pop(pane_id, None)
            return
        if pane_id not in self._known_panes:
            # First activity from this id (e.g. after a restart): rebind by alias.
            self._known_panes.add(pane_id)
            self._sync_bindings()
            self._take_run(pane_id, pane_id)
        pending = self._pending.get(pane_id)
        blocked = entry.get("blocked_end")
        if blocked:
            # The turn ended in words, though its Stop hook kept the pane working.
            entry = {**entry, **blocked, "event_type": "turn_complete"}
        is_turn_end = entry.get("event_type") == "turn_complete"
        if entry.get("turn_start") or (
                is_turn_end and self._seams.pane_state(pane_id).get("display_status") != "awaiting"):
            self._asked_again.discard(pane_id)  # the turn is over (or was stopped, and a new one began)
        if is_turn_end:
            # A conversation started in the window, not from the chat, is what a later wake resumes.
            bound = next((b for b in self.store.bindings() if b.pane_id == pane_id), None)
            if bound is not None:
                self._spawn(self._remember_wake_target(bound, pane_id))
        if is_turn_end and entry.get("handoff"):
            return  # Navide's own errand: a chat message sent meanwhile is answered by its own turn
        final = str(entry.get("text") or "")
        source = str(entry.get("source") or "")
        if is_turn_end and final.strip():
            self._last_turn_text[pane_id] = final  # as it is: /status masks what it shows
        # MSG blocks the turn wrote before its final message ride along with it. A textless
        # turn end stays textless (its words may follow in a second line); its blocks are
        # held and posted if no words come.
        held_msgs = str(entry.get("turn_msgs") or "") if is_turn_end else ""
        if is_turn_end and entry.get("held_back"):
            self._tell_held_back(pane_id, entry, pending)
            return
        text = _with_turn_msgs(held_msgs, final) if final.strip() else final
        if source == "hook" and is_turn_end and (text.strip() or entry.get("log_ended")):
            # The log ended this turn before its hook came, and that log turn end has
            # already answered the run. The run armed now is the NEXT message's: a late
            # hook must not close it.
            return
        waiting = self._await_text.get(pane_id)
        if waiting and source != "hook":
            # The conversation log settles the oldest run a hook's turn end left waiting:
            # the log is in turn order, whatever arrived in the chat since.
            head = waiting[0]
            if is_turn_end:
                if text.strip():
                    self._settle_await(pane_id, text)
                else:
                    head.log_ended = True  # thinking only so far; the text may follow
                    head.held_msgs = held_msgs
                return
            if entry.get("turn_start") and head.log_ended:
                # The log moved on to the next prompt: that turn wrote no text.
                self._settle_await(pane_id, _with_turn_msgs(head.held_msgs, ""))
            elif entry.get("turn_start") and head.hook_wall is not None \
                    and float(entry.get("event_wall") or 0) > head.hook_wall:
                # A prompt written after the hook fired, and no end line for the hooked
                # turn before it (an interrupted turn): its text is not coming.
                self._lose_held(pane_id, head, "the log has no end for the turn")
        if is_turn_end and source == "log" \
                and self._take_hook_replied(pane_id, final, None if blocked else entry.get("event_wall")):
            # The log's end of a turn whose Stop hook already answered the chat with this
            # same text (_handle_hook_reply): posted once. Arriving late, it is neither the
            # reply to a run armed since nor a turn to mirror.
            return
        if is_turn_end and text.strip() and pane_id in self._textless \
                and (pending is None or pending.armed_at is None):
            # The text half of a turn end that came in two lines: the reply after all.
            held, timer, held_blocks = self._textless.pop(pane_id)
            timer.cancel()
            # Its own blocks, and the held ones too: the reader drops what it held at a
            # stop_hook_summary written between the halves. A block in both posts once.
            self._spawn(self._send_reply(held, _with_turn_msgs(held_blocks, text)))
            return
        # A hook's turn end is mirrored by nothing: the log's own turn end brings the text.
        if pending is None or pending.armed_at is None or not is_turn_end:
            if is_turn_end and source != "hook":
                told = self._mirror_unclaimed_turn(pane_id, text)
                if told and blocked and pending is not None:
                    pending.told = text.strip()
            return
        if float(entry.get("ts_monotonic") or 0) <= pending.armed_at:
            # The turn that was running when the message went in: not this reply's,
            # but still something the chat should hear about.
            if source != "hook":
                self._mirror_unclaimed_turn(pane_id, text)
            return
        if blocked:
            # A run armed by the time the turn ended is answered by the blocked hook itself.
            # It ended by its Stop at the latest, though its words can be stamped after.
            wall, stopped = entry.get("event_wall"), self._seams.hook_stopped_at(pane_id)
            if wall is not None and stopped is not None:
                wall = min(wall, stopped)
            if wall is not None and float(entry["ts_monotonic"]) - (time.time() - wall) < pending.armed_at:
                self._mirror_unclaimed_turn(pane_id, text)
            else:
                pending.told = ""  # another turn's words, even when they are the same
            return
        self._close_run(pane_id, pending)
        if source == "hook":
            # The turn ended; its text is still on its way from the conversation log.
            wall = entry.get("event_wall")
            held = _AwaitText(pending, hook_wall=float(wall) if wall is not None else None,
                              since=self._clock())
            self._await_text.setdefault(pane_id, []).append(held)
            self._count_awaiting(pending, 1)
            held.timer = self._spawn(self._watch_await(pane_id, held))
            return
        if not text.strip():
            earlier = self._textless.pop(pane_id, None)
            if earlier is not None:
                earlier[1].cancel()
                self._spawn(self._send_reply(earlier[0], _with_turn_msgs(earlier[2], "")))
            self._textless[pane_id] = (pending, self._spawn(self._reply_textless(pane_id, pending)), held_msgs)
            return
        self._spawn(self._send_reply(pending, text))

    def _tell_held_back(self, pane_id: str, entry: dict[str, Any], pending: _Pending | None) -> None:
        """A turn ended whose words were kept back, as they may be old: the chat waiting on
        it, or addressed in it, is told once per conversation that a reply was not sent."""
        held = entry["held_back"]
        loc = None
        if any(":" in to and to.split(":", 1)[0] in all_platforms() for to in held["to"]):
            route = self.mirror.route(pane_id)
            loc = route.binding.location() if route is not None else None
        # A question asked since the turn ended is not answered by it.
        ended = float(entry.get("ts_monotonic") or 0)
        run = next(iter(self._await_text.get(pane_id) or ()), None)
        if run is not None and ended > (run.pending.armed_at or 0):
            # Its hook ended the run before, without the words.
            self._unhold(pane_id, run)
            loc = run.pending.loc if run.pending.chat else loc
        elif pending is not None and pending.armed_at is not None and ended > pending.armed_at:
            self._close_run(pane_id, pending)
            loc = pending.loc if pending.chat else loc
        if loc is None or (held["session"], loc.key()) in self._held_told:
            return
        self._held_told.add((held["session"], loc.key()))
        self._spawn(self._tell_reply_held(held["session"], loc))

    async def _tell_reply_held(self, session_id: str, loc: Location) -> None:
        if not await self._tell_reply_lost(loc):
            self._held_told.discard((session_id, loc.key()))  # did not go: said at the next one

    def _close_run(self, pane_id: str, pending: _Pending) -> None:
        """The turn ``pending`` waited on has ended: the run is over, whatever answers it."""
        self._pending.pop(pane_id, None)
        if pending.task:
            pending.task.cancel()
        self._retire_relay(pane_id, "relay_turn_ended")
        self._awaiting_posted.discard(pane_id)
        self._awaiting_failures.pop(pane_id, None)
        self._awaiting_shown.pop(pane_id, None)

    async def _reply_textless(self, pane_id: str, pending: _Pending) -> None:
        """No text came after a textless turn end within the grace: the turn said nothing."""
        await asyncio.sleep(EMPTY_TURN_GRACE_S)
        held = self._textless.get(pane_id)
        if held is not None and held[0] is pending:
            del self._textless[pane_id]
            await self._send_reply(pending, _with_turn_msgs(held[2], ""))

    def _settle_await(self, pane_id: str, text: str) -> None:
        """Answer the oldest run waiting on the log with ``text`` ("" when it wrote none)."""
        waiting = self._await_text.get(pane_id)
        if waiting:
            self._settle_held(pane_id, waiting[0], text)

    def _settle_held(self, pane_id: str, held: _AwaitText, text: str) -> None:
        if not self._unhold(pane_id, held):
            return
        waited = self._clock() - held.since
        if waited >= LATE_TEXT_STATUS_AFTER_S:
            log.info("channels: reply text for %s read %.0fs after its turn ended",
                     held.pending.loc.key(), waited)
        self._spawn(self._send_reply(held.pending, text))

    def _unhold(self, pane_id: str, held: _AwaitText) -> bool:
        """Take ``held`` off the pane's waiting list; False when it was not on it."""
        waiting = self._await_text.get(pane_id)
        if not waiting or held not in waiting:
            return False
        waiting.remove(held)
        if not waiting:
            del self._await_text[pane_id]
        if held.timer is not None and held.timer is not asyncio.current_task():
            held.timer.cancel()
        self._count_awaiting(held.pending, -1)
        return True

    def _lose_held(self, pane_id: str, held: _AwaitText, why: str) -> None:
        """Stop waiting for ``held``'s text and tell the chat, in plain words, that the
        reply could not be sent (it was not told anything was still coming)."""
        if not self._unhold(pane_id, held):
            return
        pending = held.pending
        log.warning("channels: reply for %s not sent: %s", pending.loc.key(), why)
        if not pending.silent:
            self._spawn(self._tell_reply_lost(pending.loc))

    async def _tell_reply_lost(self, loc: Location) -> bool:
        adapter = self._adapters.get((loc.platform, loc.account))
        if adapter is None:
            return False
        lang = await self._lang()
        return await self._notice(adapter, loc, media.text(lang, "reply.lost"))

    def _count_awaiting(self, pending: _Pending, delta: int) -> None:
        """Keep, per chat, how many replies are still awaited, so a restart can say they are lost."""
        if pending.silent:
            return
        key = pending.loc.key()
        try:
            awaiting = self.store.awaiting_replies()
            count = awaiting.get(key, 0) + delta
            if count > 0:
                awaiting[key] = count
            else:
                awaiting.pop(key, None)
            self.store.set_awaiting_replies(awaiting)
        except Exception as exc:  # noqa: BLE001 — the wait itself goes on in memory
            log.warning("channels: saving the replies %s waits for failed: %s", key, exc)

    def _adopt_lost_replies(self) -> None:
        """At start: replies still awaited when the backend last stopped will not come."""
        try:
            lost = self.store.lost_replies()
            for key, count in self.store.awaiting_replies().items():
                lost[key] = lost.get(key, 0) + count
            bound = {b.location().key() for b in self.store.bindings()}
            self.store.set_lost_replies({k: v for k, v in lost.items() if k in bound})
            self.store.set_awaiting_replies({})
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: reading the replies awaited before the restart failed: %s", exc)

    async def _report_lost_replies(self, bot: BotKey) -> None:
        """Tell ``bot``'s chats that replies awaited before the restart could not be sent."""
        try:
            lost = self.store.lost_replies()
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: reading the lost replies failed: %s", exc)
            return
        for b in self.store.bindings():
            loc = b.location()
            if loc.key() not in lost or (b.platform, b.account) != bot:
                continue

            async def tell(loc: Location = loc) -> None:
                # Kept when the notice did not go: the bot's next start tries again.
                if await self._tell_reply_lost(loc):
                    log.info("channels: told %s a reply awaited before the restart was lost", loc.key())
                    try:
                        rest = self.store.lost_replies()
                        rest.pop(loc.key(), None)
                        await run_in_db_thread(self.store.set_lost_replies, rest)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("channels: forgetting the lost replies of %s failed: %s", loc.key(), exc)

            self._enqueue(loc.key(), tell)

    async def _watch_await(self, pane_id: str, held: _AwaitText) -> None:
        """While a hook-ended run waits for its text: the status says the turn is done.
        The chat is told nothing else while it waits; the text, when it comes, is posted
        like any reply. Once RUN_WATCH_MAX_S has passed, read the log directly; if that
        finds nothing either, stop waiting and tell the chat the reply could not be sent."""
        pending = held.pending

        def still() -> bool:
            return held in self._await_text.get(pane_id, [])

        await asyncio.sleep(LATE_TEXT_STATUS_AFTER_S)
        adapter = self._adapters.get((pending.loc.platform, pending.loc.account))
        if not still():
            return
        if adapter is not None and (pending.status_id or pending.status_send is not None):
            await self._edit_status(adapter, pending, notices.text(await self._lang(), "reading_reply"), force=True)
        await asyncio.sleep(max(0.0, EMPTY_TURN_GRACE_S - LATE_TEXT_STATUS_AFTER_S))
        if not still():
            return
        if held.log_ended:
            # The log ended this turn without text and nothing followed within the
            # grace (the last message of a conversation, a turn of tools only): it
            # wrote none — the same answer a log-only turn end gets at the grace.
            self._settle_held(pane_id, held, "")
            return
        log.info("channels: reply text for %s not read %.0fs after its turn ended; still waiting",
                 pending.loc.key(), EMPTY_TURN_GRACE_S)
        await asyncio.sleep(max(0.0, RUN_WATCH_MAX_S - EMPTY_TURN_GRACE_S))
        if not still():
            return
        text = await self._reread_turn(pane_id, held)
        if not still():
            return
        if text.strip():
            self._settle_held(pane_id, held, text)
            return
        self._lose_held(pane_id, held, f"no text after {RUN_WATCH_MAX_S:.0f}s")

    async def _reread_turn(self, pane_id: str, held: _AwaitText) -> str:
        """The held run's text straight from the pane's log. With several runs waiting the
        last text could be any of theirs, so the oldest ones are not answered from it."""
        if len(self._await_text.get(pane_id, [])) != 1:
            return ""
        armed = held.pending.armed_at or held.pending.started
        since = time.time() - (self._clock() - armed)
        try:
            return await self._seams.turn_text(pane_id, since)
        except Exception as exc:  # noqa: BLE001 — the chat is told either way
            log.warning("channels: could not read the turn of %s from its log: %s", pane_id, exc)
            return ""

    def _mirror_unclaimed_turn(self, pane_id: str, text: str) -> bool:
        """A turn end no chat message asked for (typed at the keyboard, delegated by
        another pane, or run by a child): the bound chat still hears the result.
        Whether it was posted."""
        if not text.strip():
            return False
        route = self.mirror.route(pane_id)
        if route is None:
            if _chat_msg_bodies(text):
                log.warning("channels: %s addressed a chat in an MSG block but is not connected to one", pane_id)
            return False
        source = self._writer(pane_id)
        armed = self._pending.get(pane_id)
        if armed is not None and armed.chat and armed.loc == route.binding.location() \
                and _chat_msg_bodies(text):
            source = armed.source  # the running turn answered the chat's message (sent in mid-turn)
        pending = self._pending_for(pane_id, route, source)
        if pending.silent and not _chat_msg_bodies(text):
            return False  # an MSG block addressed to the chat is posted at any level
        self._spawn(self._send_reply(pending, text))
        return True

    def _pending_for(self, pane_id: str, route: Any, source: str) -> _Pending:
        """The run record for a turn the chat did not start; verbosity decides how loud it is."""
        level = route.binding.verbosity
        rides_parent = not route.own
        return _Pending(
            loc=route.binding.location(), source=source, child=route.child, owner=pane_id,
            quiet=level in ("replies", "minimal") or rides_parent,
            silent=level == "replies" or (rides_parent and level == "minimal"),
        )

    def _begin_run(self, pane_id: str, route: Any) -> None:
        """A local prompt or delegation started a turn: watch it like a chat message's."""
        if pane_id in self._pending:
            return
        pending = self._pending_for(pane_id, route, self._writer(pane_id))
        pending.armed_at = pending.started = self._clock()
        self._pending[pane_id] = pending
        pending.task = self._spawn(self._while_running(pane_id, pending))

    def _writer(self, pane_id: str) -> str:
        """The header of a turn no chat message started: the pane that wrote it. Never
        whoever last sent to it, which a message still queued would otherwise put there."""
        return source_pane(self._pane_name(pane_id))

    async def _send_reply(self, pending: _Pending, text: str) -> None:
        """Post a finished turn to the chat. A pane answering a chat writes MSG blocks
        addressed to the sender ("telegram:alice"): only those bodies are posted, and
        if the platform refuses one, the whole turn text goes instead, without what is in the
        chat already. One that may be there is not sent again: the chat is told it is lost.
        Never anything back to the pane."""
        adapter = self._adapters.get((pending.loc.platform, pending.loc.account))
        if adapter is None and not self._bot_enabled((pending.loc.platform, pending.loc.account)):
            # The user turned this bot off: nothing is posted, now or later.
            if _chat_msg_bodies(text):
                log.warning("channels: MSG reply for %s dropped: %s is not connected",
                            pending.loc.key(), pending.loc.platform)
            return
        await self._finish_status(pending)
        pending.unsure = False  # an earlier reply's: one of files only does not go through _post_reply
        # One chat message per MSG block, in the order written; the same block twice in a
        # turn (an earlier message repeated in the final one) is posted once.
        bodies = list(dict.fromkeys(_chat_msg_bodies(text)))
        paths: list[str] = []
        unsure = False
        for index, block in enumerate(bodies):
            reply, paths = media.split_attachments(block)
            # A reply that only sends files posts no "(no text output)" placeholder.
            if (paths and not reply.strip()) or await self._post_reply(pending, reply) or pending.unsure:
                unsure = unsure or pending.unsure
                if paths:
                    await self._send_attachments(pending, paths)
                continue
            log.warning("channels: MSG reply to %s failed; posting the turn text instead", pending.loc.key())
            if index or pending.unsent:
                # What came before already went: only what has not goes, as plain text.
                text = "\n\n".join([pending.unsent or block, *bodies[index + 1:]])
            paths = [p for b in bodies[index:] for p in media.split_attachments(b)[1]]
            break
        else:
            if bodies:
                if unsure:
                    await self._say_reply_lost(pending.loc)
                return
        if not bodies and pending.silent:
            return
        # Only an MSG block to the chat sends files; elsewhere the lines are dropped, not posted.
        body = media.split_attachments(strip_msg_markers(text))[0]
        if not await self._post_reply(pending, body, first=bool(bodies) or pending.chat) or unsure:
            await self._say_reply_lost(pending.loc)
        if bodies and paths:
            # The text went as the turn text instead; the files the reply named still go.
            await self._send_attachments(pending, paths)

    async def _say_reply_lost(self, loc: Location) -> None:
        if not await self._tell_reply_lost(loc):
            self.outbound.keep_reply(loc, "")  # told when the chat can be reached again

    def _bot_enabled(self, bot: BotKey) -> bool:
        return self.store.global_enabled() and bool((self.store.accounts().get(bot) or {}).get("enabled"))

    async def _finish_status(self, pending: _Pending) -> None:
        """The status message of a finished run says so."""
        adapter = self._adapters.get((pending.loc.platform, pending.loc.account))
        if adapter is not None and (pending.status_id or pending.status_send is not None):
            elapsed = int(self._clock() - pending.started)
            await self._edit_status(adapter, pending, notices.text(await self._lang(), "done", elapsed=elapsed), force=True)

    async def _post_reply(self, pending: _Pending, body: str, *, first: bool = True) -> bool:
        """Chunk and send one reply, every chunk in order; False when a chunk could not be sent.
        ``first``: it answers the chat. The result of a turn the chat did not ask for waits
        with the pane's activity instead.
        One that surely did not go out is kept with the rest, to be sent once more later
        (channels.outbound), and counts as sent here. Else ``pending.unsure`` says whether it
        may be in the chat, and ``pending.unsent`` what did not go after chunks that went."""
        pending.unsure, pending.unsent = False, ""
        body = self._for_chat(pending.loc, body)
        reply_lang = await self._lang()
        empty = notices.text(reply_lang, "empty_reply")
        body = result_text(pending.source, body or empty, pending.child, reply_lang) if pending.source else body
        chunks = chunk_for(pending.loc.platform, redact.redact_outgoing(body)) or [empty]
        # A child in its ancestor's chat shows its results from "standard" on (_pending_for).
        level = "" if first else "standard" if pending.child else "minimal"
        sent, exc = await self.mirror.send_parts(pending.loc, chunks, first=first, level=level)
        if pending.owner:
            for ids in sent:
                self.mirror.owners.remember(pending.loc.key(), ids, pending.owner)
        if exc is not None:
            why = share_cmds.mask_links(str(exc))
            log.warning("channels: reply to %s failed: %s", pending.loc.key(), why)
            # Neither the chat nor the app learns of this otherwise: keep it
            # where ui_diagnostics (and self-evolution) can read it back.
            error_ledger.record(
                "backend", "error", "channels.reply_failed",
                f"reply to {pending.loc.key()} failed at chunk {len(sent) + 1}/{len(chunks)}:"
                f" {type(exc).__name__}: {why}",
                pane_id=pending.owner,
            )
            left = "\n".join(chunks[len(sent):])
            pending.unsent = left if sent else ""
            if isinstance(exc, ChannelSendError) and exc.retryable:
                return self.outbound.keep_reply(pending.loc, left, pending.owner)
            pending.unsure = not (isinstance(exc, ChannelSendError) and exc.refused)
            return False
        return True

    # --- inbound ------------------------------------------------------------------

    def _is_duplicate(self, msg: InboundMessage) -> bool:
        key = (f"{msg.platform}:{msg.account}", msg.message_id)  # two bots in one group see the same id
        if key in self._dedup:
            self._dedup.move_to_end(key)
            return True
        self._dedup[key] = None
        while len(self._dedup) > DEDUP_MAX:
            self._dedup.popitem(last=False)
        return False

    def _remember_chat(self, msg: InboundMessage) -> bool:
        # Persisted: the pane picker must still list the chat after a restart.
        # Only a picker convenience: a failed write must not drop the message.
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None:
            return False
        try:
            return self.store.remember_chat(
                msg.platform, _bot_key(adapter), msg.chat_id, msg.sender_name if msg.is_direct else msg.chat_id,
                "direct" if msg.is_direct else "group", bool(msg.thread_id), int(time.time()),
                msg.sender_id if msg.is_direct else "",
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: remembering chat %s failed: %s", msg.chat_id, exc)
            return False

    def _binding_for(self, msg: InboundMessage) -> Binding | None:
        key = msg.location_key()
        for b in self.store.bindings():
            if b.location().key() == key:
                return self._follow_commander(b) if b.commander_id else b
        return None

    # --- commanders (0.2.51) ------------------------------------------------------------

    def _follow_commander(self, b: Binding) -> Binding:
        """A binding that targets a commander follows the commander's current body: onto
        its pane when that pane is live, and otherwise onto its workspace and conversation
        for a wake. A binding without a commander never comes here."""
        body = _commander_body(b.commander_id)
        if body is None:
            return b
        moved = False
        if body.pane_id and body.pane_id != b.pane_id and self._seams.resolve_pane(body.pane_id) == body.pane_id \
                and not any(o.pane_id == body.pane_id for o in self.store.bindings()):
            if self.store.rename_pane(b.pane_id, body.pane_id):
                self.mirror.rename_pane(b.pane_id, body.pane_id)
                moved = True
        pane_id = body.pane_id if moved else b.pane_id
        session_id = body.session_id or b.session_id
        if body.workspace and (body.workspace, session_id, body.agent_key or b.agent) \
                != (b.workspace_path, b.session_id, b.agent):
            self.store.set_wake_target(pane_id, body.workspace, session_id, body.agent_key)
            moved = True
        if not moved:
            return b
        if self._loop is not None:
            self._spawn(self._changed())
        return next((o for o in self.store.bindings() if o.pane_id == pane_id), b)

    def commander_upgrade(self, commander_id: str, pane_id: str) -> list[tuple[str, dict[str, Any]]]:
        """commander_service Migrator: the pane's own binding now targets the commander."""
        # A binding not yet synced may still sit under one of the pane's earlier ids.
        ids = {pane_id} | {b.pane_id for b in self.store.bindings() if self._seams.resolve_pane(b.pane_id) == pane_id}
        moved = [m for pid in sorted(ids) for m in self.store.retarget_to_commander(pid, commander_id)]
        if moved:
            self._changed_soon()
        return moved

    def commander_upgrade_count(self, pane_id: str) -> int:
        """How many bindings commander_upgrade would move, changing nothing."""
        bindings = self.store.bindings()
        ids = {pane_id} | {b.pane_id for b in bindings if self._seams.resolve_pane(b.pane_id) == pane_id}
        return sum(1 for b in bindings if b.pane_id in ids and not b.commander_id and not b.paused)

    def commander_restore(self, commander_id: str, _ref_id: str, before: dict[str, Any], pane_id: str) -> None:
        if self.store.restore_from_commander(commander_id, before, pane_id):
            self._changed_soon()

    def commander_set_paused(self, commander_id: str, paused: bool) -> None:
        if self.store.set_commander_paused(commander_id, paused):
            self._changed_soon()

    def commander_bindings(self, commander_id: str) -> list[dict[str, Any]]:
        return [{"kind": COMMANDER_MIGRATION_KIND, "ref_id": b.location().key(),
                 "label": b.title or b.platform, "target": b.pane_id, "paused": b.paused}
                for b in self.store.commander_bindings(commander_id)]

    def _changed_soon(self) -> None:
        """Migrators run on a worker thread: the change event goes out on the loop."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(lambda: self._spawn(self._changed()))

    def _register_commander_hooks(self) -> None:
        from .. import commander_service

        commander_service.register_migrator(commander_service.Migrator(
            kind=COMMANDER_MIGRATION_KIND, upgrade=self.commander_upgrade,
            restore=self.commander_restore, set_paused=self.commander_set_paused,
            count=self.commander_upgrade_count))
        commander_service.register_binding_summary(self.commander_bindings)

    def _unregister_commander_hooks(self) -> None:
        from .. import commander_service

        commander_service.unregister_migrator(COMMANDER_MIGRATION_KIND)
        commander_service.unregister_binding_summary(self.commander_bindings)

    async def _reply(self, msg: InboundMessage, text: str,
                     buttons: list[tuple[str, str]] | None = None, typed_hint: str = "",
                     keep_for: float = 0.0, owner: str = "") -> str:
        """``keep_for``: a reply that must not be lost is sent again for this many seconds when
        it fails or its bot is off (channels.outbound), its buttons written out as the commands to type.
        ``owner``: kept with it (outbound.HELD_NOTICE)."""
        adapter = self._adapters.get((msg.platform, msg.account))
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        if adapter is None:
            if keep_for > 0:  # its bot is off: sent once it is back
                self.outbound.keep(loc, text + _typed_hint(buttons or [], typed_hint or MSG_TYPED_HINT, msg.platform),
                                   owner, keep_for=keep_for)
            return ""
        if not adapter.capabilities.buttons:
            if buttons and not typed_hint:
                typed_hint = wake.text(await self._lang(), "typed_hint", commands="{commands}")
            text += _typed_hint(buttons or [], typed_hint or MSG_TYPED_HINT, msg.platform)
            buttons = None
        try:
            ids = await self.mirror.send(loc, text, buttons=buttons)
            return ids[0] if ids else ""
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: reply on %s failed: %s", msg.platform, exc)
            if keep_for > 0:
                self.outbound.keep(loc, text + _typed_hint(buttons or [], typed_hint or MSG_TYPED_HINT, msg.platform),
                                   owner, keep_for=keep_for)
            return ""

    async def handle_inbound(self, msg: InboundMessage) -> None:
        """Called on the adapter's receive loop: only fast, synchronous checks here.

        Everything that awaits the network or a UI round trip (replies, delivery,
        interrupt, relay answers) runs on the location's worker, so one slow
        chat never stalls receiving for every platform.
        """
        if not self.store.global_enabled() or (msg.platform, msg.account) not in self._adapters:
            log.info("channels: %s dropped: channels off or its bot not running", _loc_log(msg))
            return
        if self._is_duplicate(msg):
            log.info("channels: %s message %s dropped: duplicate", _loc_log(msg), msg.message_id)
            return
        # A live invite code is handled before the gate: its sender asks to be linked
        # (an approval request), so the group drop below must not swallow it.
        code = parse_link_code(msg.text) if msg.text and not msg.callback_data else ""
        invite = self.invites.consume(msg.platform, code, msg.account) if code else None
        if invite is not None:
            self._not_to_pane(msg, "an invite code")
            self._enqueue(msg.location_key(), lambda: self._link_chat(msg, invite.code, invite.target))
            return
        if not msg.is_direct and not self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
            if msg.callback_data.startswith(CHANGE_CALLBACK_PREFIX):
                await self._card_press_not_listed(msg)
                return
            log.info("channels: %s dropped: group sender not allowed", _loc_log(msg))
            return  # group strangers are dropped silently
        stop = cli_menu.parse_stop(msg.callback_data)
        if stop and self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
            # Past the chat's queue: the switch it stops may be what that queue is busy with.
            # Not kept: no switch outlives a restart.
            self._not_to_pane(msg, "a button that stops a CLI switch")
            self._spawn(self._cli_stop_press(msg, stop))
            return
        msg.received_at = self._tick()
        # Kept before the adapter confirms it to the platform: a restart from here on replays it.
        msg = await self._persist_inbound(msg)
        self._enqueue(msg.location_key(), lambda: self._settle(msg, lambda: self._process_inbound(msg)))

    # --- unsettled inbound messages (channel_inbound) ------------------------------------

    async def _persist_inbound(self, msg: InboundMessage) -> InboundMessage:
        try:
            row_id = await run_in_db_thread(self.store.add_inbound, msg.platform, msg.account,
                                            inbound.to_payload(msg))
        except Exception as exc:  # noqa: BLE001 — the message still goes in, only unkept
            log.warning("channels: keeping %s message %s failed: %s", _loc_log(msg), msg.message_id, exc)
            return msg
        self._live_inbound.add(row_id)
        return dataclasses.replace(msg, inbound_ids=(row_id,))

    async def _settle(self, msg: InboundMessage, run: Callable[[], Awaitable[Any]]) -> None:
        """Run ``run`` for ``msg``; its rows are deleted unless it was kept for later (parked)
        meanwhile. A cancel (stop) keeps them for the next start to replay."""
        ids = msg.inbound_ids
        self._parked.difference_update(ids)
        try:
            await run()
        except asyncio.CancelledError:
            raise
        except Exception:
            await self._finish_inbound(ids)  # never replayed into the same failure
            raise
        if not self._parked.intersection(ids):
            await self._finish_inbound(ids)

    def _park(self, msg: InboundMessage) -> None:
        self._parked.update(msg.inbound_ids)

    async def _finish_inbound(self, ids: tuple[int, ...]) -> None:
        if not ids:
            return
        self._parked.difference_update(ids)
        self._live_inbound.difference_update(ids)
        try:
            await run_in_db_thread(self.store.delete_inbound, tuple(ids))
        except Exception as exc:  # noqa: BLE001 — at worst replayed once after a restart
            log.warning("channels: settling inbound rows %s failed: %s", ids, exc)

    async def _replay_inbound(self, bot: BotKey) -> None:
        """Process again what ``bot`` took off its platform but never settled (a crash or a
        stop before it reached its pane); what is older than a day is reported instead."""
        try:
            rows = await run_in_db_thread(self.store.inbound, *bot)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: reading unsettled messages of %s failed: %s", _bot_label(bot), exc)
            return
        old: dict[str, list[InboundMessage]] = {}
        expired: list[InboundMessage] = []
        replayed = 0
        for row_id, created_at, payload in rows:
            if row_id in self._live_inbound:
                continue  # still in flight in this backend (a bot restarted, not Navide)
            try:
                msg = inbound.from_payload(payload, row_id)
            except Exception as exc:  # noqa: BLE001 — unreadable: nothing left to send
                log.warning("channels: unsettled message #%d of %s is unreadable: %s", row_id, _bot_label(bot), exc)
                await self._finish_inbound((row_id,))
                continue
            self._live_inbound.add(row_id)
            if payload.get("handed_key"):
                self._handed[row_id] = str(payload["handed_key"])
            self._is_duplicate(msg)  # a late copy from the platform is not processed twice
            if time.time() - created_at > inbound.REPLAY_MAX_AGE_S:
                old.setdefault(msg.location_key(), []).append(msg)
                continue
            if msg.kept_at and not payload.get("handed_key") and not payload.get("login_held") \
                    and self._kept_left(msg) <= 0:
                # The chat was told that it lasts wake.STASH_TTL_S, and a restart does not make
                # it last longer. Any other is processed again for up to a day.
                expired.append(msg)
                continue
            replayed += 1
            self._enqueue(msg.location_key(), lambda m=msg: self._settle(m, lambda: self._process_inbound(m)))
        if replayed:
            log.info("channels: replaying %d unsettled message(s) of %s", replayed, _bot_label(bot))
        for key in {m.location_key() for m in expired}:
            self._enqueue(key, lambda k=key: self._tell_expired(
                [m for m in expired if m.location_key() == k], wake.STASH_TTL_S))
        for msgs in old.values():
            async def tell(msgs: list[InboundMessage] = msgs) -> None:
                lang = await self._lang()
                previews = [_preview(m) for m in msgs]
                await self._reply(msgs[0], wake.text(lang, "not_sent_restart", count=len(msgs),
                                                     items=wake.quoted(previews)),
                                  keep_for=inbound.REPLAY_MAX_AGE_S)
                await self._finish_inbound(tuple(i for m in msgs for i in m.inbound_ids))

            self._enqueue(msgs[0].location_key(), tell)

    def _on_missed_updates(self, bot: BotKey, count: int) -> None:
        """Updates of ``bot`` confirmed by someone else: tell each chat it drives a pane from."""
        adapter = self._adapters.get(bot)
        if adapter is None:
            return
        for b in self.store.bindings():
            if (b.platform, b.account) != bot:
                continue
            loc = b.location()

            async def tell(loc: Location = loc) -> None:
                lang = await self._lang()
                await self._notice(adapter, loc, inbound.text(lang, "updates_missed", count=count))

            self._enqueue(loc.key(), tell)

    def _not_to_pane(self, msg: InboundMessage, why: str) -> None:
        """Log a message that ends here without going to a pane: its log trail never just stops."""
        log.info("channels: %s message %s: not sent to a pane: %s", _loc_log(msg), msg.message_id, why)

    async def _process_inbound(self, msg: InboundMessage) -> None:
        if not self.store.global_enabled() or (msg.platform, msg.account) not in self._adapters:
            self._not_to_pane(msg, "channels off or its bot not running")
            return
        if not self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
            if msg.callback_data.startswith(CHANGE_CALLBACK_PREFIX):
                self._not_to_pane(msg, "a change confirmation button from a sender not allowed")
                await self._card_press_not_listed(msg)
                return
            self._not_to_pane(msg, "sender not allowed (pairing reply)")
            await self._pairing_reply(msg)  # only DMs get this far
            return
        if self._remember_chat(msg):
            await self._changed()  # an open pane picker lists the new chat right away
        # Relay answers go before any queueing: the pane is blocked on exactly this.
        if self._relay_enabled(msg.platform, msg.account):
            answer = relay.parse_answer(msg.text, msg.callback_data)
            if answer is None and not msg.callback_data:
                answer = self._bare_answer(msg)
            if answer is not None:
                self._not_to_pane(msg, f"an answer to prompt {answer.request_id}")
                await self._handle_relay_answer(msg, answer)
                return
            early = self._early_bare_answer(msg) if not msg.callback_data else None
            if early is not None:
                self._not_to_pane(msg, f"a bare answer that does not count for prompt {early.id}")
                await self._bare_refused(msg, early)
                return
            draft_of = _clear_draft_request_id(msg.text) if not msg.callback_data else ""
            if draft_of and self.relay.get(draft_of) is not None:
                self._not_to_pane(msg, f"a draft clear for prompt {draft_of}")
                await self._relay_clear_draft(msg, draft_of)
                return
        if msg.callback_data.startswith(quick_menu.CALLBACK_PREFIX):
            self._not_to_pane(msg, "a quick menu button")
            await self._quick_press(msg)
            return
        if model_menu.parse_callback(msg.callback_data) is not None:
            self._not_to_pane(msg, "a model menu button")
            await self._model_press(msg)
            return
        if sync_menu.parse_callback(msg.callback_data) is not None:
            self._not_to_pane(msg, "a /sync button")
            await self._sync_press(msg)
            return
        if account_menu.parse_callback(msg.callback_data) is not None:
            self._not_to_pane(msg, "an account menu button")
            await self._account_press(msg)
            return
        if cli_menu.parse_callback(msg.callback_data) is not None:
            self._not_to_pane(msg, "a CLI menu button")
            await self._cli_press(msg)
            return
        if msg.callback_data.startswith(CHANGE_CALLBACK_PREFIX):
            self._not_to_pane(msg, "a change confirmation button")
            await self._change_press(msg)
            return
        if not msg.callback_data and await self._change_resend(msg):
            self._not_to_pane(msg, "a request to resend a change card")
            return
        if msg.callback_data.startswith(share_cmds.CALLBACK_PREFIX) and await self._share_press(msg):
            self._not_to_pane(msg, "a share button")
            return
        if msg.callback_data.startswith(resend.CALLBACK_PREFIX):
            text = self.resend_buttons.press(resend.parse_callback(msg.callback_data) or "", msg.location_key())
            if text is None:
                await self._reply(msg, notices.text(await self._lang(), "resend_expired"))
                return
            # On through every check below, as if the text had been typed again.
            msg = dataclasses.replace(msg, text=text, callback_data="", attachments=[],
                                      reply_to_text="", reply_to_sender_id="", reply_to_self=False)
        wake_pressed = msg.callback_data == WAKE_CALLBACK
        if msg.callback_data.startswith(notice_buttons.CALLBACK_PREFIX):
            self._not_to_pane(msg, "a notice button")
            # The user in person only, as for every approval from a chat; an allowed
            # sender in a group is pointed at the direct chat, anyone else's press does nothing.
            if self.counts_as_user(msg):
                await notice_buttons.press(self, msg)
            elif not msg.is_direct and self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
                await notice_buttons.press_in_group(self, msg)
            return
        if msg.callback_data in (RESOURCE_RECLAIM_CALLBACK, RESOURCE_RECLAIM_YES_CALLBACK,
                                 RESOURCE_RECLAIM_NO_CALLBACK):
            self._not_to_pane(msg, "a reclaim-idle-panes button")
            # Any allowed sender's direct message may press it; a group press reclaims nothing.
            if self._from_allowed_dm(msg):
                if msg.callback_data == RESOURCE_RECLAIM_CALLBACK:
                    await self._resource_reclaim_ask(msg)
                else:
                    await self._resource_reclaim_answer(msg, msg.callback_data == RESOURCE_RECLAIM_YES_CALLBACK)
            return
        if msg.callback_data.startswith(RELOGIN_CALLBACK_PREFIX):
            self._not_to_pane(msg, "a sign-in-again button")
            # A direct message only, like the reclaim button.
            if self._from_allowed_dm(msg):
                await self._relogin_press(msg, msg.callback_data[len(RELOGIN_CALLBACK_PREFIX):])
            return
        if msg.callback_data == UPDATE_INSTALL_CALLBACK:
            self._not_to_pane(msg, "an update-now button")
            # A direct message only, like the reclaim button.
            if self._from_allowed_dm(msg):
                await self._update_install(msg)
            return
        if msg.callback_data == UNLINK_KEEP_CALLBACK:
            self._not_to_pane(msg, "an unlink kept")
            await self._reply(msg, wake.text(await self._lang(), "unlink_kept"))
            return
        if msg.callback_data.startswith(WAKE_SCOPE_PREFIX):
            self._not_to_pane(msg, "a restore-scope button")
            await self._wake_scope_press(msg)
            return
        if msg.callback_data in _CALLBACK_COMMANDS:
            # Then on through the binding checks below, as if the command had been typed.
            msg = dataclasses.replace(msg, text=_CALLBACK_COMMANDS[msg.callback_data], callback_data="")
        if msg.callback_data and not msg.text:
            self._not_to_pane(msg, "a button that is not ours")
            return  # a button press with the relay off, or not ours
        pick = quick_menu.menu_pick(msg.text, self._identity(msg))
        if pick is not None:
            self._not_to_pane(msg, "a /menu pick")
            await self._quick_pick(msg, pick)
            return
        pick = quick_menu.mcp_pick(msg.text, self._identity(msg))
        if pick is not None:
            self._not_to_pane(msg, "an /mcp pick")
            await self._quick_pick(msg, pick, mcp=True)
            return
        # Only where /prompts and /skills answer with numbered lines: elsewhere "/skills 2"
        # stays text for the pane, as before (the CLI may have a /skills of its own).
        scoped = quick_menu.scoped_pick(msg.text, self._identity(msg)) if not self._menu_buttons(msg) else None
        if scoped is not None:
            self._not_to_pane(msg, "a /prompts or /skills pick")
            await self._quick_pick(msg, scoped[1], scope=scoped[0])
            return
        scope = quick_menu.menu_scope(msg.text, self._identity(msg))
        if scope is not None:
            self._not_to_pane(msg, "a menu command")
            await self._quick_menu(msg, scope)
            return
        if relay.is_pending_command(msg.text, self._identity(msg)):
            self._not_to_pane(msg, "/pending")
            await self._list_pending(msg)
            return
        if sync_menu.is_command(msg.text, self._identity(msg)) and self._from_allowed_dm(msg):
            self._not_to_pane(msg, "/sync")
            await self._sync_command(msg)
            return
        share_cmd = share_cmds.parse_command(msg.text, self._identity(msg))
        if share_cmd is not None and await self._share_command(msg, *share_cmd):
            self._not_to_pane(msg, "a share command")
            return
        plugin_cmd = plugin_cmds.parse_command(msg.text, self._identity(msg))
        if plugin_cmd is not None and await self._plugin_command(msg, *plugin_cmd):
            self._not_to_pane(msg, "a plugin command")
            return
        reconnect_arg = None if msg.callback_data else _reconnect_arg(msg.text, msg.platform, self._identity(msg))
        if reconnect_arg is not None and self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
            self._not_to_pane(msg, "/reconnect")
            # Its own task, as /restart_tools: a second /reconnect meanwhile is told so.
            self._spawn(self._reconnect_command(msg, reconnect_arg))
            return
        if (not msg.callback_data
                and _command_word(quick_menu.strip_mention(msg.text, self._identity(msg)))
                in _words(msg.platform, RESTART_TOOLS_WORDS)
                and self.gate.is_allowed(msg.platform, msg.sender_id, msg.account)):
            self._not_to_pane(msg, "/restart_tools")
            # Its own task, so the chat is not held while the service restarts and a second
            # /restart_tools meanwhile is told it is already restarting.
            self._spawn(notice_actions.restart_tool_service(self, msg, await self._lang()))
            return
        if not msg.callback_data and self._from_allowed_dm(msg) and (
                _command_word(msg.text) in UPDATE_WORDS
                or app_update.is_approval(msg.text, await self._lang())):
            self._not_to_pane(msg, "a restart-to-update request")
            await self._update_install(msg)
            return
        shipped_arg = shipped_cmds.parse_command(msg.text, self._identity(msg))
        if shipped_arg is not None and await self._shipped_command(msg, shipped_arg):
            return
        binding = self._binding_for(msg)
        if binding is None and await self.group_chats.handle_inbound(msg):
            return
        if binding is None:
            # One bot answers for its unbound chats and topics, as it always has; with
            # several, a bot in a group the user drives through another stays quiet.
            if self._sole_bot(msg.platform):
                self._not_to_pane(msg, "chat not bound")
                await self._reply(msg, notices.text(await self._lang(), "not_bound"))
            else:
                log.info("channels: %s is not bound through %s; staying silent",
                         msg.location_key(), _bot_label((msg.platform, msg.account)))
            return
        if msg.unsupported_kind:
            self._not_to_pane(msg, f"unsupported content ({msg.unsupported_kind}); the chat is told")
            lang = await self._lang()
            await self._reply(msg, inbound.text(lang, "unsupported", kind=msg.unsupported_kind))
            return
        word = _command_word(quick_menu.strip_mention(msg.text, self._identity(msg)))
        if word in _words(msg.platform, UNLINK_WORDS | UNLINK_CONFIRM_WORDS):
            self._not_to_pane(msg, "an unlink")
            await self._unlink_from_chat(msg, binding, confirmed=word in _words(msg.platform, UNLINK_CONFIRM_WORDS))
            return
        # A typed /wake (offered where there are no buttons) is answered like the button, never
        # sent to the CLI as a prompt; so is /wake_new.
        wake_asked = wake_pressed or word in _wake_words(msg.platform) or word in _words(msg.platform, FRESH_WORDS)
        pane_id = await self._resolve_after_startup(binding.pane_id)
        if pane_id and wake_asked and not self._seams.pane_live(pane_id):
            # Registered but not running (a restore placeholder, or its window just closed):
            # a wake opens it rather than answering that it is online.
            pane_id = ""
        if pane_id and self._seams.pane_placeholder(pane_id):
            # A restore placeholder never takes a message in: it is offered a wake like an
            # offline pane. One whose window just closed keeps waiting out its grace.
            pane_id = ""
        if not pane_id:
            account_cmd = account_menu.parse_command(quick_menu.strip_mention(msg.text, self._identity(msg)),
                                                     _words(msg.platform, account_menu.WORDS))
            if account_cmd is not False and binding.workspace_path and binding.agent:
                # The quota card's "switch account": the CLI's accounts, not its pane, so it
                # works while the pane is offline (a wake then runs on the new account).
                self._not_to_pane(msg, "an account command for an offline pane")
                await self._account_command(msg, binding, "", account_cmd)
                return
            self._not_to_pane(msg, "pane offline (kept for a wake, or the chat told)")
            await self._offline(msg, binding)  # binding kept: it may come back
            return
        if pane_id != binding.pane_id:
            await run_in_db_thread(self.store.rename_pane, binding.pane_id, pane_id)
        self._spawn(self._remember_wake_target(binding, pane_id))
        key = binding.location().key()
        if wake_asked or key in self._wake_kept:
            # The pane is back (on its own, or a wake asked for before it came back): what
            # was kept for it goes in first, in order.
            lang = await self._lang()
            if wake_asked:
                await self._reply(msg, wake.text(lang, "already_online"))
            # A new message follows unless this was a wake: it keeps its place in the queue.
            await self._deliver_kept(msg, binding, pane_id, lang)
            if wake_asked:
                self._not_to_pane(msg, "a wake")
                return
        if await self._navide_command(msg, binding, pane_id):
            return
        if key in self._wake_kept:
            # What was kept before it still waits for the pane to leave a prompt, or for its
            # window, closed meanwhile: behind them.
            lang = await self._lang()
            self._park(msg)
            await self._note_kept(msg)
            self._set_kept(key, [*self._wake_kept.get(key, []), (self._clock(), msg)])
            kept = await self._live_kept(key)
            if any(m is msg for _, m in kept):
                minutes = self._kept_minutes(msg)
                live = self._seams.pane_live(self._seams.resolve_pane(pane_id))
                await self._reply(msg, held.text(lang, "held", n=len(kept), minutes=minutes) if live
                                  else wake.text(lang, "offline_wake", minutes=minutes),
                                  buttons=None if live else await self._offline_offer(lang, binding),
                                  typed_hint=wake.text(lang, "typed_hint", commands="{commands}"),
                                  keep_for=wake.STASH_TTL_S)
            return
        await self._debounced_deliver(msg, binding, pane_id)

    async def _navide_command(self, msg: InboundMessage, binding: Binding, pane_id: str, *,
                              fresh: bool = True) -> bool:
        """What Navide does itself with a message for the open ``pane_id``: a command, or text
        for one of its child panes. False: it is for the pane. ``fresh``: see ``_deliver``."""
        # "<@bot> stop" or "@bot /cancel" is the command, addressed to the bot.
        command = quick_menu.strip_mention(msg.text, self._identity(msg))
        if _is_stop_word(command):
            self._not_to_pane(msg, "a stop")
            await self._interrupt(msg, pane_id, buttons=resume_buttons(await self._lang()))
            return True
        if _command_word(command) in CANCEL_WORDS:
            self._not_to_pane(msg, "a cancel")
            await self._cancel_queued(msg)
            return True
        if _command_word(command) in RESUME_WORDS:
            self._not_to_pane(msg, "a resume")
            await self._resume(msg, pane_id)
            return True
        if _command_word(command) in QUEUE_SWITCH_WORDS:
            self._not_to_pane(msg, "a switch-and-send")
            await self._switch_and_send(msg, pane_id)
            return True
        if _command_word(command) in DIFF_WORDS:
            self._not_to_pane(msg, "a diff command")
            await self._diff_command(msg, binding, pane_id)
            return True
        word, _, arg = command.strip().partition(" ")
        if _command_word(word) in VERBOSITY_WORDS:
            self._not_to_pane(msg, "a verbosity command")
            await self._verbosity_command(msg, binding, pane_id, arg.strip().lower())
            return True
        model_cmd = model_menu.parse_command(command, _words(msg.platform, model_menu.WORDS))
        if model_cmd is not None:
            self._not_to_pane(msg, "a model command")
            await self._model_command(msg, binding, pane_id, model_cmd)
            return True
        cli_cmd = cli_menu.parse_command(command, _words(msg.platform, cli_menu.WORDS))
        if cli_cmd is not None:
            self._not_to_pane(msg, "a cli command")
            await self._cli_command(msg, pane_id, cli_cmd)
            return True
        account_cmd = account_menu.parse_command(command, _words(msg.platform, account_menu.WORDS))
        if account_cmd is not False:
            self._not_to_pane(msg, "an account command")
            await self._account_command(msg, binding, pane_id, account_cmd)
            return True
        if await self.mirror.handle_inbound(msg, binding, pane_id, fresh=fresh):
            self._not_to_pane(msg, "handled by the mirror (/status, /stop, or routed to a child pane)")
            return True
        return False

    async def _remember_wake_target(self, binding: Binding, pane_id: str) -> None:
        """Keep the online pane's workspace and conversation on its binding, for a later wake."""
        try:
            target = await asyncio.to_thread(self._seams.wake_target, pane_id)
        except Exception as exc:  # noqa: BLE001 — the message still goes in without it
            log.warning("channels: reading the wake target of %s failed: %s", pane_id, exc)
            return
        workspace_path = str(target.get("workspace_path") or "")
        session_id = str(target.get("session_id") or "")
        agent = str(target.get("agent") or "")
        if not workspace_path or not session_id:
            return  # nothing known yet (a pane before its first turn): keep what is stored
        if (workspace_path, session_id) != (binding.workspace_path, binding.session_id) \
                or (agent and agent != binding.agent):
            await run_in_db_thread(self.store.set_wake_target, pane_id, workspace_path, session_id, agent)

    async def _offline_offer(self, lang: str, binding: Binding) -> list[tuple[str, str]]:
        """``_offer_buttons``, its wake button saying when it spends the paid API key."""
        offer = _offer_buttons(lang, binding)
        if offer == wake_buttons(lang) and await asyncio.to_thread(
                self._seams.wake_paid, binding.workspace_path, binding.session_id):
            return [(wake.text(lang, "button_paid"), WAKE_CALLBACK), *offer[1:]]
        return offer

    async def _offline(self, msg: InboundMessage, binding: Binding) -> None:
        """A message for a bound pane that is not online.

        A binding without a stored workspace and conversation (one made before waking
        existed, not seen online since) is only told, as before. Otherwise what it sent is
        kept for a wake onto the pane's own conversation: at once for a reclaimed pane, or
        when the chat asks for it."""
        lang = await self._lang()
        hint = wake.text(lang, "typed_hint", commands="{commands}")
        offer = await self._offline_offer(lang, binding)
        if offer == unlink_buttons(lang):
            # Nothing to wake: no workspace known (a binding made before waking existed, not
            # seen online since), or no conversation and no CLI to start a new one in.
            await self._reply(msg, wake.text(lang, "offline"), buttons=offer, typed_hint=hint)
            return
        command = quick_menu.strip_mention(msg.text, self._identity(msg))
        word = _command_word(command)
        fresh = word in _words(msg.platform, FRESH_WORDS)
        waking = fresh or word in _wake_words(msg.platform)
        if not self._seams.windows_open():
            # A wake asks the app for a window first (unless the wake limits refuse it
            # anyway); anything else is only told.
            key = binding.location().key()
            refusal = self._wake_limits.refusal(key, lang) if waking else ""
            if refusal:
                await self._reply(msg, refusal)
                return
            if not (waking and await self._seams.open_window(binding.workspace_path)
                    and self._seams.windows_open()):
                if waking:
                    self._wake_limits.window_failed(key)
                await self._reply(msg, wake.text(lang, "no_window"), buttons=unlink_buttons(lang), typed_hint=hint)
                return
        if waking:
            if not fresh and not binding.session_id:
                # No conversation to resume: only a new one can be started.
                await self._reply(msg, wake.text(lang, "fresh_only", name=self._binding_name(binding)),
                                  buttons=offer, typed_hint=hint)
                return
            await self._wake(msg, binding, lang, fresh=fresh)
            return
        if _is_stop_word(command) or word in CANCEL_WORDS or word in RESUME_WORDS:
            await self._reply(msg, wake.text(lang, "offline_wake_nothing_kept"), buttons=offer, typed_hint=hint)
            return
        key = binding.location().key()
        self._park(msg)  # its channel_inbound row stays: a restart keeps it for the wake
        self._set_kept(key, [*self._wake_kept.get(key, []), (self._clock(), msg)])
        if not any(m is msg for _, m in await self._live_kept(key)):
            return  # kept before a restart, and its time is up: said so
        # A reclaimed pane opens for the message, as it does for another pane's. Not one
        # that would spend a paid key, start a new conversation, or was closed: those ask,
        # and so does a command meant for Navide, not for the agent. Not opened, the message
        # stays kept and the wake says so; refused by the wake limits (another pane is
        # waking), the pane opens by itself once they allow it.
        if offer == wake_buttons(lang) and self._seams.pane_placeholder(binding.pane_id) \
                and not self._own_command(command, msg.platform):
            if self._wake_limits.refusal(key, lang):
                self._wake_next[key] = msg
            else:
                await self._wake(msg, binding, lang, automatic=True)
                return
        await self._note_kept(msg)
        await self._reply(msg, wake.text(lang, "offline_wake", minutes=self._kept_minutes(msg)),
                          buttons=offer, typed_hint=hint, keep_for=wake.STASH_TTL_S)

    @staticmethod
    def _own_command(command: str, platform: str) -> bool:
        """``command`` is one Navide answers itself once the pane is open."""
        word = _command_word(command.strip().partition(" ")[0])
        return (word in QUEUE_SWITCH_WORDS | DIFF_WORDS | VERBOSITY_WORDS or parse_mirror_command(command)[0] != ""
                or model_menu.parse_command(command, _words(platform, model_menu.WORDS)) is not None
                or cli_menu.parse_command(command, _words(platform, cli_menu.WORDS)) is not None
                or account_menu.parse_command(command, _words(platform, account_menu.WORDS)) is not False)

    async def _wake(self, msg: InboundMessage, binding: Binding, lang: str, *, fresh: bool = False,
                    restore: str = "", elsewhere: bool = False, key_confirmed: bool = False,
                    automatic: bool = False) -> bool:
        """Wake the binding's pane back onto its conversation, or (``fresh``) open a new
        conversation in the same CLI and workspace, and drive that pane from the chat.
        ``restore``: the restore scope picked on the chat's card (resume setting "ask").
        ``key_confirmed``: an unclear API key account was confirmed on a card.
        ``automatic``: a message opens the pane; one that would spend a paid key asks instead.
        The chat then gets one answer, which also says how long the message is kept.
        True when a pane came back (a card asking more is not yet a wake), or that was asked."""
        key = binding.location().key()
        keep_for = wake.STASH_TTL_S if automatic else 0.0
        refusal = self._wake_limits.refusal(key, lang)
        if refusal:
            await self._reply(msg, refusal, keep_for=keep_for)
            return False
        self._wake_limits.begin(key)
        self._wake_next.pop(key, None)  # this is its one try, whoever asked
        result: dict[str, Any] = {}
        try:
            await self._reply(msg, wake.text(lang, "waking"))
            try:
                extra: dict[str, Any] = {"restore": restore} if restore else {}
                if elsewhere:
                    extra["elsewhere"] = True
                if key_confirmed:
                    extra["key_confirmed"] = True
                if automatic:
                    extra["automatic"] = True
                result = (await self._seams.wake_fresh(binding.pane_id, binding.workspace_path, binding.agent,
                                                       self._binding_name(binding), **extra) if fresh else
                          await self._seams.wake(binding.pane_id, binding.workspace_path, binding.session_id,
                                                 **extra))
            except Exception as exc:  # noqa: BLE001 — answered as a failed wake
                log.warning("channels: waking %s failed: %s", binding.pane_id, exc)
                result = {"ok": False, "code": "error", "started": True}
        finally:
            self._wake_limits.end(key, counted=bool(result.get("ok") or result.get("started", True)),
                                  succeeded=bool(result.get("ok")))
        hint = wake.text(lang, "typed_hint", commands="{commands}")
        open_pane = str(result.get("open_pane_id") or "")
        if result.get("code") == "session-open-elsewhere" and open_pane \
                and not any(b.pane_id == open_pane for b in self.store.bindings()):
            # The conversation is already open in another pane no chat drives: follow it there.
            await run_in_db_thread(self.store.rename_pane, binding.pane_id, open_pane)
            await self._changed()
            await self._reply(msg, wake.text(lang, "moved_to_open", name=str(result.get("open_pane_name") or open_pane)))
            moved = self._binding_for(msg) or binding
            self._enqueue(key, lambda: self._deliver_kept(msg, moved, open_pane, lang))
            return True
        code = str(result.get("code") or "")

        async def why(text: str) -> str:
            """``text``, and for a message that opened the pane that it is kept for a wake."""
            if not automatic:
                return text
            await self._note_kept(msg)
            return f"{text}\n{wake.text(lang, 'offline_wake', minutes=self._kept_minutes(msg))}"

        if code == "paid-confirm":
            await self._note_kept(msg)
            await self._reply(msg, wake.text(lang, "offline_wake", minutes=self._kept_minutes(msg)),
                              buttons=[(wake.text(lang, "button_paid"), WAKE_CALLBACK), *unlink_buttons(lang)],
                              typed_hint=hint, keep_for=wake.STASH_TTL_S)
            return True
        carded = ((code == "session-open-elsewhere" and open_pane and not elsewhere)
                  or (code == "key-account-unclear" and not key_confirmed)
                  or (code == "ask-refused" and not restore))
        if carded and self._card_location(msg) is None:
            # No chat where a press on the card would count.
            await self._reply(msg, await why(wake.text(lang, "dm_first")), buttons=wake_buttons(lang) if automatic else None,
                              typed_hint=hint, keep_for=keep_for)
            return False
        if code == "session-open-elsewhere" and open_pane and not elsewhere \
                and await self._ask_wake_elsewhere(msg, binding, lang):
            await self._reply(msg, await why(wake.text(lang, "elsewhere_confirm")), keep_for=keep_for)
            return False
        if code == "key-account-unclear" and not key_confirmed \
                and await self._ask_wake_key(msg, binding, lang, fresh=fresh, restore=restore):
            await self._reply(msg, await why(wake.text(lang, "key_account_confirm")), keep_for=keep_for)
            return False
        if code == "ask-refused" and not restore \
                and await self._ask_wake_scope(msg, lang, key_confirmed=key_confirmed, elsewhere=elsewhere,
                                               question=await why(wake.text(lang, "ask_scope"))):
            loc = self._card_location(msg)
            if automatic and loc is not None and loc.key() != msg.location_key():
                # The card is in the sender's own chat: this one is told so, and that its message is kept.
                await self._reply(msg, await why(notices.text(lang, "relay_sent_to_dm")), keep_for=keep_for)
            return False
        if code == "quota":
            # Refused the same way until another account is chosen; a kept message then needs a wake.
            await self._reply(msg, await why(wake.text(lang, "quota_switch", agent=str(result.get("agent") or "CLI"))),
                              buttons=[(account_menu.text(lang, "open"), account_menu.OPEN_CALLBACK),
                                       *(wake_buttons(lang) if automatic else unlink_buttons(lang))],
                              typed_hint=hint, keep_for=keep_for)
            return False
        if not result.get("ok"):
            # Unlinking does not help a key agents may not use; waking again, once allowed, does.
            buttons = (_offer_buttons(lang, binding)[:0 if fresh else 1] if code == "agents-not-allowed"
                       else fresh_buttons(lang) if code in wake.UNRESUMABLE_REASONS and binding.agent and not fresh
                       else unlink_buttons(lang) if code in wake.DEAD_END_CODES or fresh
                       else _offer_buttons(lang, binding))
            text = wake.outcome_text(lang, result)
            if code not in wake.UNRESUMABLE_REASONS and code not in wake.DEAD_END_CODES:
                text = await why(text)  # else no wake brings its conversation back
            elif automatic:
                # The chat takes it as not sent: a restart must not send it in hours later.
                await self._note_kept(msg)
                if buttons == fresh_buttons(lang):
                    text += "\n" + wake.text(lang, "kept_fresh", minutes=self._kept_minutes(msg))
            if automatic and buttons == wake_buttons(lang) and (
                    code in wake.UNRESUMABLE_REASONS or code in ("session-open-elsewhere", "key-account-unclear")):
                buttons = unlink_buttons(lang)  # a wake would be refused the same way
            await self._reply(msg, text, buttons=buttons, typed_hint=hint, keep_for=keep_for)
            return False
        pane_id = str(result.get("pane_id") or binding.pane_id)
        if self._successor_bound_elsewhere(result, binding, pane_id):
            # The pane that took the closed one over drives another chat: this one cannot
            # follow it (a pane has one binding), so it stays where it is and may unlink.
            await self._reply(msg, wake.text(lang, "succeeded_bound", name=self._binding_name(binding),
                                             to=str(result.get("pane_name") or pane_id)),
                              buttons=unlink_buttons(lang), typed_hint=hint, keep_for=keep_for)
            self._drop_kept(binding)  # no wake brings the pane back to this chat
            return True
        if pane_id != binding.pane_id:
            await run_in_db_thread(self.store.rename_pane, binding.pane_id, pane_id)
            await self._changed()
        elif binding.dormant:
            await run_in_db_thread(self.store.activate, pane_id)
            await self._changed()
        current = self._binding_for(msg) or binding
        kept = await self._live_kept(key)
        woke = "woke_fresh" if fresh else "woke"
        if result.get("succeeded"):
            # The closed pane was taken over: the chat now drives the successor.
            await self._reply(msg, wake.text(lang, "succeeded", name=self._binding_name(binding),
                                             to=str(result.get("pane_name") or pane_id)))
        else:
            await self._reply(msg, wake.text(lang, "woke_sent", count=len(kept))
                              if kept and not fresh and not self._on_prompt(pane_id)
                              else wake.text(lang, woke))
        if result.get("paid"):
            await self._reply(msg, wake.text(lang, "woke_paid"))
        # A job of its own: a wake approved on a card runs outside the chat's worker, and two
        # senders of the kept messages at once could swap them.
        self._enqueue(key, lambda: self._deliver_kept(msg, current, pane_id, lang))
        return True

    def _card_location(self, msg: InboundMessage) -> Location | None:
        """Where a card only the user may answer goes: this chat when it is a direct one,
        else the sender's own direct chat, so the press counts as theirs (on Telegram its id
        is theirs; on Discord and Slack the one remembered with them as its sender, None
        until they have written to the bot in private)."""
        if msg.is_direct or msg.platform not in USER_PLATFORMS:
            return Location(msg.platform, msg.account, msg.chat_id, msg.thread_id, "")
        if msg.platform == "telegram":
            return Location(msg.platform, msg.account, msg.sender_id, "", "")
        adapter = self._adapters.get((msg.platform, msg.account))
        chats = self.store.chats(msg.platform, _bot_key(adapter)) if adapter is not None else []
        chat = next((c for c in chats if msg.sender_id and _direct_sender(msg.platform, c) == msg.sender_id), None)
        return Location(msg.platform, msg.account, str(chat["chat_id"]), "", "") if chat is not None else None

    async def _ask_wake_scope(self, msg: InboundMessage, lang: str, *, question: str, key_confirmed: bool = False,
                              elsewhere: bool = False) -> bool:
        """The resume setting "ask every time": the chat gets the window's question, every
        choice it offers plus Cancel. False when no card could be shown."""
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None or not adapter.capabilities.buttons:
            return False
        loc = self._card_location(msg)
        if loc is None:
            return False
        token = secrets.token_urlsafe(8)
        buttons = [(wake.text(lang, f"scope_{c}"), f"{WAKE_SCOPE_PREFIX}{token}:{c}")
                   for c in (*WAKE_SCOPE_CHOICES, "cancel")]
        if not await self._notice(adapter, loc, question, buttons=buttons):
            return False
        self._wake_scopes[token] = (loc.key(), msg, self._clock(), key_confirmed, elsewhere)
        return True

    async def _card_binding(self, msg: InboundMessage, binding: Binding, lang: str) -> Binding | None:
        """The chat's binding when a wake card is approved, if it is still on the pane the card
        was posted for; otherwise None, and the chat is told to wake again."""
        current = self._binding_for(msg)
        if current is None or current.pane_id != binding.pane_id:
            await self._reply(msg, wake.text(lang, "card_pane_changed"))
            return None
        return current

    async def _ask_wake_elsewhere(self, msg: InboundMessage, binding: Binding, lang: str) -> bool:
        """The conversation is open in another pane that another chat drives: a card asks
        whether to wake it here anyway; approving wakes it past the other pane."""
        from .. import change_gate

        async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            current = await self._card_binding(msg, binding, lang)
            if current is None:
                return [{"id": i["id"], "ok": False, "error": "the chat is linked to another pane"} for i in items]
            woke = await self._wake(msg, current, lang, elsewhere=True)
            return [{"id": i["id"], "ok": woke} for i in items]

        name = self._binding_name(binding)
        loc = self._card_location(msg)
        if loc is None:
            return False
        decision = await change_gate.authorize(
            {"kind": "channel", "pane_id": binding.pane_id, "pane_name": name,
             "workspace": binding.workspace_path},
            "pane.wake_elsewhere", "", [{"id": binding.pane_id, "label": name}], apply=apply, window=False,
            chat_ref={"channel": loc.platform, "account": loc.account, "chat_id": loc.chat_id,
                      "thread_id": loc.thread_id, "lang": lang})
        return decision.decision == "request"

    async def _ask_wake_key(self, msg: InboundMessage, binding: Binding, lang: str, *, fresh: bool,
                            restore: str) -> bool:
        """Navide cannot confirm the API key account belongs to the pane: a card asks whether
        to wake it anyway; approving wakes it (or, ``fresh``, opens the new conversation) on
        the key. False when no card can be posted."""
        from .. import change_gate

        if change_gate.post_request_to_chat is None:
            return False

        async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            current = await self._card_binding(msg, binding, lang)
            if current is None:
                return [{"id": i["id"], "ok": False, "error": "the chat is linked to another pane"} for i in items]
            woke = await self._wake(msg, current, lang, fresh=fresh, restore=restore, key_confirmed=True)
            return [{"id": i["id"], "ok": woke} for i in items]

        name = self._binding_name(binding)
        loc = self._card_location(msg)
        if loc is None:
            return False
        decision = await change_gate.authorize(
            {"kind": "channel", "pane_id": binding.pane_id, "pane_name": name,
             "workspace": binding.workspace_path},
            "pane.wake_key_unclear", "", [{"id": binding.pane_id, "label": name}], apply=apply, window=False,
            chat_ref={"channel": loc.platform, "account": loc.account, "chat_id": loc.chat_id,
                      "thread_id": loc.thread_id, "lang": lang})
        return decision.decision == "request"

    async def _wake_scope_press(self, msg: InboundMessage) -> None:
        """A press on the restore-scope card: the user's own, in the chat it was sent to, once.
        A scope wakes again with it; Cancel wakes nothing."""
        token, _, choice = msg.callback_data[len(WAKE_SCOPE_PREFIX):].rpartition(":")
        pending = self._wake_scopes.get(token)
        lang = await self._lang()
        if pending is None:
            await self._reply(msg, notices.text(lang, "relay_expired"))
            return
        if pending[0] != msg.location_key() or not self.counts_as_user(msg):
            # Answered where it was sent, by the user in person: say so, the card stays.
            if self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
                await self._reply(msg, notice_text.text(lang, "press_in_private"))
            return
        del self._wake_scopes[token]
        if self._clock() - pending[2] > wake.SCOPE_CARD_TTL_S:
            await self._reply(msg, notices.text(lang, "relay_expired"))
            return
        if choice not in WAKE_SCOPE_CHOICES:
            await self._reply(msg, wake.text(lang, "scope_cancelled"))
            return
        asked = pending[1]
        binding = self._binding_for(asked)
        if binding is None:
            await self._reply(msg, wake.text(lang, "card_pane_changed"))
            return
        await self._wake(asked, binding, lang, fresh=choice == "fresh", restore=choice, key_confirmed=pending[3],
                         elsewhere=pending[4])

    def _set_kept(self, key: str, kept: list[tuple[float, InboundMessage]]) -> None:
        """Keep ``kept`` for ``key`` (none: forget it). Each one's channel_inbound row is parked,
        so a restart replays it into the same wait instead of losing it."""
        if kept:
            self._wake_kept[key] = kept
            if key not in self._kept_watching:
                self._kept_watching.add(key)
                self._spawn(self._watch_kept(key))
        else:
            self._wake_kept.pop(key, None)
            self._wake_next.pop(key, None)

    async def _note_kept(self, msg: InboundMessage) -> None:
        """The chat is about to be told how long ``msg`` is kept: it counts from now, once."""
        if msg.kept_at:
            return
        msg.kept_at = time.time()
        try:
            await run_in_db_thread(self.store.note_inbound, msg.inbound_ids, "kept_at", msg.kept_at)
        except Exception as exc:  # noqa: BLE001 — at worst a restart lets it last longer
            log.warning("channels: noting the wait on inbound rows %s failed: %s", msg.inbound_ids, exc)

    def _kept_left(self, msg: InboundMessage, since: float | None = None,
                   ttl: float = wake.STASH_TTL_S) -> float:
        """Seconds ``msg`` may still be kept, counted from when the chat was told so (or else,
        for a wait longer than wake.STASH_TTL_S, from when it was sent): neither a restart, a
        computer that slept nor a wait before this one starts it again. ``since``: when this
        wait began, on ``_clock``."""
        began = msg.kept_at
        if not began and ttl > wake.STASH_TTL_S:
            began = min((t for t in (msg.received_at, msg.ts) if t > 0), default=0.0)
        age = time.time() - began if began else 0.0
        return ttl - max(age, self._clock() - since if since is not None else 0.0)

    def _kept_minutes(self, msg: InboundMessage, since: float | None = None) -> int:
        """``_kept_left`` as the chat is told it."""
        return max(1, math.ceil(self._kept_left(msg, since) / 60))

    async def _tell_expired(self, msgs: list[InboundMessage], ttl: float) -> None:
        """Tell one chat which of its messages outlived ``ttl`` and were not sent in."""
        key = "not_sent_expired_day" if ttl >= inbound.REPLAY_MAX_AGE_S else "not_sent_expired"
        await self._reply(msgs[0], wake.text(await self._lang(), key, minutes=int(ttl // 60),
                                             count=len(msgs), items=wake.quoted([_preview(m) for m in msgs])),
                          keep_for=inbound.REPLAY_MAX_AGE_S)
        await self._finish_inbound(tuple(i for m in msgs for i in m.inbound_ids))

    async def _live_kept(self, key: str) -> list[tuple[float, InboundMessage]]:
        """What is kept for ``key`` and still within its TTL; the chat is told which expired."""
        kept = list(self._wake_kept.get(key, []))
        # With its bot off nobody can be told: it expires, said so, once the bot is back.
        expired = [k for k in kept if self._bot_on(k[1]) and self._kept_left(k[1], k[0]) <= 0]
        if expired:
            self._set_kept(key, [k for k in kept if k not in expired])
            await self._tell_expired([m for _, m in expired], wake.STASH_TTL_S)
        return list(self._wake_kept.get(key, []))

    def _drop_kept(self, binding: Binding) -> None:
        """The chat no longer drives ``binding``'s pane: what was kept for it is not sent, said so."""
        key = binding.location().key()
        dropped = [(at, m, binding) for at, m in self._wake_kept.get(key, [])]
        self._set_kept(key, [])

        async def tell() -> None:
            await self._tell_held(dropped, await self._lang(), "revoked")

        if dropped:
            self._enqueue(key, tell)

    def _bot_on(self, msg: InboundMessage) -> bool:
        """Channels are on and the bot ``msg`` came through is running."""
        return self.store.global_enabled() and (msg.platform, msg.account) in self._adapters

    def _on_prompt(self, pane_id: str) -> bool:
        """The pane waits on a prompt or a menu (a resume menu, a folder to trust, a paid
        choice): text typed now would answer it."""
        return self._seams.pane_state(pane_id).get("display_status") == "awaiting"

    async def _watch_kept(self, key: str) -> None:
        """While something is kept for ``key``: send it in once its pane is open, however it was
        opened, and say so when it expires. On the chat's own worker, so it keeps its place
        among the chat's messages; not queued behind a job still running there."""
        try:
            while self._wake_kept.get(key):
                await asyncio.sleep(AWAITING_PROBE_EVERY_S)
                kept = self._wake_kept.get(key)
                if kept and key not in self._workers:
                    self._enqueue(key, lambda m=kept[0][1]: self._check_kept(m, key))
        finally:
            self._kept_watching.discard(key)

    async def _check_kept(self, msg: InboundMessage, key: str) -> None:
        await self._live_kept(key)
        binding = self._binding_for(msg)
        pane_id = self._seams.resolve_pane(binding.pane_id) if binding is not None else ""
        if not self._bot_on(msg) or binding is None or not pane_id:
            return
        if self._seams.pane_placeholder(pane_id):
            await self._open_next(binding, key)
            return
        if not self._seams.pane_live(pane_id):
            return
        await self._deliver_kept(msg, binding, pane_id, await self._lang())

    async def _open_next(self, binding: Binding, key: str) -> None:
        """Open the binding's pane for a kept message the wake limits held back, once they
        allow it: one try, and only while the message is kept and its sender allowed."""
        msg = self._wake_next.get(key)
        if msg is None:
            return
        if not any(m is msg for _, m in self._wake_kept.get(key, [])) \
                or not self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
            del self._wake_next[key]
            return
        lang = await self._lang()
        if not self._seams.windows_open() or _offer_buttons(lang, binding) != wake_buttons(lang) \
                or self._wake_limits.refusal(key, lang):
            return
        # The wake itself asks before it spends a paid key, and says why when nothing opened.
        await self._wake(msg, binding, lang, automatic=True)

    async def _deliver_kept(self, msg: InboundMessage, binding: Binding, pane_id: str, lang: str) -> None:
        """Send in, in order, what was kept for the binding while its pane was not online,
        before what follows; each row stays until the pane has it (``_deliver``). Each is taken
        off the list before anything is awaited, so it goes in once; what is left when the pane
        comes to a prompt, or its window closes, stays kept, behind what waits for the prompt."""
        key = binding.location().key()
        await self._live_kept(key)
        # Nothing from the chat goes in while channels or its bot are off; it stays kept, and ages.
        while self._wake_kept.get(key) and self._bot_on(msg):
            # A kept /cli or /model may have put a new pane in this one's place.
            pane_id = self._seams.resolve_pane(pane_id)
            if not pane_id or self._seams.pane_placeholder(pane_id) or not self._seams.pane_live(pane_id) \
                    or self._on_prompt(pane_id):
                return
            if self._prompt_held.get(pane_id) or self._going_in.get(pane_id):
                self._release_held(pane_id)  # behind them: looked at again once they are in
                return
            kept_at, kept_msg = self._wake_kept[key][0]
            self._set_kept(key, self._wake_kept[key][1:])
            current = self._binding_for(kept_msg)
            if current is None or pane_id not in (current.pane_id, self._seams.resolve_pane(current.pane_id)) \
                    or not self.gate.is_allowed(kept_msg.platform, kept_msg.sender_id, kept_msg.account):
                # Unbound, rebound, or its sender taken off the allowlist, while it was kept.
                await self._tell_held([(kept_at, kept_msg, binding)], lang, "revoked")
                continue

            async def send(m: InboundMessage = kept_msg, at: float = kept_at, bound: Binding = current,
                           to: str = pane_id) -> None:
                if not await self._navide_command(m, bound, to, fresh=False):
                    await self._deliver(m, bound, to, held_since=at, fresh=False)

            await self._settle(kept_msg, send)

    def _adopt_lost_kept(self) -> None:
        """At start: what was kept for a wake when the backend last stopped is gone. Hold its
        previews until each chat's bot is running to be told; chats no longer bound are dropped."""
        try:
            lost = self.store.lost_previews()
            for key, previews in self.store.kept_previews().items():
                lost[key] = lost.get(key, []) + previews
            bound = {b.location().key() for b in self.store.bindings()}
            self.store.set_lost_previews({k: v for k, v in lost.items() if k in bound})
            self.store.set_kept_previews({})
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: reading the kept messages from before the restart failed: %s", exc)

    async def _report_lost_kept(self, bot: BotKey) -> None:
        """Tell ``bot``'s chats which kept messages a restart lost, then forget the previews."""
        try:
            lost = self.store.lost_previews()
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: reading the lost kept messages failed: %s", exc)
            return
        adapter = self._adapters.get(bot)
        if not lost or adapter is None:
            return
        lang = await self._lang()
        for b in self.store.bindings():
            loc = b.location()
            previews = lost.get(loc.key())
            if not previews or (b.platform, b.account) != bot:
                continue
            text = wake.text(lang, "not_sent_restart", count=len(previews), items=wake.quoted(previews))

            async def tell(adapter: Any = adapter, loc: Location = loc, text: str = text) -> None:
                # Kept when the notice did not go: the bot's next start tries again.
                if await self._notice(adapter, loc, text):
                    self._forget_lost(loc.key())

            self._enqueue(loc.key(), tell)

    def _forget_lost(self, key: str, *, prefix: bool = False) -> None:
        """Delete the lost previews of location ``key`` (with ``prefix``, of every location
        whose key starts with it: a whole bot or platform)."""
        try:
            lost = self.store.lost_previews()
            kept = {k: v for k, v in lost.items() if not (k.startswith(key) if prefix else k == key)}
            if kept != lost:
                self.store.set_lost_previews(kept)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: forgetting the lost kept messages of %s failed: %s", key, exc)

    async def _resolve_after_startup(self, pane_id: str) -> str:
        """The pane's current id; during the startup grace an unknown pane is waited for."""
        current = self._seams.resolve_pane(pane_id)
        while not current and self._clock() - self._started_at < STARTUP_GRACE_S:
            await asyncio.sleep(STARTUP_POLL_S)
            current = self._seams.resolve_pane(pane_id)
        return current

    async def _debounced_deliver(self, msg: InboundMessage, binding: Binding, pane_id: str) -> None:
        if DEBOUNCE_S <= 0:
            await self._deliver(msg, binding, pane_id)
            return
        key = (msg.location_key(), msg.sender_id)
        now = self._clock()
        buf = self._debounce.get(key)
        if buf is None:
            buf = _Debounce(msg, binding, pane_id, [], now)
            self._debounce[key] = buf
        if buf.msg.reply_to_text and not msg.reply_to_text:
            # A follow-up line keeps the quote an earlier line in the same message replied to.
            msg = dataclasses.replace(msg, reply_to_text=buf.msg.reply_to_text,
                                      reply_to_sender=buf.msg.reply_to_sender,
                                      reply_to_sender_id=buf.msg.reply_to_sender_id,
                                      reply_to_self=buf.msg.reply_to_self)
        buf.msg, buf.binding, buf.pane_id = msg, binding, pane_id
        buf.texts.append(msg.text)
        buf.inbound_ids.extend(msg.inbound_ids)
        self._park(msg)
        buf.attachments.extend(msg.attachments)
        if buf.task is not None:
            buf.task.cancel()
        wait = max(0.0, min(DEBOUNCE_S, buf.first_at + DEBOUNCE_MAX_S - now))
        buf.task = self._spawn(self._flush_debounce(key, buf, wait))

    async def _flush_debounce(self, key: tuple[str, str], buf: _Debounce, wait: float) -> None:
        await asyncio.sleep(wait)
        if self._debounce.get(key) is not buf:
            return
        del self._debounce[key]
        # An attachment-only line has no text: it adds a file, not a blank line.
        joined = dataclasses.replace(buf.msg, text="\n".join(t for t in buf.texts if t),
                                     attachments=list(buf.attachments), inbound_ids=tuple(buf.inbound_ids))
        # Back onto the location's worker so it stays ordered with that chat's other jobs.
        self._enqueue(joined.location_key(),
                      lambda: self._settle(joined, lambda: self._deliver(joined, buf.binding, buf.pane_id)))

    def _sole_bot(self, platform: str) -> bool:
        """At most one enabled bot on ``platform`` (the only case before several bots)."""
        return sum(1 for (p, _a), acct in self.store.accounts().items() if p == platform and acct["enabled"]) <= 1

    def _relay_enabled(self, platform: str, account: str) -> bool:
        acct = self.store.accounts().get((platform, account))
        # Always on: every chat approval is screened by Navide Guard (Phase C), so there
        # is no per-platform switch; a stale ``permission_relay: false`` is ignored.
        return bool(acct)

    def _bare_answer(self, msg: InboundMessage) -> relay.RelayAnswer | None:
        """``2`` / ``yes`` with no id answers the chat's prompt when exactly one is live."""
        choice, text = relay.parse_bare(msg.text)
        if not choice:
            return None
        live = self.relay.for_location(msg.location_key())
        if len(live) != 1:
            return None
        if (text or "," in choice) and relay.answer_payload(live[0], choice, text) is None:
            return None  # "2 more tests please" is a message, not an answer
        if live[0].needs_id:
            return None
        if live[0].reissued and not self._written_after(live[0], msg):
            return None  # meant for the card this one replaced (_early_bare_answer)
        return relay.RelayAnswer(live[0].id, choice, text)

    def _early_bare_answer(self, msg: InboundMessage) -> relay.RelayRequest | None:
        """The card a bare ``1`` / ``yes`` would have answered had that card not needed its
        id with it, or had it not been written before the re-sent card reached the chat."""
        choice, text = relay.parse_bare(msg.text)
        live = self.relay.for_location(msg.location_key())
        if not choice or text or len(live) != 1:
            return None
        if live[0].needs_id:
            return live[0]
        if not live[0].reissued:
            return None
        return None if self._written_after(live[0], msg) else live[0]

    def _tick(self) -> float:
        """time.time(), always later than the last one: which of two events came first, even
        on a coarse clock or one that was set back."""
        self._last_tick = max(time.time(), self._last_tick + 1e-6)
        return self._last_tick

    def _card_sent(self, request: relay.RelayRequest, ids: list[str], text: str) -> None:
        """``request``'s card reached its chat as the messages ``ids``; the last one has the
        buttons, and is the one an answer is compared with."""
        request.message_id = ids[-1]
        # A chunked prompt keeps only its last chunk in the edited message.
        request.message_text = text if len(ids) == 1 else ""
        request.sent_at = self._tick()

    def _written_after(self, request: relay.RelayRequest, msg: InboundMessage) -> bool:
        """Whether ``msg`` was written after ``request``'s card reached the chat: by the
        platform's own order where it has one (OrderedAdapter), so this machine's clock does
        not matter; elsewhere by the order Navide saw them in, except for what comes in right
        after a reconnect, which may have waited since before the card. False when unclear."""
        adapter = self._adapters.get((msg.platform, msg.account))
        if not request.sent_at or adapter is None:
            return False
        compare = getattr(adapter, "written_after", None)
        known = compare(request.message_id, msg) if compare is not None else None
        if known is not None:
            return bool(known)
        connected = adapter.status.last_connected_at or 0.0
        if msg.received_at - connected < RECONNECT_BACKLOG_S:
            return False
        return msg.received_at > request.sent_at

    async def _ask_again(self, msg: InboundMessage, pane_id: str, *,
                         follows: bool = False) -> relay.RelayRequest | None:
        """The live request of a pane parked on a prompt, for the user who just did something
        in ``msg``'s chat: the one there is, or else a new card read off the screen as it is
        now (its last one ran out, or none was ever sent). None when nothing could be sent.
        ``follows``: a live card was answered just now, and the screen had moved on; the new
        one takes a button or its id only (RelayRequest.replaced)."""
        for _ in range(int(ASK_AGAIN_WAIT_S / ASK_AGAIN_POLL_S)):
            if pane_id not in self._awaiting_busy:
                break
            await asyncio.sleep(ASK_AGAIN_POLL_S)  # another card is being read or sent: that one will do
        self.relay.prune()
        live = self.relay.for_pane(pane_id)
        if not live and self._seams.pane_state(pane_id).get("display_status") == "awaiting":
            route = self.mirror.route(pane_id)
            await self._post_awaiting(pane_id, Location(msg.platform, msg.account, msg.chat_id, msg.thread_id),
                                      route.child if route else "", again=True, follows=follows)
            live = self.relay.for_pane(pane_id)
        return live[0] if live else None

    def _just_answered(self, pane_id: str) -> bool:
        """Whether a chat answered the pane's prompt so recently that it may still be on screen."""
        shown = self._awaiting_shown.get(pane_id)
        return shown is not None and shown.answered_at is not None \
            and self._clock() - shown.answered_at < ANSWER_SETTLE_S

    def _pane_of_old_card(self, msg: InboundMessage, request_id: str) -> str:
        """The pane an expired card in ``msg``'s chat was for: the one last shown it, else
        the chat's own; "" for a chat that drives no pane."""
        binding = self._binding_for(msg)
        if binding is None:
            return ""
        for pane_id, shown in self._awaiting_shown.items():
            if shown.request_id == request_id:
                route = self.mirror.route(pane_id)
                if route is not None and route.binding.location().key() == msg.location_key():
                    return pane_id
        return self._seams.resolve_pane(binding.pane_id)

    async def _expired_answer(self, msg: InboundMessage, request_id: str) -> None:
        """An answer to a card that is gone: the chat is told, and shown the card that
        stands now, a new one if the pane still waits with none. The answer is not used."""
        text = notices.text(await self._lang(), "relay_expired")
        pane_id = self._pane_of_old_card(msg, request_id)
        live = [r for r in self.relay.for_pane(pane_id) if r.loc.key() == msg.location_key()] if pane_id else []
        if live and live[0].message_id:
            try:
                await self.mirror.send(live[0].loc, text, reply_to=live[0].message_id)
            except Exception as exc:  # noqa: BLE001
                log.warning("channels: reply on %s failed: %s", msg.platform, exc)
            return
        await self._reply(msg, text)
        if pane_id:
            await self._ask_again(msg, pane_id)

    async def _held_by_prompt(self, msg: InboundMessage, pane_id: str, binding: Binding,
                              since: float | None = None) -> bool:
        """A pane waiting on a permission-type prompt would queue the text behind the prompt
        with no end: the text is kept instead, said so, and sent in once the prompt clears
        (``_watch_held``), for held.HELD_TTL_S at most. ``since``: when it was first kept."""
        if self._seams.pane_state(pane_id).get("display_status") != "awaiting":
            return False
        self.relay.prune()  # a card past its time has buttons that no longer work
        live = self.relay.for_pane(pane_id)
        local_only = asked_again = False
        if not live:
            try:
                info = await self._seams.awaiting_info(pane_id)
            except Exception:  # noqa: BLE001
                return False
            if info.get("kind") != "permission":
                return False  # a question is answered by typing
            local_only = not info.get("answerable", True)
            request = None if local_only else await self._ask_again(msg, pane_id)
            if request is not None:
                live = [request]
                asked_again = request.loc.key() == msg.location_key()
        # Several lines that came with files are kept, files and all.
        if relay.only_bare_answers(msg.text) and not (msg.attachments and "\n" in msg.text.strip()):
            self._not_to_pane(msg, "a bare answer while the pane waits on a prompt; the chat is told")
            # A bare yes / 2 that answered nothing here is not kept: sent in later, it would
            # answer whatever prompt is on the screen by then.
            if live and not asked_again:
                await self._bare_refused(msg, live[0])
            else:
                lang = await self._lang()
                how = (relay.answer_hint(live[0], lang, example=True) if live
                       else notices.text(lang, "awaiting_local") if local_only else "")
                await self._reply(msg, notices.text(lang, "held_by_prompt", how=how).rstrip())
            return True
        if not self._prompt_held.get(pane_id) \
                and self._seams.pane_state(pane_id).get("display_status") != "awaiting":
            return False  # cleared while its card was being read: nothing left to wait for
        log.info("channels: %s -> pane %s: kept: the pane waits on a prompt", _loc_log(msg), pane_id)
        await self._hold(msg, binding, pane_id, live[0] if live else None, since,
                         local_only=local_only, card_above=asked_again)
        return True

    async def _hold(self, msg: InboundMessage, binding: Binding, pane_id: str,
                    request: relay.RelayRequest | None, since: float | None, *,
                    local_only: bool = False, card_above: bool = False) -> None:
        """Keep ``msg`` for ``pane_id`` until its prompt clears and tell the chat, quoting the
        prompt with its own buttons as the old warning did, plus a withdraw button.
        ``local_only``: no keys Navide could press for this CLI. ``card_above``: the
        prompt's card was sent just now, so it is not quoted again."""
        lang = await self._lang()
        since = self._clock() if since is None else since
        await self._note_kept(msg)
        if self._kept_left(msg, since) <= 0:
            await self._tell_held([(since, msg, binding)], lang, "expired", minutes=int(held.HELD_TTL_S // 60))
            return
        kept = self._prompt_held.setdefault(pane_id, [])
        kept.append((since, msg, binding))
        self._park(msg)
        if pane_id not in self._held_watching:
            self._held_watching.add(pane_id)
            self._spawn(self._watch_held(pane_id))
        notice = held.text(lang, "held", n=len(kept), minutes=self._kept_minutes(msg, since))
        owner = outbound.HELD_NOTICE + msg.message_id
        withdraw = [busy_buttons(lang)[0]]
        adapter = self._adapters.get((msg.platform, msg.account))
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        if request is None or adapter is None or card_above:
            local = f"\n{notices.text(lang, 'awaiting_local')}" if local_only else ""
            await self._reply(msg, f"{notice}{local}", buttons=withdraw, keep_for=held.HELD_TTL_S, owner=owner)
            return
        if request.loc.key() != loc.key():
            # Prompted in another chat: an answer from here is refused, and its message is not here.
            await self._reply(msg, f"{notice}\n{relay.answer_hint(request, lang)}", buttons=withdraw,
                              keep_for=held.HELD_TTL_S, owner=owner)
            return
        text = f"{notice}\n{relay.held_text(request, lang)}"
        buttons = (_relay_buttons(adapter, request, lang) or []) + (withdraw if adapter.capabilities.buttons else [])
        try:
            ids = await self.mirror.send(loc, text, buttons=buttons or None, reply_to=request.message_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: reply on %s failed: %s", msg.platform, exc)
            # How long it is kept is said all the same; the prompt has its own card.
            await self._reply(msg, notice, buttons=withdraw, keep_for=held.HELD_TTL_S, owner=owner)
            return
        if ids:
            # Settled with the prompt; a chunked notice keeps only its last chunk.
            request.held.append((ids[-1], text if len(ids) == 1 else ""))

    def _still_held(self, loc: Location, message_id: str) -> bool:
        """That message of the chat still waits for a prompt to clear."""
        return any(m.message_id == message_id and m.location_key() == loc.key()
                   for kept in self._prompt_held.values() for _since, m, _binding in kept)

    async def _watch_held(self, pane_id: str) -> None:
        """Send in, in order and on each chat's own worker, what was kept while ``pane_id``
        waited on a prompt, once the prompt clears; what outlives held.HELD_TTL_S, or a pane
        that went away, is dropped and its chat told. Never answers the prompt."""
        try:
            while self._prompt_held.get(pane_id):
                await asyncio.sleep(AWAITING_PROBE_EVERY_S)
                lang = await self._lang()
                # No await from here until the list is written back: a new message lets it in too.
                kept = self._prompt_held.get(pane_id) or []
                if not kept:
                    break
                expired = [k for k in kept if self._bot_on(k[1]) and self._kept_left(k[1], k[0]) <= 0]
                if expired:
                    self._prompt_held[pane_id] = [k for k in kept if k not in expired]
                    await self._tell_held(expired, lang, "expired", minutes=int(held.HELD_TTL_S // 60))
                    try:
                        await self._offer_prompt(pane_id, expired)
                    except Exception as exc:  # noqa: BLE001 — what is still kept must stay watched
                        log.warning("channels: asking pane %s's prompt again failed: %s", pane_id, exc)
                if not self._prompt_held.get(pane_id):
                    break
                if not self._seams.resolve_pane(pane_id):
                    await self._tell_held(self._prompt_held.pop(pane_id), lang, "gone")
                    break
                if self._seams.pane_state(pane_id).get("display_status") == "awaiting":
                    continue
                self._release_held(pane_id)
        finally:
            if not self._prompt_held.get(pane_id):
                self._prompt_held.pop(pane_id, None)
            self._held_watching.discard(pane_id)

    def _release_held(self, pane_id: str) -> None:
        """``pane_id``'s prompt cleared: what waited for it goes in, in order, each on its own
        chat's worker."""
        for since, msg, binding in self._prompt_held.pop(pane_id, []):
            async def send(m: InboundMessage = msg, b: Binding = binding, s: float = since) -> None:
                await self._send_held(m, b, pane_id, s, await self._lang())

            self._go_in(pane_id, msg, send)

    def _go_in(self, pane_id: str, msg: InboundMessage, job: Callable[[], Awaitable[Any]]) -> None:
        """Queue ``job``, which sends ``msg`` into ``pane_id``, on its chat's worker. Until it
        has run, ``msg`` counts as ahead of what comes later; then what was kept for a wake
        behind it is looked at, not at the next tick of its watch."""
        entry, key = (msg, job), msg.location_key()
        self._going_in.setdefault(pane_id, []).append(entry)

        async def run() -> None:
            try:
                await self._settle(msg, job)
            finally:
                left = [e for e in self._going_in.get(pane_id, []) if e is not entry]
                if left:
                    self._going_in[pane_id] = left
                else:
                    self._going_in.pop(pane_id, None)
            if not left and self._wake_kept.get(key):
                self._enqueue(key, lambda: self._check_kept(msg, key))

        self._enqueue(key, run)

    def _queued_behind(self, msg: InboundMessage, pane_id: str, send: Callable[[], Awaitable[Any]]) -> bool:
        """Whether ``msg`` went behind messages that waited for ``pane_id``'s prompt, now
        cleared: they are let in at once and ``msg`` (by ``send``) after them."""
        going = self._going_in.get(pane_id, [])
        own = next((job for m, job in going if m is msg), None)
        if self._on_prompt(pane_id) or not (self._prompt_held.get(pane_id) or (going and own is None)):
            return False
        self._release_held(pane_id)
        self._park(msg)
        self._go_in(pane_id, msg, own or send)
        return True

    async def _offer_prompt(self, pane_id: str, expired: list[tuple[float, InboundMessage, Binding]]) -> None:
        """After kept messages were dropped with the pane still on its prompt: the chat of the
        last one that may still drive the pane gets a card it can answer. One with half its
        time left is quoted, once; an older one is replaced. A card live in another chat stays."""
        if self._seams.pane_state(pane_id).get("display_status") != "awaiting":
            return
        for _since, msg, binding in reversed(expired):
            current = self._binding_for(msg)
            if not self.store.global_enabled() or (msg.platform, msg.account) not in self._adapters \
                    or current is None or current.pane_id != binding.pane_id \
                    or not self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
                continue
            self.relay.prune()
            live = self.relay.for_pane(pane_id)
            here = [r for r in live if r.loc.key() == msg.location_key()]
            if here and (len(here) < len(live) or self._clock() - here[0].created < relay.REQUEST_TTL_S / 2):
                if not here[0].offered:
                    here[0].offered = True
                    await self._held_with_buttons(msg, here[0])
            elif here or not live:
                self._retire_relay(pane_id, "relay_superseded")
                request = await self._ask_again(msg, pane_id)
                if request is not None:
                    request.offered = True
            return

    async def _send_held(self, msg: InboundMessage, binding: Binding, pane_id: str, since: float,
                         lang: str) -> None:
        if not self._bot_on(msg):
            # Channels turned off, or this bot stopped or removed, while it was kept: nothing
            # from the chat goes in now. Told at once, or when the bot is back.
            await self._tell_held([(since, msg, binding)], lang, "revoked")
            return
        current = self._binding_for(msg)
        if current is None or current.pane_id != binding.pane_id \
                or not self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
            # Unbound, rebound elsewhere, or its sender taken off the allowlist while it was
            # kept: what the chat may no longer send is not sent for it now.
            await self._tell_held([(since, msg, binding)], lang, "revoked")
            return
        if self._kept_left(msg, since) <= 0:
            await self._tell_held([(since, msg, binding)], lang, "expired", minutes=int(held.HELD_TTL_S // 60))
            return
        if await self._deliver(msg, binding, pane_id, held_since=since, fresh=False):
            await self._reply(msg, held.text(lang, "sent", items=wake.quoted([_preview(msg)])))

    async def _tell_held(self, dropped: list[tuple[float, InboundMessage, Binding]], lang: str, key: str,
                         **kw: Any) -> None:
        """Tell each chat which of its kept messages were dropped (``key``: expired / gone /
        revoked)."""
        by_loc: dict[str, list[InboundMessage]] = {}
        for _since, msg, _binding in dropped:
            by_loc.setdefault(msg.location_key(), []).append(msg)
        for msgs in by_loc.values():
            items = wake.quoted([_preview(m) for m in msgs])
            await self._reply(msgs[0], held.text(lang, key, count=len(msgs), items=items, **kw),
                              keep_for=inbound.REPLAY_MAX_AGE_S)
        await self._finish_inbound(tuple(i for _s, m, _b in dropped for i in m.inbound_ids))

    def _drop_held(self, pane_id: str) -> None:
        """Unbind / rebind: forget what was kept for ``pane_id`` or through its binding (a
        child's prompt), each chat told on its own worker; never sent in afterwards."""
        dropped: list[tuple[float, InboundMessage, Binding]] = []
        for held_pane, kept in list(self._prompt_held.items()):
            gone = [k for k in kept if held_pane == pane_id or k[2].pane_id == pane_id]
            if gone:
                dropped += gone
                self._prompt_held[held_pane] = [k for k in kept if k not in gone]
        by_loc: dict[str, list[tuple[float, InboundMessage, Binding]]] = {}
        for k in dropped:
            by_loc.setdefault(k[1].location_key(), []).append(k)

        async def tell(items: list[tuple[float, InboundMessage, Binding]]) -> None:
            await self._tell_held(items, await self._lang(), "revoked")

        for key, items in by_loc.items():
            self._enqueue(key, lambda i=items: tell(i))

    async def status_details(self, pane_id: str) -> list[str]:
        """What /status adds under the pane tree: how long the pane has waited on a prompt,
        how many kept messages follow it, and its last turn's text (redacted, one line)."""
        lang = await self._lang()
        lines: list[str] = []
        kept = self._prompt_held.get(pane_id) or []
        if self._seams.pane_state(pane_id).get("display_status") == "awaiting":
            starts = [r.created for r in self.relay.for_pane(pane_id)] or [k[0] for k in kept]
            if starts:
                minutes = int(max(self._clock() - min(starts), 0) // 60)
                lines.append(held.text(lang, "status_awaiting", minutes=minutes))
        if kept:
            lines.append(held.text(lang, "status_held", count=len(kept)))
        # Redacted whole, as Guard's switch stands now, then cut: a cut first could split
        # a secret where redaction no longer recognises it.
        last = " ".join(redact.redact_outgoing(self._last_turn_text.get(pane_id, "")).split())
        if last:
            if len(last) > STATUS_LAST_CHARS:
                last = last[:STATUS_LAST_CHARS - 1] + "…"
            lines.append(held.text(lang, "status_last", text=last))
        return lines

    async def status_cards(self, rows: list[dict[str, Any]], loc: Location) -> str:
        """What /status adds after its details: one card per pane of the tree (bound pane
        first), the idle ones folded when there are many (channels.status_card). Account
        emails are whole only in a chat known to be direct."""
        lang = await self._lang()

        async def one(pid: str) -> dict[str, Any]:
            try:
                return await self._seams.pane_card(pid)
            except Exception as exc:  # noqa: BLE001 - a pane without a card still has its tree line
                log.warning("channels: /status card for %s failed: %s", pid, exc)
                return {}

        infos = await asyncio.gather(*(one(str(r["pane_id"])) for r in rows))
        return status_card.render(lang, list(zip(rows, infos)), lambda s: status_word(s, lang),
                                  group=self._kind_at(loc) != "direct")

    async def _list_pending(self, msg: InboundMessage) -> None:
        """/pending: send this chat's waiting prompts again, each with its buttons. The new
        message becomes the prompt's own (settled when it is answered); the old one drops
        its buttons. In an allowed sender's direct message it lists everything waiting,
        wherever it was asked: every pane's prompts and change cards move here, and
        pairing requests are named (they are answered on their own card)."""
        everywhere = self._from_allowed_dm(msg)
        bound = self._binding_for(msg)
        pane_id = self._seams.resolve_pane(bound.pane_id) if bound is not None else ""
        self.relay.prune()
        asked, told = None, False
        if pane_id and not self.relay.for_pane(pane_id) \
                and self._seams.pane_state(pane_id).get("display_status") == "awaiting":
            # Its card ran out, or none was ever sent: it is waiting all the same.
            asked = await self._ask_again(msg, pane_id)
            # Without a card (told to use the computer, or it could not be sent) the pane still
            # waits, unless it was answered a moment ago: "none" would be wrong.
            told = asked is not None or not self._just_answered(pane_id) \
                and self._seams.pane_state(pane_id).get("display_status") == "awaiting"
        live = [r for r in (self.relay.all() if everywhere else self.relay.for_location(msg.location_key()))
                if r is not asked]
        lang = await self._lang()
        others = await self._list_pending_elsewhere(msg, lang) if everywhere else 0
        if not live and (others or told):
            return
        if not live:
            # A bot that does not drive this chat stays quiet when several share it.
            if self._binding_for(msg) is not None or self._sole_bot(msg.platform):
                await self._reply(msg, notices.text(lang, "pending_none"))
            return
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None:
            return
        names = {str(p.get("pane_id")): str(p.get("name") or "") for p in self._seams.pane_directory()}
        for request in sorted(live, key=lambda r: r.created):
            minutes = int(max(self._clock() - request.created, 0) // 60)
            head = notices.text(lang, "pending_head", name=names.get(request.pane_id) or request.pane_id, minutes=minutes)
            to = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id) if everywhere else request.loc
            text = f"{head}\n{relay.prompt_text(request, request.command or request.prompt, lang, bold=_bold(to))}"
            buttons = _relay_buttons(adapter, request, lang)
            try:
                ids = await self.mirror.send(to, text, owner=request.pane_id, buttons=buttons or None)
            except Exception as exc:  # noqa: BLE001
                log.warning("channels: /pending to %s failed: %s", to.key(), exc)
                continue
            if not ids:
                continue
            old = dataclasses.replace(request)
            request.loc = to  # answered from here now
            request.reissued = True
            self._card_sent(request, ids, text)
            self._spawn(self._settle_prompt(old, "pending_relisted"))

    # ── /sync: synced items waiting for the user, in one message (sync_menu) ──

    @staticmethod
    def _sync_items(lang: str) -> list[sync_menu.Item]:
        from .. import sync_approval_cards

        return [sync_menu.Item((r["scope"], r["item_id"], r["digest"]), r["device"], r["name"])
                for r in sync_approval_cards.waiting(lang)]

    async def _sync_command(self, msg: InboundMessage) -> None:
        """/sync in the user's direct chat: the list, as buttons; where there are
        none, its lines only."""
        lang = await self._lang()
        items = await asyncio.to_thread(self._sync_items, lang)
        if not self._menu_buttons(msg):
            lines = [f"{n}. {sync_menu.SyncMenus.line(lang, i)}" for n, i in enumerate(items, 1)]
            await self._reply(msg, "\n".join([sync_menu.text(lang, "title", n=len(items)), *lines])
                              if items else sync_menu.text(lang, "none"))
            return
        chat_ref = {"channel": msg.platform, "account": msg.account, "chat_id": msg.chat_id,
                    "thread_id": msg.thread_id, "lang": lang}
        menu = self.sync_menus.create(location_key=msg.location_key(), sender_id=msg.sender_id, lang=lang,
                                      chat_ref=chat_ref, items=items)
        await self._sync_show(menu)

    async def _sync_show(self, menu: sync_menu.Menu, detail: str = "") -> None:
        """Render the menu into its message (a new one the first time); a list with
        nothing left in it closes the menu."""
        from .. import change_gate_text

        adapter = self._chat_adapter(menu.chat_ref)
        if adapter is None:
            return
        text, rows = self.sync_menus.render(menu, detail)
        fits, shown = self._one_message(menu.chat_ref)
        text = shown(change_gate_text.shown(text, menu.lang))
        if not fits(text):
            # One message is edited in place: a text too long for it is cut (the
            # whole text follows as a file where the chat takes one).
            lines = text.splitlines()
            while len(lines) > 1 and not fits("\n".join([*lines, "…"])):
                lines.pop()
            text = "\n".join([*lines, "…"])
        loc = self._chat_ref_loc(menu.chat_ref)
        if not rows:
            self.sync_menus.close(menu)
        if menu.message_id:
            try:
                await adapter.edit_menu(loc, menu.message_id, text, rows)
                return
            except Exception as exc:  # noqa: BLE001 — sent afresh below
                log.warning("channels: editing the /sync list on %s failed: %s", loc.platform, exc)
        try:
            menu.message_id = await adapter.send_menu(loc, text, rows)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: sending the /sync list on %s failed: %s", loc.platform, exc)
            self.sync_menus.close(menu)

    async def _sync_reload(self, menu: sync_menu.Menu) -> None:
        menu.items = await asyncio.to_thread(self._sync_items, menu.lang)
        if menu.step == "item" and menu.find(menu.item) is None:
            menu.step, menu.item = "list", None

    def _sync_note(self, menu: sync_menu.Menu, code: str, name: str) -> str:
        key = {"applied": "applied", "deferred": "deferred", "rejected": "rejected", "moved_on": "stale"}.get(code, code)
        return sync_menu.text(menu.lang, key if key in sync_menu.STRINGS["zh-TW"] else "not_written", name=name)

    async def _sync_press(self, msg: InboundMessage) -> None:
        from .. import sync_approval_cards

        token = sync_menu.parse_callback(msg.callback_data) or ""
        press, why = self.sync_menus.press(token, msg.location_key(), msg.sender_id)
        lang = press.menu.lang if press is not None else await self._lang()
        if press is None or not self._from_allowed_dm(msg):
            await self._reply(msg, sync_menu.text(lang, why or "expired"))
            return
        menu = press.menu
        menu.busy, menu.notes = True, []
        try:
            if press.action == "open":
                key = press.keys[0]
                shown = await asyncio.to_thread(sync_approval_cards.detail_text, *key, menu.chat_ref, lang)
                if shown is not None:
                    menu.step, menu.item = "item", key
                    await self._sync_show(menu, shown[0])
                    if shown[1] is not None and key not in menu.attached:
                        menu.attached.add(key)
                        await self.post_text_file(menu.chat_ref, *shown[1])
                    return
                menu.notes = [sync_menu.text(lang, "stale")]
            elif press.action in ("go", "no", "all_go", "all_no"):
                approve = press.action in ("go", "all_go")
                names = {i.key: i.name for i in menu.items}
                for key in press.keys:
                    code = await sync_approval_cards.decide(*key, approve)
                    note = self._sync_note(menu, code, names.get(key, key[1]))
                    if note not in menu.notes:
                        menu.notes.append(note)
            elif press.action == "all_ask":
                menu.step = "confirm_all"
            if press.action != "all_ask":
                menu.step, menu.item = "list", None
            await self._sync_reload(menu)
            await self._sync_show(menu)
        finally:
            menu.busy = False

    def _on_sync_hold(self, event: str, scope: str, item_id: str) -> None:
        """``sync_approvals`` listener (any thread): open /sync lists follow what waits."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(lambda: self._spawn(self._sync_refresh()))

    async def _sync_refresh(self) -> None:
        """An open list whose items changed (a newer version, decided elsewhere) is shown
        again, so no button stands for a version that is gone."""
        for menu in self.sync_menus.open_menus():
            if menu.busy:
                continue
            items = await asyncio.to_thread(self._sync_items, menu.lang)
            if [i.key for i in items] == [i.key for i in menu.items]:
                continue
            menu.items = items
            if menu.step == "item" and menu.find(menu.item) is not None:
                continue  # the open item is unchanged; its buttons still stand for it
            menu.step, menu.item, menu.notes = "list", None, [sync_menu.text(menu.lang, "stale")]
            await self._sync_show(menu)

    async def _list_pending_elsewhere(self, msg: InboundMessage, lang: str) -> int:
        """The global /pending's change cards (sent here again, only where their
        buttons can be pressed: a card is answered by them alone) and pairing
        requests (named; answered on their own card). How many it listed."""
        from .. import change_gate

        chat_ref = {"channel": msg.platform, "account": msg.account, "chat_id": msg.chat_id,
                    "thread_id": msg.thread_id, "lang": lang}
        adapter = self._adapters.get((msg.platform, msg.account))
        buttons = adapter is not None and adapter.capabilities.buttons
        cards = await change_gate.resend_all_to(chat_ref) if buttons else 0
        self.gate.prune()
        pairings = self.store.list_pairing(None)
        for r in pairings:
            from ..change_gate_text import clean

            await self._reply(msg, notices.text(lang, "pending_pairing",
                                                name=clean(r.sender_name) or clean(r.sender_id), platform=r.platform))
        return cards + len(pairings)

    async def _bare_refused(self, msg: InboundMessage, request: relay.RelayRequest) -> None:
        """Tell the chat that its bare "1" / "yes" did not answer ``request``, and what will."""
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None or not request.replaced or request.loc.key() != msg.location_key():
            await self._held_with_buttons(msg, request)
            return
        lang = await self._lang()
        how = "relay_press_or_code" if _relay_buttons(adapter, request, lang) else "relay_code_only"
        text = f"{notices.text(lang, how)}\n{relay.answer_hint(request, lang, example=True)}"
        try:
            await self.mirror.send(request.loc, text, reply_to=request.message_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: reply on %s failed: %s", msg.platform, exc)

    async def _held_with_buttons(self, msg: InboundMessage, request: relay.RelayRequest) -> None:
        """The warning carries the prompt's options and buttons, and quotes the prompt
        message, so a chat that scrolled past the prompt can answer from here."""
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None:
            return
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        lang = await self._lang()
        if request.loc.key() != loc.key():
            # Prompted in another chat: an answer from here is refused, and its message is not here.
            await self._reply(msg, notices.text(lang, "held_by_prompt", how=relay.answer_hint(request, lang, example=True)))
            return
        text = notices.text(lang, "held_by_prompt", how="\n" + relay.held_text(request, lang, example=True))
        buttons = _relay_buttons(adapter, request, lang)
        try:
            ids = await self.mirror.send(loc, text, buttons=buttons or None, reply_to=request.message_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: reply on %s failed: %s", msg.platform, exc)
            return
        if ids:
            # Settled with the prompt; a chunked warning keeps only its last chunk.
            request.held.append((ids[-1], text if len(ids) == 1 else ""))

    async def _handle_relay_answer(self, msg: InboundMessage, answer: relay.RelayAnswer) -> None:
        request = self.relay.get(answer.request_id)
        lang = await self._lang()
        # The very chat (bot, chat and topic) the prompt went to: another bot in the
        # same group, or another topic, is not the one the pane asked.
        if request is None:
            await self._expired_answer(msg, answer.request_id)
            return
        if request.loc.key() != msg.location_key():
            await self._reply(msg, notices.text(lang, "relay_expired"))
            return
        if answer.choice in ("more", "back"):
            await self._relay_swap(msg, request, more=answer.choice == "more")
            return
        if answer.choice.startswith("t"):
            await self._relay_toggle(msg, request, int(answer.choice[1:]))
            return
        if answer.choice == "s":
            answer = dataclasses.replace(answer, choice=relay.ticked_choice(request))
            if not answer.choice:
                await self._reply(msg, notices.text(lang, "relay_none_ticked"))
                return
        if relay.presses_paid(request, answer.choice):
            await self._reply(msg, f"⚠️ {relay.text(lang, 'paid_option')}")
            return
        if self._kind_at(request.loc) != "direct" and request.loc.platform in USER_PLATFORMS:
            # What a group chat may not allow (Guard's refusal, or a choice that allows it
            # for good) is confirmed in the private chat of whoever asked to, before the
            # row-by-row checks below: the private chat makes its own.
            asked = relay.answer_payload(request, answer.choice, answer.text)
            if asked is not None and not relay.is_deny(request, asked) and (
                    relay.presses_permanent(request, answer.choice)
                    or self._guard_vetoes(request, typed=str(asked.get("text") or ""))):
                await self._confirm_in_dm(msg, request, lang)
                return
        # A "don't ask again" row is the user's to press, as at the computer: in their
        # private chat only.
        direct = self._direct_answer(msg, request)
        # A private chat's allowlisted sender may allow it at any level (the card warned),
        # short of a block rule the user set. The text typed into a free-text row goes
        # into the pane too: Guard screens it with the box.
        screened: dict[str, Any] = {}

        def vetoes(typed: str) -> bool:
            screened["decision"] = self._screen(request, direct=direct, typed=typed)
            return screened["decision"].action != "allow"

        payload, refused = relay.decide_answer(
            request, answer.choice, answer.text, direct=direct, plugin_blocked=_plugin_cannot_approve(request),
            vetoes=vetoes)
        if refused == "permanent":
            await self._reply(msg, notices.text(lang, "relay_permanent"))
            return
        if refused == "invalid":
            await self._reply(msg, f"⚠️ {relay.answer_hint(request, lang)}" if request.kind == "permission"
                              else relay.invalid_reply(request, lang))
            return
        if refused == "plugin":
            await self._reply(msg, notices.text(lang, "relay_plugin_no_allow"))
            return
        if refused == "guard":
            # Short of a block rule the user set, which the private chat is told about.
            rule = _block_rule(screened["decision"]) if direct else ""
            await self._reply(msg, notices.text(lang, "relay_dm_user_deny", rule=rule) if rule
                              else notices.text(lang, "relay_needs_local"))
            return
        # Bind the answer to the prompt it was requested for: the screen may
        # have moved on to a different prompt since the chat saw it.
        try:
            info = await self._seams.awaiting_info(request.pane_id)
        except Exception:  # noqa: BLE001
            info = {}
        if not (relay.same_run(request, info) and relay.same_question(info, request)):
            await self._relay_prompt_changed(msg, request)
            return
        expected = relay.expected_screen(request)
        try:
            result = await self._seams.answer(request.pane_id, payload, expected)
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": str(exc)}
        if result.get("error_code") == "prompt-changed":
            await self._relay_prompt_changed(msg, request)
            return
        if result.get("error_code") == "draft-present":
            # Nothing was typed: the pane went back to the menu, the draft left as it was.
            await self._reply(msg, notices.text(lang, "relay_draft_present", id=request.id))
            return
        if result.get("error_code") == "other-alone":
            # Nothing was pressed: the prompt stays answerable with "Other" alone.
            await self._reply(msg, notices.text(lang, "relay_other_alone"))
            return
        if result.get("error_code") == "computer-only":
            # Nothing was pressed: the folder it would trust, or its cursor, cannot be read.
            from .. import change_gate_text

            await self._reply(msg, f"⚠️ {change_gate_text.s('window_notice_body', lang)}")
            return
        if result.get("ok"):
            self.relay.take(request.id)  # used up only once the keys went in
            self._spawn(self._settle_prompt(request, "relay_answered_in_chat", payload))
            answered = {request.id}
            for other in self.relay.for_pane(request.pane_id):
                # The same prompt's card in another chat (group or private): the first answer counts.
                answered.add(other.id)
                self.relay.take(other.id)
                self._spawn(self._settle_prompt(other, "relay_answered_in_chat", payload))
            shown = self._awaiting_shown.get(request.pane_id)
            if shown is not None and shown.request_id in answered:
                shown.request_id = ""  # answered: only a different prompt is relayed next
                shown.card = None
                shown.answered_at = self._clock()
            self._awaiting_answered.add(request.pane_id)
            route = self.mirror.route(request.pane_id)
            self._spawn(self._follow_up(request.pane_id, request.loc, route.child if route else ""))
            await self._reply(msg, notices.text(lang, "answer_sent", answer=relay.describe_answer(payload, lang, request.options)))
        else:
            await self._reply(msg, notices.text(lang, "answer_failed", error=result.get("error") or "not sent"))

    async def _confirm_in_dm(self, msg: InboundMessage, request: relay.RelayRequest, lang: str) -> None:
        """A group chat may not allow ``request``: send its card to the private chat of
        the one who asked to (allowlisted, on a bot whose buttons can be pressed; the
        caller keeps to platforms whose private chat counts as the user's, ``user_chat``), where
        their answer counts. The group hears where it went, or what to do first; the
        group's card stays answerable either way."""
        adapter = self._adapters.get((msg.platform, msg.account))
        if not msg.sender_id or not self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
            await self._reply(msg, notices.text(lang, "relay_dm_not_allowed"))
            return
        if adapter is None or not adapter.capabilities.buttons:
            await self._reply(msg, notices.text(lang, "relay_dm_no_buttons"))
            return
        chats = self.store.chats(msg.platform, _bot_key(adapter))
        chat = next((c for c in chats if _direct_sender(msg.platform, c) == msg.sender_id), None)
        if chat is None:
            # Not yet written to in private (or, on Discord and Slack, not since senders
            # were kept): the card stays answerable for when they have.
            await self._reply(msg, notices.text(lang, "relay_dm_first"))
            return
        dm = Location(msg.platform, msg.account, str(chat["chat_id"]), "", str(chat.get("title") or ""))
        for old in self.relay.for_pane(request.pane_id):
            if old.loc.key() == dm.key():  # asked again: one card in the private chat
                self.relay.take(old.id)
                self._spawn(self._settle_prompt(old, "relay_superseded"))
        card = self.relay.create(request.pane_id, request.kind, request.options, dm, prompt=request.prompt,
                                 agent_key=request.agent_key, multi=request.multi)
        card.command, card.cut, card.scopes, card.direct = request.command, request.cut, list(request.scopes), True
        card.run = request.run
        card.reissued = True  # a "yes" already on its way in this chat is not for this one
        card.needs_id = request.needs_id
        card.replaced = request.replaced
        decision = self._grade(card)
        self._describe(card, decision, lang)
        if decision is not None and decision.action != "allow":
            self.relay.take(card.id)
            rule = _block_rule(decision)
            if not rule:
                await self._reply(msg, notices.text(lang, "relay_needs_local"))
                return
            text, buttons = notices.text(lang, "relay_dm_user_deny", rule=rule), None
        else:
            # A group is remembered by its id; the name the user gave it is its binding's.
            group = next((b.location().title for b in self.store.bindings()
                          if b.location().key() == request.loc.key() and b.location().title), "")
            pane = next((str(p.get("name") or "") for p in self._seams.pane_directory()
                         if str(p.get("pane_id") or "") == request.pane_id), "")
            head = notices.text(lang, "relay_from_group", group=group or request.loc.title or request.loc.chat_id,
                                pane=pane or request.pane_id)
            text = head + "\n" + relay.prompt_text(card, card.command or card.prompt, lang, bold=_bold(dm))
            buttons = _relay_buttons(adapter, card, lang)
        try:
            ids = await self.mirror.send(dm, text, owner=request.pane_id, buttons=buttons or None)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: relay card to %s failed: %s", dm.key(), exc)
            self.relay.take(card.id)
            await self._reply(msg, notices.text(lang, "relay_dm_send_failed"))
            return
        if ids and buttons:
            self._card_sent(card, ids, text)
        await self._reply(msg, notices.text(lang, "relay_sent_to_dm"))

    async def _relay_clear_draft(self, msg: InboundMessage, request_id: str) -> None:
        """``/cancel <id>``: clear what was left typed behind the prompt's free-text
        row in the pane, so the chat's answer is not mixed with it."""
        request = self.relay.get(request_id)
        lang = await self._lang()
        if request is None or request.loc.key() != msg.location_key():
            await self._reply(msg, notices.text(lang, "relay_expired"))
            return
        free = relay._free_text_option(request)
        if not free:
            await self._reply(msg, relay.invalid_reply(request, lang))
            return
        try:
            info = await self._seams.awaiting_info(request.pane_id)
        except Exception:  # noqa: BLE001
            info = {}
        if not (relay.same_run(request, info) and relay.same_prompt(str(info.get("prompt") or ""), request.prompt)
                and relay.same_options([str(o) for o in info.get("options") or []], request.options)):
            await self._relay_prompt_changed(msg, request)
            return
        try:
            result = await self._seams.answer(request.pane_id, {"kind": "clear-draft", "option": free},
                                              relay.expected_screen(request))
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": str(exc)}
        if result.get("error_code") == "prompt-changed":
            await self._relay_prompt_changed(msg, request)
        elif result.get("ok"):
            await self._reply(msg, notices.text(lang, "relay_draft_cleared"))
        elif result.get("error_code") == "draft-present":
            await self._reply(msg, notices.text(lang, "relay_draft_not_cleared"))
        else:
            await self._reply(msg, notices.text(lang, "answer_failed", error=result.get("error") or "not sent"))

    async def _relay_swap(self, msg: InboundMessage, request: relay.RelayRequest, *, more: bool) -> None:
        """更多選項 / 返回 on a permission card: its buttons become its permanent-allow
        rows and 返回, or the card's own again, in place. Nothing reaches the pane."""
        adapter = self._adapters.get((request.loc.platform, request.loc.account))
        lang = await self._lang()
        rows = relay.more_buttons(request, lang)
        if not hasattr(adapter, "edit_buttons") or not rows:
            await self._reply(msg, f"⚠️ {relay.answer_hint(request, lang)}")
            return
        buttons = rows if more else _relay_buttons(adapter, request, lang) or []
        for message_id in [request.message_id, *(mid for mid, _ in request.held)]:
            if not message_id:
                continue
            try:
                await adapter.edit_buttons(request.loc, message_id, buttons)
            except Exception as exc:  # noqa: BLE001
                log.warning("channels: swapping relay buttons in %s failed: %s", request.loc.key(), exc)

    async def _relay_toggle(self, msg: InboundMessage, request: relay.RelayRequest, n: int) -> None:
        """A box button: tick or untick it and redraw the request's buttons. Nothing
        reaches the pane until 送出."""
        adapter = self._adapters.get((request.loc.platform, request.loc.account))
        lang = await self._lang()
        if not hasattr(adapter, "edit_buttons") or not relay.toggle(request, n):
            await self._reply(msg, relay.invalid_reply(request, lang))
            return
        buttons = relay.toggle_buttons(request, lang)
        for message_id in [request.message_id, *(mid for mid, _ in request.held)]:
            if not message_id:
                continue
            try:
                await adapter.edit_buttons(request.loc, message_id, buttons)
            except Exception as exc:  # noqa: BLE001
                log.warning("channels: redrawing relay buttons in %s failed: %s", request.loc.key(), exc)

    async def _relay_prompt_changed(self, msg: InboundMessage, request: relay.RelayRequest) -> None:
        """The screen moved on: this id is stale, and the pane's prompt as it is now is
        relayed again at once for the chat to pick from."""
        self.relay.take(request.id)
        self._spawn(self._settle_prompt(request, "relay_superseded"))
        for other in self.relay.for_pane(request.pane_id):
            if (other.prompt, other.command, other.options) == (request.prompt, request.command, request.options):
                self.relay.take(other.id)  # the same prompt's card in another chat is as stale
                self._spawn(self._settle_prompt(other, "relay_superseded"))
        shown = self._awaiting_shown.get(request.pane_id)
        if not (shown and shown.request_id != request.id and self.relay.get(shown.request_id)):
            # A probe that already relayed the new prompt keeps it: relaying it
            # again would expire the id the chat was just shown.
            self._awaiting_unmark(request.pane_id)
        route = self.mirror.route(request.pane_id)
        self._spawn(self._follow_up(request.pane_id, request.loc, route.child if route else ""))
        await self._reply(msg, notices.text(await self._lang(), "relay_prompt_changed"))
        await self._ask_again(msg, request.pane_id, follows=True)

    def _direct_answer(self, msg: InboundMessage, request: relay.RelayRequest) -> bool:
        """The answer comes from the user in person (counts_as_user) in the
        private chat the request went to: the user's own answer, which the chat
        relay lets through where a group chat's would need the computer. A
        platform whose sender can be forged (iMessage takes SMS) never counts."""
        return request.direct and self.counts_as_user(msg)

    def _guard_vetoes(self, request: relay.RelayRequest, *, record: bool = True, direct: bool = False,
                      typed: str = "") -> bool:
        """Navide Guard on a remote approval. In a group chat high/critical (or
        unscreenable) prompts need someone at the computer; in a private chat
        (``direct``) Guard only grades it for the card. Deterministic, never an
        LLM. ``record=False`` only previews it, for the buttons a prompt offers."""
        return self._screen(request, record=record, direct=direct, typed=typed).action != "allow"

    def _screen(self, request: relay.RelayRequest, *, record: bool = True, direct: bool = False,
                typed: str = "") -> Any:
        try:
            workspace = self._seams.pane_workspace(request.pane_id)
        except Exception:  # noqa: BLE001
            workspace = ""
        return relay.screen_request(request, workspace, record=record, direct=direct, typed=typed)

    async def _link_chat(self, msg: InboundMessage, code: str, target: str = "") -> None:
        """An invite code arrived. An allowed sender's chat is linked now; anyone else gets
        the pairing request a stranger's DM gets, and the link completes when the user
        approves it (``pairing_approve``). The code never admits anyone by itself."""
        # The invite is already spent, so every way out must reach the waiting UI.
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None:
            await self._link_failed(msg.platform, code, f"{msg.platform} is not connected")
            return
        if not msg.sender_id or is_shared_sender(msg.platform, msg.sender_id):
            await self._reply(msg, notices.text(await self._lang(), "link_failed"))
            await self._link_failed(msg.platform, code, "the sender cannot be identified")
            return
        if target == "direct" and not msg.is_direct and msg.platform in DM_ONLY_LINK_PLATFORMS:
            await self._reply(msg, notices.text(await self._lang(), "link_dm_only"))
            await self._link_failed(msg.platform, code, "a direct-message code was sent in a group")
            return
        if self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
            await self._complete_link(adapter, msg, code)
            return
        try:
            outcome = self.gate.request_pairing(msg.platform, msg.sender_id, msg.sender_name, msg.chat_id,
                                                msg.account, msg.sender_username, msg.sender_display)
        except Exception as exc:  # noqa: BLE001 — reported to the sender and the UI below
            log.warning("channels: pairing request for linked sender on %s failed: %s", msg.platform, exc)
            await self._reply(msg, notices.text(await self._lang(), "link_failed"))
            await self._link_failed(msg.platform, code, str(exc))
            return
        if outcome.request is None:
            await self._reply(msg, notices.text(await self._lang(), "link_failed"))
            await self._link_failed(msg.platform, code, "too many pairing requests are waiting for approval")
            return
        live = {(r.platform, r.code) for r in self.store.list_pairing(None)}
        self._pending_links = {k: v for k, v in self._pending_links.items() if k in live}
        pairing_code = outcome.request.code
        self._pending_links[(msg.platform, pairing_code)] = (code, msg)
        await self._reply(msg, notices.text(await self._lang(), "link_pending", code=f"{pairing_code[:4]}-{pairing_code[4:]}"))
        if outcome.created:
            await self._seams.broadcast("channels.pairing_request", {
                "platform": msg.platform, "account": msg.account, "code": pairing_code,
                "sender_name": msg.sender_name,
            })
            await self._pairing_card(outcome.request)
        await self._changed()

    async def _complete_link(self, adapter: ChannelAdapter, msg: InboundMessage, code: str) -> None:
        """Remember an allowed sender's chat from invite ``code``, confirm it there and tell the UI."""
        kind = "direct" if msg.is_direct else "group"
        title = msg.sender_name
        if not msg.is_direct:
            known = getattr(adapter, "known_locations", None)
            titles = {str(c.get("chat_id")): c.get("title") for c in known()} if callable(known) else {}
            title = str(titles.get(msg.chat_id) or msg.chat_id)
        try:
            await run_in_db_thread(self.store.remember_chat, msg.platform, _bot_key(adapter), msg.chat_id, title, kind,
                                     bool(msg.thread_id), int(time.time()))
        except Exception as exc:  # noqa: BLE001 — the sender is linked; only the picker list misses it
            log.warning("channels: remembering linked chat %s failed: %s", msg.chat_id, exc)
        # Not _reply: it cannot tell a failed send from one that returned no id.
        confirmed = True
        try:
            await adapter.send_text(Location(msg.platform, msg.account, msg.chat_id, msg.thread_id),
                                    notices.text(await self._lang(), "linked"))
        except Exception as exc:  # noqa: BLE001 — the link stands; the UI says the bot stayed silent
            log.warning("channels: link confirmation on %s failed: %s", msg.platform, exc)
            confirmed = False
        await self._changed()
        await self._seams.broadcast("channels.linked", {
            "platform": msg.platform, "code": code, "chat_id": msg.chat_id, "title": title, "kind": kind,
            "confirmed": confirmed,
        })

    async def _pairing_card(self, req: PairingRequest) -> None:
        """Ask the user about a new pairing request on a card they press."""
        try:
            await self._seams.pairing_card({"platform": req.platform, "account": req.account, "code": req.code,
                                            "label": self.gate.label(req), "chat_id": req.chat_id})
        except Exception as exc:  # noqa: BLE001 — the request still waits in Settings
            log.warning("channels: pairing card for %s failed: %s", req.platform, exc)

    async def _link_failed(self, platform: str, code: str, error: str) -> None:
        await self._seams.broadcast("channels.link_failed", {"platform": platform, "code": code, "error": error})

    async def _pairing_reply(self, msg: InboundMessage) -> None:
        outcome = self.gate.request_pairing(msg.platform, msg.sender_id, msg.sender_name, msg.chat_id, msg.account,
                                            msg.sender_username, msg.sender_display)
        if outcome.full or outcome.request is None:
            return
        code = outcome.request.code
        await self._reply(msg, notices.text(await self._lang(), "pairing_needed", code=f"{code[:4]}-{code[4:]}"))
        if outcome.created:
            await self._seams.broadcast("channels.pairing_request", {
                "platform": msg.platform, "account": msg.account, "code": code, "sender_name": msg.sender_name,
            })
            await self._pairing_card(outcome.request)
            await self._changed()

    async def _interrupt(self, msg: InboundMessage, pane_id: str, ok_text: str = "",
                         buttons: list[tuple[str, str]] | None = None) -> None:
        try:
            result = await self._seams.interrupt(pane_id)
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": str(exc)}
        lang = await self._lang()
        if result.get("ok") and result.get("sent", True):
            waiting = len(self._joining(msg)) + len(self._queued_from(msg))
            queued = notices.text(lang, "interrupted_queued", n=waiting) if waiting else ""
            await self._reply(msg, (ok_text or notices.text(lang, "interrupted")) + queued, buttons=buttons)
        else:
            await self._reply(msg, notices.text(lang, "interrupt_failed", error=result.get("error") or "not sent"))

    def _joining(self, msg: InboundMessage) -> list[tuple[str, str]]:
        """Debounce buffers of this chat: lines not handed to any pane yet."""
        return [key for key in self._debounce if key[0] == msg.location_key()]

    def _queued_from(self, msg: InboundMessage) -> list[str]:
        """This chat's own messages still queued in a pane, whichever pane they went to."""
        loc = msg.location_key()
        return [key for keys in self._queued.values() for key in keys if self._queued_loc.get(key) == loc]

    async def _resume(self, msg: InboundMessage, pane_id: str) -> None:
        """``/resume`` or the stop reply's button: let a stopped pane take messages again."""
        if self._seams.pane_state(pane_id).get("display_status") != "stopped":
            await self._reply(msg, notices.text(await self._lang(), "not_stopped"))
            return
        result = await self._seams.resume(pane_id)
        lang = await self._lang()
        await self._reply(msg, notices.text(lang, "resumed") if result.get("ok")
                          else notices.text(lang, "resume_failed", error=result.get("error") or "unknown"))

    async def _switch_and_send(self, msg: InboundMessage, pane_id: str) -> None:
        """The queue-full notice's switch button: move the pane to the account the quota
        failover ranks first, through the same switch /account makes (same window checks,
        same audit), so the pane's queued messages go out on that account."""
        lang = await self._lang()
        info = await self._seams.account_menu(pane_id)
        status = str(info.get("status") or "")
        if status == "unsupported":
            agent = self._cli_label(str(info.get("agentKey") or self._seams.pane_agent(pane_id) or "?"))
            await self._reply(msg, account_menu.text(lang, "unsupported", agent=agent))
            return
        if status == "loading":
            # The window has not read its account list yet (just after a restart):
            # an empty list then is not "only one account".
            await self._reply(msg, account_menu.text(lang, "loading",
                                                     agent=self._cli_label(str(info.get("agentKey") or ""))))
            return
        if status != "ok":
            await self._reply(msg, account_menu.text(lang, "no_window"))
            return
        rows = [account_menu.AccountRow.from_window(r) for r in info.get("rows") or [] if isinstance(r, dict)]
        if len(rows) < 2:
            await self._reply(msg, account_menu.text(lang, "no_accounts",
                                                     agent=self._cli_label(str(info.get("agentKey") or ""))))
            return
        fixed = info.get("fixedCount")
        menu = self.accounts.create(
            location_key=msg.location_key(), sender_id=msg.sender_id, lang=lang,
            agent_key=str(info.get("agentKey") or ""), active_id=str(info.get("activeId") or account_menu.DEFAULT_ID),
            rows=rows, fixed_count=fixed if isinstance(fixed, int) and not isinstance(fixed, bool) else 0,
        )
        menu.agent_label = self._cli_label(menu.agent_key)
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        if self._kind_at(loc) != "direct":
            # As /account: a group chat sees the accounts, never switches them.
            self.accounts.close(menu)
            await self._reply(msg, redact.redact_outgoing(self.accounts.body(menu, group=True, cmd=_typed_command(account_menu.OPEN_CALLBACK, msg.platform))))
            return
        try:
            ranked = await self._seams.failover_candidates(menu.agent_key)
        except Exception as exc:  # noqa: BLE001 — answered as nobody eligible
            log.info("channels: ranking accounts for %s failed: %s", pane_id, exc)
            ranked = []
        offered = {r.id for r in rows}
        target = next((str(c.get("slotId")) for c in ranked
                       if c.get("excluded") is None and str(c.get("slotId")) in offered
                       and str(c.get("slotId")) != menu.active_id), "")
        if not target:
            self.accounts.close(menu)
            excluded = {str(c.get("slotId")): c.get("excluded") for c in ranked}
            others = [r.id for r in rows if r.id != menu.active_id]
            if others and all(excluded.get(i) == "exhausted" for i in others):
                # Every other account is spent: say how many, not just "none".
                await self._reply(msg, notices.text(lang, "switch_others_exhausted", n=len(others)))
                return
            await self._reply(msg, notices.text(lang, "switch_no_headroom"))
            return
        await self._account_switch(msg, pane_id, menu, target)
        if self._seams.pane_state(pane_id).get("display_status") == "stopped":
            # A stopped pane would go on holding what is queued on the new account too.
            await self._seams.resume(pane_id)

    async def _cancel_queued(self, msg: InboundMessage) -> None:
        """``/cancel``: withdraw what this chat sent that has not gone into a pane yet."""
        withdrawn = 0
        here = msg.location_key()
        for pane_id, kept in list(self._prompt_held.items()):
            mine = [k for k in kept if k[1].location_key() == here]
            if mine:
                withdrawn += len(mine)
                self._prompt_held[pane_id] = [k for k in kept if k not in mine]
        for key in self._joining(msg):
            buf = self._debounce.pop(key)
            if buf.task is not None:
                buf.task.cancel()
            withdrawn += len(buf.texts)
        late = unsure = 0
        for msg_key in self._queued_from(msg):
            try:
                status = await self._seams.cancel(msg_key)
            except Exception as exc:  # noqa: BLE001
                log.warning("channels: withdrawing %s failed: %s", msg_key, exc)
                status = "unknown"
            if status == "cancelled":
                withdrawn += 1
            elif status in ("delivered", "failed"):
                late += 1
            else:
                unsure += 1
        lang = await self._lang()
        if not (withdrawn or late or unsure):
            await self._reply(msg, notices.text(lang, "cancel_none"))
            return
        text = notices.text(lang, "cancelled", n=withdrawn)
        if late:
            text += notices.text(lang, "cancel_late", n=late)
        if unsure:
            text += notices.text(lang, "cancel_unsure", n=unsure)
        await self._reply(msg, text)

    async def _fetch_attachments(self, msg: InboundMessage, pane_id: str) -> list[str]:
        """Download ``msg``'s files into the media folder; one ``[附件]`` line each.

        Only an allowed sender's files are fetched (a stranger never reaches delivery, and
        this checks again). A refused or failed file is reported to the chat and skipped;
        the pane is told of a failed one too, when something else goes to it.
        """
        if not msg.attachments:
            return []
        adapter = self._adapters.get((msg.platform, msg.account))
        lang = await self._lang()
        if adapter is None or not callable(getattr(adapter, "download", None)):
            await self._reply(msg, media.text(lang, "unsupported"))
            return []
        if not self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
            return []
        # A large file can take minutes to fetch: keep the chat's typing indicator up meanwhile.
        pulse = (asyncio.ensure_future(self._typing_pulse(adapter, Location(
                     msg.platform, msg.account, msg.chat_id, msg.thread_id)))
                 if adapter.capabilities.typing else None)
        try:
            return await self._download_attachments(msg, pane_id, adapter, lang)
        finally:
            if pulse is not None:
                pulse.cancel()

    @staticmethod
    async def _typing_pulse(adapter: Any, loc: Location) -> None:
        while True:
            with contextlib.suppress(Exception):
                await adapter.send_typing(loc)
            await asyncio.sleep(TYPING_EVERY_S)

    async def _download_attachments(self, msg: InboundMessage, pane_id: str, adapter: Any,
                                    lang: str) -> list[str]:
        root = self._seams.media_root()
        await self._prune_media(root)
        limit = media.human_size(media.INBOUND_MAX_BYTES)
        lines: list[str] = []
        received = False

        async def failed(exc: Exception) -> None:
            # The kind of error only: its text may hold a URL with the bot's token in it.
            log.warning("channels: %s -> pane %s: a file was not received: %s", _loc_log(msg), pane_id,
                        getattr(exc, "kind", type(exc).__name__))
            lines.append(media.missed_line(att.kind, name))
            # Its own sentence: only what broke off may arrive when the user sends it again.
            key = "download_broke_off" if getattr(exc, "again", False) else "download_failed"
            await self._reply(msg, media.text(lang, key, name=name, error=_failure_text(exc)))

        for att in msg.attachments:
            name = media.safe_name(att.name, att.kind, att.mime)
            if att.size is not None and att.size > media.INBOUND_MAX_BYTES:
                await self._reply(msg, media.text(lang, "too_large", name=name, limit=limit))
                continue
            try:
                dest = await asyncio.to_thread(media.new_inbound_path, root, pane_id, name)
            except OSError as exc:  # the folder cannot be made: report it, the text still goes
                await failed(exc)
                continue
            try:
                size = await adapter.download(att, dest, media.INBOUND_MAX_BYTES)
            except MediaTooLarge:
                dest.unlink(missing_ok=True)
                await self._reply(msg, media.text(lang, "too_large", name=name, limit=limit))
                continue
            except Exception as exc:  # noqa: BLE001 — reported to the chat, the text still goes
                dest.unlink(missing_ok=True)
                await failed(exc)
                continue
            received = True
            lines.append(media.attachment_line(att.kind, name, size, dest))
        # Only files that failed and no words: the chat knows, and there is nothing to work on.
        return lines if received or msg.text else []

    async def _prune_media(self, root: Path) -> None:
        now = time.monotonic()
        if self._media_pruned_at is not None and now - self._media_pruned_at < media.PRUNE_EVERY_S:
            return
        self._media_pruned_at = now
        try:
            await asyncio.to_thread(media.prune, root)
        except Exception as exc:  # noqa: BLE001 — a failed sweep must not drop the message
            log.warning("channels: pruning %s failed: %s", root, exc)

    async def _send_attachments(self, pending: _Pending, paths: list[str]) -> None:
        """Send the files a reply named on ``---ATTACH---`` lines, each checked by
        ``media.resolve_outbound``. Each goes with a report card; an HTML
        file goes as an A4 PDF, or as itself with the card saying why it is not one."""
        loc = pending.loc
        adapter = self._adapters.get((loc.platform, loc.account))
        lang = await self._lang()

        async def note(text: str) -> None:
            with contextlib.suppress(Exception):
                await self.mirror.send(loc, text)

        if adapter is None or not callable(getattr(adapter, "send_file", None)):
            # iMessage gives no delivery receipt for a file, so it sends none; say so by name.
            await note(media.text(lang, "imessage_no_files" if loc.platform == "imessage" else "unsupported"))
            return
        # Where a pane's files usually come from; anything else is sent and logged.
        usual = [self._seams.pane_workspace(pending.owner), media.pane_dir(self._seams.media_root(), pending.owner)
                 ] if pending.owner else []
        limit = int(getattr(adapter, "upload_max_bytes", 0) or 0)
        budget_end = self._clock() + pdf.REPLY_BUDGET_S
        for raw in paths[: media.MAX_ATTACHMENTS_PER_REPLY]:
            spec = report.parse_attach(raw)
            # Only the file name ever goes back to the chat, never the folders above it.
            name = media.safe_name(Path(spec.path).name)
            try:
                opened, reason = await asyncio.to_thread(media.open_outbound, spec.path)
            except Exception as exc:  # noqa: BLE001 — refuse this one, keep sending the rest
                log.warning("channels: opening an attachment for %s failed: %s", loc.key(), exc)
                opened, reason = None, "changed"
            if opened is None:
                rule = await asyncio.to_thread(media.denied_rule, spec.path) if reason == "denied_name" else ""
                await note(media.text(lang, "refused", name=name, reason=media.text(lang, f"reason.{reason}", rule=rule)))
                continue
            unusual = [why for why, flag in (("a hidden path", opened.hidden), (
                "outside the pane's workspace", not media.is_inside(opened.path, usual))) if flag]
            if unusual:
                # Sent, not refused: the pane decides. The log keeps a record of it.
                log.info("channels: sending %s (%s) to %s", opened.path, ", ".join(unusual), loc.key())
            try:
                ids, title = await self._send_one(adapter, loc, opened, spec, lang, limit, budget_end, note)
            except Exception as exc:  # noqa: BLE001
                await note(media.text(lang, "send_failed", name=name, error=redact.refusal(exc)))
                continue
            finally:
                opened.fh.close()
            if ids and pending.owner:
                self.mirror.owners.remember(loc.key(), ids, pending.owner)
            # A reply to the card tells the pane which report it is about.
            self.mirror.reports.remember(loc, ids, title, spec.path)
        if len(paths) > media.MAX_ATTACHMENTS_PER_REPLY:
            await note(media.text(lang, "too_many", max=media.MAX_ATTACHMENTS_PER_REPLY))

    async def _send_one(self, adapter: Any, loc: Location, opened: media.Outbound, spec: report.AttachSpec,
                        lang: str, limit: int, budget_end: float,
                        note: Callable[[str], Awaitable[None]]) -> tuple[list[str], str]:
        """Send one checked file with its card: (message ids, card title); no ids when it
        was refused (the chat was told)."""
        path = opened.path
        name = media.safe_name(path.name)
        kind = path.suffix.lstrip(".").lower()
        if kind in ("html", "htm"):
            data = await asyncio.to_thread(opened.fh.read)
            card = report.card_for(spec, path.name, data[: report.HEAD_BYTES].decode("utf-8", "replace"))
            remaining = budget_end - self._clock()
            if remaining <= 0:
                failure = "budget"
            else:
                send_photo = getattr(adapter, "send_photo", None)
                async with pdf.converted(data, self._seams.pdf_root(), self._seams.render_pdf,
                                         min(pdf.TIMEOUT_S, remaining),
                                         preview=callable(send_photo)) as result:
                    failure = result.failure
                    if result.path is not None and limit and result.size > limit:
                        failure = "too_large"
                    elif result.path is not None:
                        fd = os.open(result.path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
                        with os.fdopen(fd, "rb") as fh:
                            # The adapter reads the PDF before the context removes it.
                            ids = await adapter.send_file(loc, fh, f"{path.stem}.pdf", caption=self._caption_for(
                                loc, report.caption(card.sent_as("pdf", result.size, result.pages), lang)))
                        if result.preview is not None and callable(send_photo):
                            ids = ids + await self._send_preview(send_photo, loc, result.preview, path.stem)
                        return ids, card.title
            opened.fh.seek(0)
            card = card.sent_as(kind, opened.size, failure=failure)
        else:
            card = report.card_for(spec, path.name, "").sent_as(kind, opened.size)
        if limit and opened.size > limit:
            await note(media.text(lang, "too_large_out", name=name, size=media.human_size(opened.size),
                                  limit=media.human_size(limit)))
            return [], card.title
        # The adapter reads the file already open: a swap after the check cannot change it.
        return await adapter.send_file(loc, opened.fh, path.name,
                                       caption=self._caption_for(loc, report.caption(card, lang))), card.title

    async def _send_preview(self, send_photo: Callable[..., Awaitable[list[str]]], loc: Location,
                            preview: Path, stem: str) -> list[str]:
        """Post the report's first figure as an inline image after its PDF; the PDF
        already went, so a failure here is only logged."""
        try:
            fd = os.open(preview, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
            with os.fdopen(fd, "rb") as fh:
                return await send_photo(loc, fh, f"{stem}.png")
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: sending a report preview to %s failed: %s", loc.key(), redact.redact_always(str(exc)))
            return []

    def _hold_for_window(self, msg: InboundMessage, binding: Binding, pane_id: str) -> bool:
        """The pane is still there but its window disconnected (it may be reconnecting): keep
        the message, in order, and send it in once the window is back. True when held."""
        if msg.message_id in self._offline_retried \
                or len(self._offline_held.get(pane_id, [])) >= OFFLINE_HOLD_MAX:
            return False
        if not self._offline_held.get(pane_id):
            current = self._seams.resolve_pane(pane_id)
            if not current or self._seams.pane_live(current):
                return False
        # else: messages are already waiting for this pane; this one goes in after them.
        self._park(msg)  # its channel_inbound row stays: a restart replays it
        held = self._offline_held.setdefault(pane_id, [])
        held.append((msg, binding, self._clock()))
        if len(held) == 1:
            self._spawn(self._deliver_when_back(pane_id))
        log.info("channels: %s -> pane %s: window offline; held until it reconnects", _loc_log(msg), pane_id)
        return True

    async def _deliver_when_back(self, pane_id: str) -> None:
        back = ""
        for _ in range(math.ceil(OFFLINE_HOLD_S / OFFLINE_POLL_S)):
            await asyncio.sleep(OFFLINE_POLL_S)
            current = self._seams.resolve_pane(pane_id)
            if not current:
                break  # forgotten: the window did not come back within its grace
            if self._seams.pane_live(current):
                back = current
                break
        # One at a time from the front, removed only once sent: while one is going in, the list
        # is not empty, so a message arriving meanwhile lines up behind it (_deliver).
        while self._offline_held.get(pane_id):
            msg, binding, _held_at = self._offline_held[pane_id][0]
            try:
                if back:
                    self._offline_retried.add(msg.message_id)
                    await self._settle(msg, lambda m=msg, b=binding: self._deliver(m, b, back, fresh=False))
                else:
                    log.warning("channels: %s -> pane %s: window did not come back; the chat is told",
                                _loc_log(msg), pane_id)
                    await self._reply(msg, notices.text(await self._lang(), "deliver_offline"))
                    await self._finish_inbound(msg.inbound_ids)
            except Exception:  # noqa: BLE001 — one failure must not strand the ones behind it
                log.exception("channels: %s -> pane %s: sending a held message failed", _loc_log(msg), pane_id)
            finally:
                self._offline_retried.discard(msg.message_id)
                self._offline_held[pane_id].pop(0)
        self._offline_held.pop(pane_id, None)

    def _quote_trusted(self, msg: InboundMessage) -> bool:
        """The replied-to message may be quoted into the pane (see ``_with_reply_quote``)."""
        author = msg.reply_to_sender_id
        return msg.reply_to_self or (bool(author) and (
            author == msg.sender_id or self.gate.is_allowed(msg.platform, author, msg.account)))

    def counts_as_user(self, msg: InboundMessage) -> bool:
        """Whether ``msg`` is the user speaking in person, so what it asks of a
        pane is the user's own instruction (user_commands receipts).

        The one place that decides it. Today: a direct message on Telegram,
        Discord or Slack from a sender on that bot's allowlist; group chats
        never count.
        """
        return (user_chat(msg.platform, msg.is_direct) and bool(msg.sender_id)
                and self.gate.is_allowed(msg.platform, msg.sender_id, msg.account))

    async def _deliver(self, msg: InboundMessage, binding: Binding, pane_id: str, *,
                       held_since: float | None = None, past_login: bool = False, fresh: bool = True,
                       then: Callable[[], Awaitable[Any]] | None = None) -> bool:
        """True when the text went to the pane; every refusal has already been replied to.
        ``held_since``: a kept message sent in after a prompt, kept since then. ``fresh``: just
        sent from the chat; one kept earlier (a wake, a prompt, a login) is not rate-limited
        again when it goes in, or a burst of them would drop the ones it already took.
        ``then``: what the caller says on True, run here when the text went in only later,
        behind messages that waited for a prompt (False is returned then)."""
        reuse = await self._handed_key(msg, pane_id)
        if reuse is None:
            return False  # already in the pane before a restart: its rows are settled

        async def in_turn() -> None:
            # As in _send_held: what the chat may no longer send is not sent for it now. The binding
            # may have been renamed after its pane meanwhile.
            current = self._binding_for(msg)
            if not self._bot_on(msg) or current is None \
                    or self._seams.resolve_pane(current.pane_id) != self._seams.resolve_pane(binding.pane_id) \
                    or not self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
                await self._tell_held([(self._clock(), msg, binding)], await self._lang(), "revoked")
                return
            if await self._deliver(msg, binding, pane_id, held_since=held_since, past_login=past_login,
                                   fresh=fresh, then=then) and then is not None:
                await then()

        if self._queued_behind(msg, pane_id, in_turn):
            if reuse:
                self._handed[msg.inbound_ids[0]] = reuse  # handed over under it when its turn comes
            return False
        if await self._held_by_prompt(msg, pane_id, binding, held_since):
            return False
        if not past_login and await self._held_by_cli(msg, pane_id, binding):
            return False
        queued = self._queued.setdefault(pane_id, set())
        now = self._clock()
        sends = [t for t in self._chat_sends.get((pane_id, msg.sender_id), []) if now - t < CHAT_RATE_WINDOW_S]
        self._chat_sends[(pane_id, msg.sender_id)] = sends
        if fresh and await self._repeat_paused(msg, pane_id, now):
            return False
        cap = self.store.chat_rate_max()
        # Held for a reconnecting window, a message received within the window counts against
        # its sender's rate until it goes in.
        held_at = [at for m, _, at in self._offline_held.get(pane_id, [])
                   if m.sender_id == msg.sender_id and now - at < CHAT_RATE_WINDOW_S]
        if fresh and cap is not None and len(sends) + len(held_at) >= cap:
            wait = math.ceil(min(sends + held_at) + CHAT_RATE_WINDOW_S - now)
            log.info("channels: %s -> pane %s: not delivered: rate limit", _loc_log(msg), pane_id)
            await self._reply(msg, notices.text(await self._lang(), "chat_rate", max=cap, wait=wait))
            return False
        if self._offline_held.get(pane_id) and self._hold_for_window(msg, binding, pane_id):
            return False  # messages held for this pane go in first, then this one
        state = self._seams.pane_state(pane_id)
        if state.get("display_status") == "stopped":
            # The chat's own next message is the user carrying on, as typing in the pane is;
            # left stopped, the pane would hold it (and every later one) as not ready.
            resumed = await self._seams.resume(pane_id)
            if not resumed.get("ok"):
                log.info("channels: resuming stopped pane %s failed: %s", pane_id, resumed.get("error"))
        files = await self._fetch_attachments(msg, pane_id)
        text = "\n".join(part for part in (msg.text, *files) if part)
        if msg.attachments and not text:
            log.info("channels: %s -> pane %s: not delivered: every file refused", _loc_log(msg), pane_id)
            return False  # every file was refused, and the chat was told why
        body = _with_reply_quote(dataclasses.replace(msg, text=text), self._quote_trusted(msg),
                                 self.mirror.reports.get(msg))
        try:
            user_chat = ({"channel": msg.platform, "account": msg.account, "chat_id": msg.chat_id,
                          "thread_id": msg.thread_id, "sender_id": msg.sender_id, "text": msg.text,
                          "lang": await self._lang()}
                         if self.counts_as_user(msg) else None)
            result = await self._seams.deliver(pane_id, body, f"{msg.platform}:{msg.sender_name}",
                                               **({"msg_key": reuse} if reuse else {}),
                                               **({"user_chat": user_chat} if user_chat else {}))
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": str(exc)}
        if not result.get("ok"):
            log.warning("channels: %s -> pane %s: not delivered: %s", _loc_log(msg), pane_id,
                        result.get("error") or "unknown")
            if self._hold_for_window(msg, binding, pane_id):
                return False
            offline = bool(self._seams.resolve_pane(pane_id)) and not self._seams.pane_live(pane_id)
            await self._reply(msg, notices.text(await self._lang(), "deliver_offline" if offline else "deliver_failed",
                                                error=result.get("error") or "unknown"))
            return False
        sends.append(now)
        msg_key = str(result.get("msg_key") or "")
        log.info("channels: %s -> pane %s: handed over (%s)", _loc_log(msg), pane_id, msg_key)
        pane_id = str(result.get("pane_id") or pane_id)
        loc = binding.location()
        pending = self._pending.get(pane_id)
        if pending is None or pending.loc != loc:
            pending = _Pending(loc=loc)
            self._pending[pane_id] = pending
        # The chat's own message comes back as the pane's prompt and its result carries this source.
        self.mirror.echo.remember(pane_id, body)
        # Whatever started the run before (a delegation, a local prompt), its reply is the chat's now.
        pending.source = source_chat(msg.sender_name, await self._lang())
        pending.chat = True
        pending.owner = pane_id
        if pane_id != binding.pane_id:
            route = self.mirror.route(pane_id)
            pending.child = route.child if route is not None else ""
        hold: dict[str, Any] = {}
        if msg_key and state.get("busy") and (not pending.status_id or pending.position_key):
            lang = await self._lang()
            hold = await self._queue_hold(msg_key, QUEUE_POSITION_WAIT_S)
            line = self._position_line(lang, hold)
            if pending.status_id:
                adapter = self._adapters.get((pending.loc.platform, pending.loc.account))
                if adapter is not None:
                    await self._edit_status(adapter, pending, line, force=True)
            else:
                pending.status_id = await self._reply(msg, line, buttons=busy_buttons(lang))
            pending.position_key, pending.position_text = msg_key, line
        elif msg_key:
            hold = await self._queue_hold(msg_key, 0.0)
        queued.add(msg_key)
        self._queued_loc[msg_key] = msg.location_key()
        # Its channel_inbound row stays until the pane has it: a restart before then sends it again,
        # under this msg_key, which a window still holding it does not take twice.
        self._park(msg)
        if msg.inbound_ids and msg_key:
            try:
                await run_in_db_thread(self.store.set_inbound_handed, msg.inbound_ids, msg_key)
            except Exception as exc:  # noqa: BLE001 — at worst sent twice after a backend restart
                log.warning("channels: noting %s on inbound rows %s failed: %s", msg_key, msg.inbound_ids, exc)
        if self._backlog_size(pane_id, hold) >= BACKLOG_NOTICE_AT:
            await self._tell_backlog(msg, pane_id, hold)
        self._spawn(self._watch_delivery(pane_id, msg_key, pending, resend=(msg.location_key(), text),
                                         ids=msg.inbound_ids))
        return True

    async def _handed_key(self, msg: InboundMessage, pane_id: str) -> str | None:
        """For a message replayed after a restart that a window had already been handed: the
        msg_key to hand it over under again ("" for a new one), or None when the message log
        shows the pane already has it. A window that outlived the backend still holds or has
        delivered that key and does not take it twice; a restarted one has never seen it."""
        reuse = ""
        for row_id in msg.inbound_ids:
            reuse = self._handed.pop(row_id, "") or reuse
        if not reuse:
            return ""
        try:
            status = await asyncio.to_thread(self._seams.handed_status, reuse)
        except Exception as exc:  # noqa: BLE001 — unknown: handed over again under the same key
            log.warning("channels: reading the status of %s failed: %s", reuse, exc)
            status = ""
        if status == "delivered":
            log.info("channels: %s -> pane %s: not sent again: %s was delivered before the restart",
                     _loc_log(msg), pane_id, reuse)
            return None
        # A failed one goes in afresh: a window refuses a msg_key it has seen, failed or not.
        return "" if status == "failed" else reuse

    async def _repeat_paused(self, msg: InboundMessage, pane_id: str, now: float) -> bool:
        """True when ``msg`` repeats one text past REPEAT_LIMIT within REPEAT_WINDOW_S (a resend
        loop): not delivered, and the chat told once per loop. Refused repeats count too, so a
        loop that keeps going stays paused."""
        text = " ".join(msg.text.split())
        key = (pane_id, msg.sender_id)
        recent = [(t, x) for t, x in self._chat_recent.get(key, []) if now - t < REPEAT_WINDOW_S]
        same = sum(1 for _, x in recent if x == text)
        loop = (pane_id, msg.sender_id, text)
        if text:
            recent.append((now, text))
        self._chat_recent[key] = recent
        if not text or same < REPEAT_LIMIT:
            self._repeat_told.discard(loop)
            return False
        log.info("channels: %s -> pane %s: not delivered: resend loop", _loc_log(msg), pane_id)
        if loop not in self._repeat_told:
            self._repeat_told.add(loop)
            await self._reply(msg, notices.text(await self._lang(), "repeat_paused", n=same + 1,
                                                seconds=int(REPEAT_WINDOW_S)))
        return True

    async def _tell_backlog(self, msg: InboundMessage, pane_id: str, hold: dict[str, Any]) -> None:
        """Once per backlog: how many messages wait for ``pane_id``, all still going in."""
        if pane_id in self._backlog_told:
            return
        self._backlog_told.add(pane_id)
        lang = await self._lang()
        await self._reply(msg, notices.text(lang, "backlog", name=self._pane_name(pane_id),
                                            n=self._backlog_size(pane_id, hold)),
                          buttons=queue_full_buttons(lang))

    def _backlog_size(self, pane_id: str, hold: dict[str, Any]) -> int:
        """Messages waiting for ``pane_id``: the whole queue as the window last reported it
        for one of this chat's messages, never fewer than the chat's own still waiting."""
        reported = hold.get("queued")
        whole = reported if isinstance(reported, int) and not isinstance(reported, bool) else 0
        return max(whole, len(self._queued.get(pane_id, ())))

    async def _queue_hold(self, msg_key: str, wait: float) -> dict[str, Any]:
        """What the window last said holds ``msg_key`` in its queue ({key, n?, queued?}), or
        {} when it has said nothing, waiting up to ``wait`` seconds for a first report."""
        deadline = self._clock() + wait
        while True:
            verdict = await self._seams.await_verdict(msg_key, 0.0)
            if verdict.get("status") != "queued":
                return {}
            hold = verdict.get("hold") or {}
            if hold or self._clock() >= deadline:
                return hold
            await asyncio.sleep(QUEUE_POSITION_POLL_S)

    @staticmethod
    def _position_line(lang: str, hold: dict[str, Any]) -> str:
        """The busy reply: where the message stands in the pane's queue, when known."""
        if not hold.get("key"):
            return notices.text(lang, "received_busy")
        ahead = hold.get("n") if hold.get("key") == "behind" else 0
        if not isinstance(ahead, int) or isinstance(ahead, bool) or ahead <= 0:
            return notices.text(lang, "queued_next")
        return notices.text(lang, "queued_at", n=ahead + 1, m=ahead)

    async def _cli_login_state(self, pane_id: str) -> str:
        """"step" on a sign-in screen, "expired" with an expired login reported, else ""."""
        try:
            info = await asyncio.wait_for(self._seams.cli_health(pane_id), inbound.CLI_PROBE_TIMEOUT_S)
        except Exception:  # noqa: BLE001 — a window that does not answer never holds a message
            return ""
        if info.get("login_step") is True:
            return "step"
        return "expired" if info.get("login_expired") is True else ""

    async def _held_by_cli(self, msg: InboundMessage, pane_id: str, binding: Binding) -> bool:
        """A pane whose CLI reports an expired login would take the text and fail it, and one
        on a sign-in screen would take it as the code or a pick: it is
        queued here instead, the chat told, and sent in once the login is back
        (``_watch_cli_held``). Behind ones already queued, a new one waits its turn."""
        kept = self._cli_held.get(pane_id)
        if not kept and not await self._cli_login_state(pane_id):
            return False
        lang = await self._lang()
        kept = self._cli_held.setdefault(pane_id, [])
        agent = self._seams.pane_agent(pane_id)
        agent = "Claude" if agent in ("", "claude") else agent
        kept.append((self._clock(), msg, binding))
        self._park(msg)
        try:
            await run_in_db_thread(self.store.note_inbound, msg.inbound_ids, "login_held", True)
        except Exception as exc:  # noqa: BLE001 — at worst a restart lets it expire sooner
            log.warning("channels: noting the login wait on inbound rows %s failed: %s", msg.inbound_ids, exc)
        log.info("channels: %s -> pane %s: kept: its CLI reports an expired login", _loc_log(msg), pane_id)
        if pane_id not in self._cli_watching:
            self._cli_watching.add(pane_id)
            self._spawn(self._watch_cli_held(pane_id))
        await self._reply(msg, inbound.text(lang, "login_held", n=len(kept), agent=agent))
        return True

    async def _watch_cli_held(self, pane_id: str) -> None:
        """Send in, in order and on each chat's own worker, what was queued while ``pane_id``'s
        login was expired, once it is not; a pane that went away drops them, chats told."""
        try:
            while self._cli_held.get(pane_id):
                await asyncio.sleep(inbound.CLI_PROBE_EVERY_S)
                kept = self._cli_held.get(pane_id) or []
                if not kept:
                    break
                lang = await self._lang()
                if not self._seams.resolve_pane(pane_id):
                    self._cli_held.pop(pane_id, None)
                    await self._tell_cli_held(kept, lang, "gone")
                    break
                expired = [k for k in kept if self._bot_on(k[1])
                           and self._kept_left(k[1], k[0], inbound.REPLAY_MAX_AGE_S) <= 0]
                if expired:
                    kept = self._cli_held[pane_id] = [k for k in kept if k not in expired]
                    for key in {m.location_key() for _s, m, _b in expired}:
                        await self._tell_expired([m for _s, m, _b in expired if m.location_key() == key],
                                                 inbound.REPLAY_MAX_AGE_S)
                login = await self._cli_login_state(pane_id)
                if login == "step":
                    continue  # nothing is typed into a sign-in screen while it is up
                if login:
                    # Never stuck behind a login: past CLI_HELD_MAX_WAIT_S it goes in anyway
                    # (a login flag that is wrong would otherwise hold it for good).
                    now = self._clock()
                    late = [k for k in kept if now - k[0] >= inbound.CLI_HELD_MAX_WAIT_S]
                    if late:
                        self._cli_held[pane_id] = [k for k in kept if k not in late]
                        for _since, msg, binding in late:
                            self._enqueue(msg.location_key(), lambda m=msg, b=binding: self._settle(
                                m, lambda: self._send_cli_held(m, b, pane_id, lang, anyway=True)))
                    continue
                self._cli_held.pop(pane_id, None)
                for _since, msg, binding in kept:
                    self._enqueue(msg.location_key(), lambda m=msg, b=binding: self._settle(
                        m, lambda: self._send_cli_held(m, b, pane_id, lang)))
        finally:
            if not self._cli_held.get(pane_id):
                self._cli_held.pop(pane_id, None)
            self._cli_watching.discard(pane_id)

    async def _send_cli_held(self, msg: InboundMessage, binding: Binding, pane_id: str, lang: str,
                             anyway: bool = False) -> None:
        if not self._bot_on(msg):  # as in _send_held
            await self._tell_cli_held([(0.0, msg, binding)], lang, "revoked")
            return
        current = self._binding_for(msg)
        if current is None or current.pane_id != binding.pane_id \
                or not self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
            await self._tell_cli_held([(0.0, msg, binding)], lang, "revoked")
            return
        try:
            # No longer waiting for the login: what it waits for next has its own limit.
            await run_in_db_thread(self.store.note_inbound, msg.inbound_ids, "login_held", False)
        except Exception as exc:  # noqa: BLE001 — at worst a restart keeps it for up to a day
            log.warning("channels: noting the end of a login wait on %s failed: %s", msg.inbound_ids, exc)

        async def say_sent() -> None:
            key = "sent_anyway" if anyway else "sent"
            await self._reply(msg, inbound.text(lang, key, items=wake.quoted([_preview(msg)]),
                                                minutes=int(inbound.CLI_HELD_MAX_WAIT_S // 60)))

        if await self._deliver(msg, binding, pane_id, past_login=anyway, fresh=False, then=say_sent):
            await say_sent()

    async def _tell_cli_held(self, dropped: list[tuple[float, InboundMessage, Binding]], lang: str,
                             key: str) -> None:
        by_loc: dict[str, list[InboundMessage]] = {}
        for _since, msg, _binding in dropped:
            by_loc.setdefault(msg.location_key(), []).append(msg)
        for msgs in by_loc.values():
            items = wake.quoted([_preview(m) for m in msgs])
            await self._reply(msgs[0], inbound.text(lang, key, count=len(msgs), items=items),
                              keep_for=inbound.REPLAY_MAX_AGE_S)
        await self._finish_inbound(tuple(i for _s, m, _b in dropped for i in m.inbound_ids))

    # --- quick menu ------------------------------------------------------------

    def _identity(self, msg: InboundMessage) -> str:
        adapter = self._adapters.get((msg.platform, msg.account))
        return adapter.status.identity if adapter is not None else ""

    async def _lang(self) -> str:
        """The language every chat-side text follows (Settings → Channels)."""
        self.chat_lang = self.chat_language(await self._ui_settings())
        return self.chat_lang

    def chat_language(self, settings: dict[str, Any]) -> str:
        """The chat language chosen in Settings → Channels; unset, the App's."""
        return self.store.chat_language() or prompt_skills.language(settings)

    async def set_chat_language(self, value: str | None) -> None:
        """Choose the chat language (None: same as the App) and reword the bots' "/" menus now."""
        if value is not None and value not in prompt_skills.LANGUAGES:
            raise ValueError(f"unknown language {value!r}")
        await run_in_db_thread(self.store.set_chat_language, value)
        await self.refresh_language()

    async def refresh_language(self) -> None:
        """The chat language may have changed: re-read it and rewrite every running bot's menu."""
        await self._lang()
        for adapter in list(self._adapters.values()):
            refresh = getattr(adapter, "refresh_commands", None)
            if refresh is not None:
                await refresh()

    async def _ui_settings(self) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(self._seams.ui_settings)
        except Exception as exc:  # noqa: BLE001 — the builtin prompt still works without them
            log.warning("channels: reading ui settings failed: %s", exc)
            return {}

    async def _agent_skills(self, agent_key: str) -> list[str]:
        if agent_key not in quick_menu.SKILL_INVOCATION:
            return []
        try:
            return await asyncio.to_thread(self._seams.agent_skills, agent_key)
        except Exception as exc:  # noqa: BLE001 — a broken skills root leaves the prompts
            log.warning("channels: listing skills for %s failed: %s", agent_key, exc)
            return []

    async def _quick_menu(self, msg: InboundMessage, scope: str = "all") -> None:
        """``/prompts`` (``scope`` "p"): buttons for the bound pane's prompt skills;
        ``/skills`` ("s"): its skills; ``/mcp`` ("mcp"): MCP servers, read-only. ``/menu``
        and a bare ``/start`` ("all") answer with buttons pointing to those three."""
        settings = await self._ui_settings()
        lang = self.chat_language(settings)
        binding = self._binding_for(msg)
        if binding is None:
            # Like any unbound message, a bot sharing a group with others stays quiet.
            if msg.is_direct or self._sole_bot(msg.platform):
                await self._reply(msg, quick_menu.text(lang, "not_bound"))
            return
        pane_id = await self._resolve_after_startup(binding.pane_id)
        if not pane_id:
            await self._reply(msg, self._bound_pane_closed(lang, binding))
            return
        if scope == "all":
            adapter = self._adapters.get((msg.platform, msg.account))
            buttons = MENU_MOVED_BUTTONS if adapter is not None and adapter.capabilities.buttons else None
            await self._reply(msg, quick_menu.text(lang, "menu_moved"), buttons=buttons)
            return
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None:
            return
        agent_key = self._seams.pane_agent(pane_id)
        if scope == "s" and agent_key not in quick_menu.SKILL_INVOCATION:
            await self._reply(msg, quick_menu.text(lang, "no_skill_syntax"))
            return
        if scope == "mcp":
            menu = self.quick.create_mcp(
                platform=msg.platform, location_key=msg.location_key(), pane_id=pane_id,
                pane_title=binding.title or pane_id, agent_key=agent_key, lang=lang,
                native=await self._agent_mcp(agent_key), navide=await self._navide_mcp(),
            )
        else:
            menu = self.quick.create(
                platform=msg.platform, location_key=msg.location_key(), pane_id=pane_id,
                pane_title=binding.title or pane_id, agent_key=agent_key, lang=lang,
                prompts=prompt_skills.castable(prompt_skills.effective(settings)) if scope != "s" else [],
                skills=await self._agent_skills(agent_key) if scope != "p" else [],
                scope=scope,
            )
        if menu is None:
            empty = {"p": "empty_prompts", "s": "empty_skills", "mcp": "mcp_empty"}.get(scope, "empty")
            await self._reply(msg, quick_menu.text(lang, empty))
            return
        if not adapter.capabilities.buttons or not hasattr(adapter, "send_menu"):
            # No buttons: the same menu as numbered lines, picked with "/prompts <n>" or "/skills <n>".
            await self._reply(msg, redact.redact_outgoing(self.quick.render_text(menu)))
            return
        body, rows = self.quick.render(menu, 0)
        try:
            menu.message_id = await adapter.send_menu(binding.location(), redact.redact_outgoing(body), rows)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: sending the quick menu on %s failed: %s", msg.platform, exc)
            await self._reply(msg, quick_menu.text(lang, "send_failed", error=redact.refusal(exc)))

    # --- /model: switch a pane's model from the chat (channels.model_menu) ----------------

    async def model_buttons(self) -> list[tuple[str, str]]:
        """The /status button that opens /model, in the Navide language."""
        lang = await self._lang()
        return [(model_menu.text(lang, "open"), model_menu.OPEN_CALLBACK)]

    async def _model_rows(self, root_pane_id: str, binding: Binding) -> list[model_menu.PaneRow]:
        """The panes /model offers: the bound pane and its children (the /status tree),
        minus the ones without a model to switch."""
        from ..cli_vendors import registry as vendor_registry

        directory = self.mirror._directory()
        ids = [root_pane_id, *(str(p["pane_id"]) for _, p in self.mirror.descendants(root_pane_id, directory))]
        rows: list[model_menu.PaneRow] = []
        for pid in ids:
            if self._seams.is_login_pane(pid):
                continue
            try:
                info = await asyncio.to_thread(self._seams.pane_model, pid)
            except Exception as exc:  # noqa: BLE001 — the pane is left out, the rest still listed
                log.warning("channels: reading the model of %s failed: %s", pid, exc)
                continue
            agent = str(info.get("agent_key") or self._seams.pane_agent(pid) or "")
            if not agent or agent == "terminal" or not info.get("supports_model", True):
                continue
            current = str(info.get("model") or "")
            fallback = binding.title.removeprefix("↳ ") if pid == root_pane_id and binding.title else pid
            rows.append(model_menu.PaneRow(
                pane_id=pid, name=str((directory.get(pid) or {}).get("name") or fallback),
                agent_key=agent, model=current, efforts=tuple(info.get("efforts") or ()),
                models=model_menu.model_options(agent, current, list(info.get("known") or []),
                                                running=str(info.get("running") or ""),
                                                offered=list(info.get("offered") or [])),
                restarts=not (spec := vendor_registry.VENDORS.get(agent)) or not spec.live_model_switch,
            ))
        return rows

    @staticmethod
    def _model_who(msg: InboundMessage) -> str:
        return f"{msg.platform}:{msg.sender_name or msg.sender_id}"

    async def _model_command(self, msg: InboundMessage, binding: Binding, pane_id: str,
                             parsed: tuple[int | None, str, str]) -> None:
        """``/model`` opens the menu (numbered lines where there are no buttons);
        ``/model [n] <model> [effort]`` switches pane n (default: the bound one) at once,
        and on a busy pane waits for its turn to end; ``/model [n] cancel`` drops that wait."""
        lang = await self._lang()
        index, model, effort = parsed
        rows = await self._model_rows(pane_id, binding)
        if not rows:
            await self._reply(msg, model_menu.text(lang, "no_panes"))
            return
        if model.lower() == "cancel" and not effort:
            if index is not None and not 1 <= index <= len(rows):
                await self._reply(msg, self._model_list(rows, lang, msg.platform))
                return
            await self._model_unqueue(msg, rows if index is None else [rows[index - 1]], lang)
            return
        if model:
            if index is not None and not 1 <= index <= len(rows):
                await self._reply(msg, self._model_list(rows, lang, msg.platform))
                return
            await self._model_switch(msg, rows[(index or 1) - 1], model, effort, lang, root_pane_id=pane_id)
            return
        if not self._menu_buttons(msg):
            await self._reply(msg, self._model_list(rows, lang, msg.platform))
            return
        menu = self.models.create(location_key=msg.location_key(), sender_id=msg.sender_id, lang=lang,
                                  root_pane_id=pane_id, panes=rows)
        if index is not None and 1 <= index <= len(rows):
            menu.step, menu.pane_id = "model", rows[index - 1].pane_id
        await self._model_listed(menu)
        await self._model_show(msg, menu)

    async def _model_listed(self, menu: model_menu.Menu) -> None:
        """On the model step of a claude pane, offer the rows its own /model picker lists
        (the exact models, the one it runs on ticked); the families stay when it cannot
        be read (a busy pane, no window). Rows under "More models" and rows no model id
        names ("1M context") are not listed, so a pane running on one shows no tick."""
        row = menu.row()
        if menu.step != "model" or row is None or row.agent_key != "claude":
            return
        try:
            listed = await self._seams.list_models(row.pane_id)
        except Exception as exc:  # noqa: BLE001 — the families stay
            log.warning("channels: listing the models of %s failed: %s", row.pane_id, exc)
            return
        models = [m for m in (listed.get("models") or []) if m.get("id")] if listed.get("ok") else []
        if not models:
            return
        row.models = tuple((str(m["id"]), str(m.get("label") or m["id"])) for m in models)
        model_menu.remember_picker_rows(row.agent_key, row.models)
        current = next((str(m["id"]) for m in models if m.get("current")), "")
        if current:
            row.model = current

    @staticmethod
    def _model_list(rows: list[model_menu.PaneRow], lang: str, platform: str) -> str:
        lines = [model_menu.text(lang, "pick_pane")]
        for i, r in enumerate(rows, 1):
            models = ", ".join(m for m, _ in r.models)
            lines.append(f"{i}. {r.name} · {r.agent_key} · {r.model or model_menu.text(lang, 'default')}"
                         + (f" — {models}" if models else ""))
        lines.append(model_menu.text(lang, "list_hint", cmd=_typed_command(model_menu.OPEN_CALLBACK, platform)))
        return "\n".join(lines)

    async def _model_show(self, msg: InboundMessage, menu: model_menu.Menu, body: str | None = None) -> None:
        """Render the menu's step into its message (a new one the first time)."""
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None:
            return
        text, rows = self.models.render(menu)
        if menu.step in ("pane", "model"):
            # The two chat menus link to each other: /account is one press away.
            rows = [*rows[:-1], [(account_menu.text(menu.lang, "open"), account_menu.OPEN_CALLBACK)], rows[-1]]
        text = redact.redact_outgoing(body if body is not None else text)
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        if menu.message_id:
            try:
                await adapter.edit_menu(loc, menu.message_id, text, rows)
                return
            except Exception as exc:  # noqa: BLE001 — sent afresh below
                log.warning("channels: editing the model menu on %s failed: %s", msg.platform, exc)
        try:
            menu.message_id = await adapter.send_menu(loc, text, rows)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: sending the model menu on %s failed: %s", msg.platform, exc)
            self.models.close(menu)
            await self._reply(msg, quick_menu.text(menu.lang, "send_failed", error=redact.refusal(exc)))

    async def _model_settle(self, msg: InboundMessage, menu: model_menu.Menu, body: str) -> None:
        """The menu's message as plain text, its buttons gone (the menu itself is kept)."""
        self.models.freeze(menu)
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None or not menu.message_id:
            return
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        try:
            await adapter.edit_menu(loc, menu.message_id, redact.redact_outgoing(body), [])
        except Exception as exc:  # noqa: BLE001 — its buttons are dead anyway
            log.warning("channels: closing the model menu on %s failed: %s", msg.platform, exc)

    async def _model_press(self, msg: InboundMessage) -> None:
        token = model_menu.parse_callback(msg.callback_data) or ""
        press, why = self.models.press(token, msg.location_key(), msg.sender_id)
        lang = press.menu.lang if press is not None else await self._lang()
        if press is None:
            await self._reply(msg, model_menu.text(lang, why or "expired"))
            return
        menu = press.menu
        binding = self._binding_for(msg)
        root = self._seams.resolve_pane(binding.pane_id) if binding is not None else ""

        async def expired() -> None:
            self.models.close(menu)
            await self._model_settle(msg, menu, model_menu.text(lang, "expired"))

        # A menu made for a pane tree the chat no longer drives is as dead as an expired one.
        if binding is None or not root or root != self._seams.resolve_pane(menu.root_pane_id):
            await expired()
            return
        if press.action == "cancel":
            self.models.close(menu)
            await self._model_settle(msg, menu, model_menu.text(lang, "cancelled"))
            return
        if press.action == "unqueue":
            # The wait's own notify settles the menu; nothing pending any more says so here.
            if await pane_model_queue.cancel(menu.pane_id, by="chat") is None:
                self.models.close(menu)
                await self._model_settle(msg, menu, model_menu.text(lang, "nothing_queued"))
            return
        if press.action == "back":
            menu.step, menu.pane_id, menu.with_effort = "pane", "", False
            await self._model_show(msg, menu)
            return
        if press.action == "effort-step":
            menu.with_effort = not menu.with_effort
            await self._model_show(msg, menu)
            return
        # Re-read the tree: the pane may have closed, moved away or restarted under a new id.
        live = {r.pane_id: r for r in await self._model_rows(root, binding)}
        target = press.value if press.action == "pane" else menu.pane_id
        row = live.get(target)
        if row is None:
            await expired()
            return
        if press.action == "pane":
            menu.step, menu.pane_id, menu.with_effort = "model", row.pane_id, False
            await self._model_listed(menu)
            await self._model_show(msg, menu)
            return
        # The model step offered what the menu read when it opened (the picker's rows).
        shown_row = menu.row()
        if shown_row is not None:
            row.models, row.model = shown_row.models, shown_row.model
        if press.action == "restart":
            if not menu.model:
                await expired()
                return
            await self._model_switch(msg, row, menu.model, menu.effort, lang, menu=menu, restart=True)
            return
        if press.action == "model":
            if press.value not in {m for m, _ in row.models}:
                await expired()
                return
            menu.model, menu.effort = press.value, ""
            if menu.with_effort and row.efforts:
                menu.step = "effort"
                await self._model_show(msg, menu)
                return
        elif press.action == "effort":
            if press.value not in row.efforts or not menu.model:
                await expired()
                return
            menu.effort = press.value
        elif press.action == "wait":
            if not menu.model:
                await expired()
                return
            menu.step = "queued"
            await self._model_show(msg, menu, body=self._model_queued_text(
                row.name, self._model_name(row, menu.model), menu.effort, lang, msg.platform))
            await self._model_queue(msg, row, menu.model, menu.effort, lang, restart=menu.restart, menu=menu)
            return
        await self._model_switch(msg, row, menu.model, menu.effort, lang, menu=menu)

    @staticmethod
    def _model_shown(model: str, effort: str) -> str:
        return f"{model} · {effort}" if effort else model

    def _model_queued_text(self, pane: str, model: str, effort: str, lang: str, platform: str) -> str:
        return model_menu.text(lang, "queued", pane=pane, model=self._model_shown(model, effort),
                               cmd=_typed_command(model_menu.OPEN_CALLBACK, platform))

    @staticmethod
    def _model_name(row: model_menu.PaneRow, model: str) -> str:
        """A model as the menu showed it: the picker row's name for its id."""
        return dict(row.models).get(model, model)

    async def _model_switch(self, msg: InboundMessage, row: model_menu.PaneRow, model: str, effort: str,
                            lang: str, menu: model_menu.Menu | None = None, *,
                            restart: bool | None = None, root_pane_id: str = "") -> None:
        """Switch `row` to `model`. A restart happens only when asked for: an effort (its step
        says it restarts), a press of the restart button, or a chat with no buttons to ask
        with; otherwise a switch that needs one asks first (the menu's "restart" step)."""
        shown = self._model_shown(self._model_name(row, model), effort)
        if restart is None:
            restart = bool(effort) or not self._menu_buttons(msg)
        if menu is not None:
            await self._model_settle(msg, menu, model_menu.text(lang, "switching", pane=row.name, model=shown))
        result = await self._seams.set_model(row.pane_id, model, effort, self._model_who(msg), restart=restart)
        if not result.get("ok") and result.get("error_code") == "needs-restart":
            if menu is None:
                menu = self.models.create(location_key=msg.location_key(), sender_id=msg.sender_id, lang=lang,
                                          root_pane_id=root_pane_id or row.pane_id, panes=[row])
            menu.step, menu.pane_id, menu.model, menu.effort = "restart", row.pane_id, model, effort
            await self._model_show(msg, menu, body=model_menu.text(lang, "needs_restart", pane=row.name, model=shown))
            return
        if not result.get("ok") and result.get("error_code") == "pane-busy":
            # Not interrupted: offered a switch once it is idle (a typed /model asked for it outright).
            body = model_menu.text(lang, "busy", pane=row.name)
            if result.get("hold") == "awaiting":
                body += "\n" + model_menu.text(lang, "busy_awaiting")
            if menu is not None:
                # The wait keeps what was agreed to: a restart pressed for stays a restart.
                menu.step, menu.restart = "busy", restart
                await self._model_show(msg, menu, body=body)
                return
            await self._reply(msg, body + "\n" + self._model_queued_text(
                row.name, self._model_name(row, model), effort, lang, msg.platform))
            await self._model_queue(msg, row, model, effort, lang, restart=restart)
            return
        if menu is not None:
            self.models.close(menu)
        await self._model_report(msg, row, model, effort, result, lang)

    async def _model_report(self, msg: InboundMessage, row: model_menu.PaneRow, model: str, effort: str,
                            result: dict[str, Any], lang: str) -> None:
        shown = self._model_shown(self._model_name(row, model), effort)
        if result.get("ok"):
            new_id = str(result.get("pane_id") or row.pane_id)
            lines = [model_menu.text(lang, "ok", pane=row.name, model=shown)]
            if new_id != row.pane_id or result.get("method") == "restart":
                lines.append(model_menu.text(lang, "restarted"))
            lines.append(model_menu.text(lang, "audited"))
            # Shown in the Navide window too: whoever sits there sees who changed which model.
            await self._seams.broadcast("channels.model_switched", {
                "pane_id": row.pane_id, "new_pane_id": new_id, "pane_name": row.name,
                "model": model, "effort": effort, "method": str(result.get("method") or ""),
                "who": self._model_who(msg), "platform": msg.platform,
            })
        else:
            why = model_menu.FAILED_WHY.get(str(result.get("error_code") or ""))
            error = model_menu.text(lang, why) if why else str(result.get("error") or result.get("error_code") or "")
            lines = [model_menu.text(lang, "failed", pane=row.name, model=shown, error=error)]
        await self._reply(msg, redact.redact_outgoing("\n".join(lines)))

    async def _model_queue(self, msg: InboundMessage, row: model_menu.PaneRow, model: str, effort: str,
                           lang: str, *, restart: bool, menu: model_menu.Menu | None = None) -> None:
        """Switch once this turn ends (pane_model_queue: one per pane, the newer replacing
        the older, no time limit). The chat is told how it ended; `menu`, showing the
        queued step's cancel button, is settled then."""
        shown = self._model_shown(self._model_name(row, model), effort)
        queued_text = self._model_queued_text(row.name, self._model_name(row, model), effort, lang, msg.platform)
        cmd = _typed_command(model_menu.OPEN_CALLBACK, msg.platform)

        async def notify(outcome: str, detail: dict[str, Any]) -> None:
            if outcome == "cancelled" and detail.get("by") == "chat":
                text = model_menu.text(lang, "unqueued", pane=row.name)
                if menu is not None and menu.message_id:
                    self.models.close(menu)
                    await self._model_settle(msg, menu, text)
                    return
                await self._reply(msg, text)
                return
            if menu is not None:
                self.models.close(menu)
                await self._model_settle(msg, menu, queued_text)
            result = detail.get("result") or {}
            if outcome == "replaced":
                await self._reply(msg, model_menu.text(lang, "replaced", pane=row.name, model=shown))
            elif outcome == "cancelled":
                await self._reply(msg, model_menu.text(lang, "unqueued_elsewhere", pane=row.name, model=shown))
            elif outcome == "cleared" and detail.get("reason") == "not-allowed":
                await self._reply(msg, model_menu.text(lang, "expired", cmd=cmd))
            elif outcome == "cleared":
                await self._reply(msg, model_menu.text(lang, f"cleared_{detail.get('reason')}",
                                                       pane=row.name, model=shown))
            elif result.get("error_code") == "needs-restart":
                # Never agreed to a restart and nobody is there to ask: the chat says how to.
                await self._reply(msg, model_menu.text(lang, "needs_restart_retry", pane=row.name,
                                                       model=self._model_name(row, model), cmd=cmd))
            else:
                await self._model_report(msg, row, model, effort, result, lang)

        def state(pane_id: str) -> dict[str, Any]:
            resolved = self._seams.resolve_pane(pane_id)
            return self._seams.pane_state(resolved) if resolved else {"exists": False}

        async def switch(pane_id: str) -> dict[str, Any]:
            return await self._seams.set_model(pane_id, model, effort, self._model_who(msg), restart=restart)

        async def allowed(pane_id: str) -> bool:
            # The wait may have been long: the switch is made only on what holds now.
            return await self._model_still_allowed(msg, pane_id)

        await pane_model_queue.queue(pane_model_queue.Pending(
            pane_id=row.pane_id, agent_key=row.agent_key, model=model, effort=effort, origin="chat",
            who=self._model_who(msg), switch=switch, notify=notify, state=state, allowed=allowed,
            label=self._model_name(row, model),
            pane_name=row.name,
        ))

    async def _model_unqueue(self, msg: InboundMessage, rows: list[model_menu.PaneRow], lang: str) -> None:
        """``/model [n] cancel``: drop the queued switch of pane n, or of every pane listed."""
        any_cancelled = False
        for r in rows:
            entry = await pane_model_queue.cancel(r.pane_id, by="chat")
            if entry is None:
                continue
            any_cancelled = True
            if entry.origin != "chat":  # a chat's own wait says so through its notify
                await self._reply(msg, model_menu.text(lang, "unqueued", pane=r.name))
        if not any_cancelled:
            await self._reply(msg, model_menu.text(lang, "nothing_queued"))

    async def _model_still_allowed(self, msg: InboundMessage, pane_id: str) -> bool:
        """What a press checks, asked again: channels on, the sender still allowed, the chat
        still bound, and the pane still in its tree."""
        if not self.store.global_enabled() or (msg.platform, msg.account) not in self._adapters:
            return False
        if not self.gate.is_allowed(msg.platform, msg.sender_id, msg.account):
            return False
        binding = self._binding_for(msg)
        root = self._seams.resolve_pane(binding.pane_id) if binding is not None else ""
        if binding is None or not root:
            return False
        return pane_id in {r.pane_id for r in await self._model_rows(root, binding)}

    # --- /cli: switch the pane to another CLI in place (channels.cli_menu) -----------------

    async def _reconnect_command(self, msg: InboundMessage, choice: str) -> None:
        """``/reconnect`` lists the panes whose connection to Navide's tools dropped (a button
        each where the chat has buttons); ``/reconnect <n|name>`` reconnects one in place
        (notice_actions.reconnect_pane), any chat."""
        from ..change_gate_text import clean

        lang = await self._lang()
        rows = _reconnect_rows()
        if not rows:
            await self._reply(msg, notice_text.text(lang, "reconnect_none"))
            return
        where = _reconnect_where
        matches: list[Any] = []
        stale = False
        if choice.isdigit():
            # The number in the list this chat was shown; that list out of date picks nothing.
            shown = self._reconnect_lists.get(msg.location_key(), [])
            pane_id = shown[int(choice) - 1] if 1 <= int(choice) <= len(shown) else ""
            matches = [e for e in rows if pane_id and e.pane_id == pane_id]
            stale = not matches and [e.pane_id for e in rows] != shown
        elif choice:
            matches = _reconnect_named(rows, choice)
        if len(matches) != 1:
            cmd = next(iter(_words(msg.platform, RECONNECT_WORDS) - RECONNECT_WORDS), "/reconnect")
            head = "reconnect_stale" if stale else "reconnect_ambiguous" if matches else "reconnect_unknown"
            lines = [notice_text.text(lang, head, pane=clean(choice))] if choice else []
            lines += [notice_text.text(lang, "reconnect_list"),
                      *(f"{i}. {clean(where(e))}" for i, e in enumerate(rows, 1)),
                      notice_text.text(lang, "reconnect_how", cmd=cmd)]
            # A group gets no buttons (a press there is refused): it picks by number.
            buttons = [notice_actions.reconnect_pane_button(e.pane_id, e.workspace_path, clean(e.name))
                       for e in rows] if msg.is_direct else []
            self._reconnect_lists[msg.location_key()] = [e.pane_id for e in rows]
            await self._reply(msg, "\n".join(lines), buttons)
            return
        row = matches[0]
        await notice_actions.reconnect_pane(self, msg, lang, row.pane_id, row.workspace_path, clean(row.name))

    async def _cli_choices(self, pane_id: str) -> tuple[str, list[tuple[str, str]]]:
        """The label of the CLI the pane runs and the (key, label) rows it can move to."""
        labels = await asyncio.to_thread(self._seams.cli_labels)
        agent = self._seams.pane_agent(pane_id) or "claude"
        return labels.get(agent, agent), cli_menu.choices(labels, agent)

    async def _cli_command(self, msg: InboundMessage, pane_id: str, choice: str) -> None:
        """``/cli`` lists the CLIs the pane can move to (buttons in a direct chat that has
        them); ``/cli <n|key>`` switches (direct chat)."""
        lang = await self._lang()
        current, rows = await self._cli_choices(pane_id)
        group = self._kind_at(Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)) != "direct"
        row = cli_menu.pick(rows, choice) if choice else None
        if not group and not choice and rows and self._menu_buttons(msg):
            await self._cli_show(msg, pane_id, lang, current, rows)
            return
        if group or row is None:
            head = [cli_menu.text(lang, "unknown")] if choice and row is None else []
            cmd = _typed_command(cli_menu.OPEN_CALLBACK, msg.platform)
            await self._reply(msg, "\n".join([*head, cli_menu.body(lang, current, rows, group=group, cmd=cmd)]))
            return
        key, label = row
        await self._reply(msg, cli_menu.text(lang, "working", label=label))
        await self._cli_switch(msg, pane_id, lang, key, label, current)

    async def _cli_show(self, msg: InboundMessage, pane_id: str, lang: str, current: str,
                        rows: list[tuple[str, str]]) -> None:
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None:
            return
        menu = self.cli_menus.create(location_key=msg.location_key(), sender_id=msg.sender_id, lang=lang,
                                     pane_id=pane_id, current=current, rows=rows)
        body, buttons = self.cli_menus.render(menu)
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        try:
            menu.message_id = await adapter.send_menu(loc, redact.redact_outgoing(body), buttons)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: sending the CLI menu on %s failed: %s", msg.platform, exc)
            self.cli_menus.close(menu)
            await self._reply(msg, quick_menu.text(lang, "send_failed", error=redact.refusal(exc)))

    async def _cli_settle(self, msg: InboundMessage, menu: cli_menu.Menu, body: str) -> None:
        """The menu's message as plain text, its buttons gone."""
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None or not menu.message_id:
            return
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        try:
            await adapter.edit_menu(loc, menu.message_id, redact.redact_outgoing(body), [])
        except Exception as exc:  # noqa: BLE001 — its buttons are dead anyway
            log.warning("channels: closing the CLI menu on %s failed: %s", msg.platform, exc)

    async def _cli_press(self, msg: InboundMessage) -> None:
        """A /cli menu button: the menu closes first (a second press is expired), then the
        switch runs as the typed ``/cli <key>`` does."""
        token = cli_menu.parse_callback(msg.callback_data) or ""
        hit, why = self.cli_menus.press(token, msg.location_key(), msg.sender_id)
        if hit is None:
            await self._reply(msg, cli_menu.text(await self._lang(), why or "expired"))
            return
        menu, key = hit
        self.cli_menus.close(menu)
        lang = menu.lang
        if not key:
            await self._cli_settle(msg, menu, cli_menu.text(lang, "cancelled"))
            return
        # Still a bound direct chat on the same pane, and the CLI still one it can move to.
        binding = self._binding_for(msg)
        pane_id = self._seams.resolve_pane(binding.pane_id) if binding is not None else ""
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        current, rows = await self._cli_choices(pane_id) if pane_id else ("", [])
        row = next((r for r in rows if r[0] == key), None)
        if (not pane_id or self._kind_at(loc) != "direct" or row is None
                or pane_id != self._seams.resolve_pane(menu.pane_id)):
            await self._cli_settle(msg, menu, cli_menu.text(lang, "expired"))
            return
        await self._cli_settle(msg, menu, cli_menu.text(lang, "working", label=row[1]))
        await self._cli_switch(msg, pane_id, lang, key, row[1], current)

    async def _cli_switch(self, msg: InboundMessage, pane_id: str, lang: str, key: str, label: str,
                          current: str) -> None:
        asked = cli_menu.Asked(msg.location_key())
        token = cli_menu.ASKED.set(asked)
        try:
            result = await self._seams.switch_cli(pane_id, key, self._model_who(msg))
        finally:
            cli_menu.ASKED.reset(token)
        if result.get("error_code") == "switch-cancelled":
            if asked.wait is not None:
                with contextlib.suppress(TimeoutError):  # a platform that keeps putting it off
                    await asyncio.wait_for(asked.wait.sent.wait(), CANCEL_TOLD_S)
            if asked.wait is None or all(t.loc.key() != asked.loc_key for t in asked.wait.told):
                await self._reply(msg, cli_menu.text(lang, "cancelled"))
            return  # else its waiting message says so
        await self._reply(msg, cli_menu.outcome(lang, result, label, current))

    # --- a switch that waits for its old CLI's handoff (pane_cli_switch) -------------------

    def _bound_chats(self, pane_id: str) -> list[Binding]:
        """The chats bound to the pane itself, no others."""
        now = self._seams.resolve_pane(pane_id) or pane_id
        return [b for b in self.store.bindings() if (self._seams.resolve_pane(b.pane_id) or b.pane_id) == now]

    async def notify_switch_writing(self, run: str, pane_id: str, name: str, current: str, label: str) -> int:
        """A switch still waits for the old CLI (``current``) to write its handoff: once in each
        chat bound to the pane, with Cancel in a direct chat that has buttons. Returns how many."""
        # Registered before anything is awaited: what comes of the wait may come any moment.
        asked = cli_menu.ASKED.get()
        wait = cli_menu.SwitchWait(run, pane_id, current, label, from_chat=asked.loc_key if asked else "")
        if asked:
            asked.wait = wait
        # Cancelled ones are kept for a second press of their button; not for good.
        for old in [r for r, w in self._switch_waits.items() if w.state == "cancelled"][:-cli_menu.MAX_MENUS]:
            del self._switch_waits[old]
        self._switch_waits[run] = wait
        try:
            await self._tell_switch_writing(wait, name)
        finally:
            wait.sent.set()
        await self._settle_switch_wait(wait)
        return len(wait.told)

    async def _tell_switch_writing(self, wait: cli_menu.SwitchWait, name: str) -> None:
        wait.lang = lang = await self._lang()
        text = redact.redact_outgoing(cli_menu.text(lang, "writing", name=name, agent=wait.current, label=wait.label))
        for b in self._bound_chats(wait.pane_id):
            loc = b.location()
            adapter = self._adapters.get((loc.platform, loc.account))
            if adapter is None or wait.state != "writing":
                continue
            buttons = self._kind_at(loc) == "direct" and adapter.capabilities.buttons and hasattr(adapter, "send_menu")
            try:
                if buttons:
                    message_id = await adapter.send_menu(
                        loc, text + cli_menu.text(lang, "writing_stop"),
                        [[(cli_menu.text(lang, "cancel"), cli_menu.STOP_PREFIX + wait.token)]])
                else:
                    await self.mirror.send(loc, text)
                    message_id = ""
                wait.told.append(cli_menu.Told(loc, message_id, text))
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: a waiting switch notice to %s failed: %s", loc.platform, exc)

    async def switch_written(self, run: str, *, cancelled: bool = False) -> None:
        """The old CLI is no longer waited for: Cancel goes from every message."""
        wait = self._switch_waits.get(run)
        if wait is None or wait.state != "writing":
            return
        wait.state = "cancelled" if cancelled else "switching"
        await self._settle_switch_wait(wait)

    def switch_heard(self, run: str) -> bool:
        """Whether chats were told, or are being told, that this switch waits."""
        wait = self._switch_waits.get(run)
        return wait is not None and wait.state != "cancelled" and (bool(wait.told) or not wait.sent.is_set())

    async def switch_over(self, run: str, result: dict[str, Any]) -> None:
        """How the switch ended, where its chats were told that it waits."""
        wait = self._switch_waits.get(run)
        if wait is None or wait.state == "cancelled":
            return  # a cancelled one stays known: a second press of its button says nothing
        del self._switch_waits[run]
        wait.state, lang = "over", wait.lang or await self._lang()
        wait.say = cli_menu.outcome(lang, result, wait.label, wait.current)
        await self._settle_switch_wait(wait)

    async def _settle_switch_wait(self, wait: cli_menu.SwitchWait) -> None:
        """Bring the messages of ``wait`` up to what it came to, their buttons gone."""
        async with wait.lock:
            if wait.state == "writing":
                return
            for told in wait.told:
                asked_here = told.loc.key() == wait.from_chat
                say = wait.say if wait.state == "over" and not asked_here else cli_menu.text(
                    wait.lang, "cancelled") if wait.state == "cancelled" else cli_menu.text(
                    wait.lang, "working", label=wait.label)
                say = redact.redact_outgoing(say)
                if told.shown == say or (not told.message_id and (
                        wait.state == "switching" or (asked_here and wait.state == "over"))):
                    continue
                told.shown = say
                try:
                    if told.message_id:
                        adapter = self._adapters.get((told.loc.platform, told.loc.account))
                        if adapter is not None:
                            await adapter.edit_menu(told.loc, told.message_id, say, [])
                    else:
                        await self.mirror.send(told.loc, say)
                except Exception as exc:  # noqa: BLE001 — its button is dead anyway
                    log.warning("channels: closing a waiting switch notice on %s failed: %s", told.loc.platform, exc)

    async def _cli_stop_press(self, msg: InboundMessage, token: str) -> None:
        """Cancel under a waiting switch notice. A second press of one that counted says nothing."""
        wait = next((w for w in self._switch_waits.values() if w.token == token), None)
        if wait is None:
            await self._reply(msg, cli_menu.text(await self._lang(), "expired"))
            return
        if wait.state == "cancelled":
            return
        bound = {b.location().key() for b in self._bound_chats(wait.pane_id)}
        if msg.location_key() not in bound or self._kind_at(Location(
                msg.platform, msg.account, msg.chat_id, msg.thread_id)) != "direct":
            await self._reply(msg, cli_menu.text(wait.lang, "expired"))
            return
        if wait.state == "writing" and self._seams.cancel_switch(wait.pane_id, wait.run):
            wait.state = "cancelled"
            await self._settle_switch_wait(wait)
            return
        await self._reply(msg, _sentence(cli_menu.reason(wait.lang, "switch-in-progress")))

    # --- /account: switch the CLI account from the chat (channels.account_menu) ------------

    async def _account_command(self, msg: InboundMessage, binding: Binding, pane_id: str,
                               index: int | None) -> None:
        """``/account`` opens the menu (numbered lines where there are no buttons, the list
        only in a group chat); ``/account <n>`` switches to row n at once (direct chat).
        ``pane_id`` "": the bound pane is offline, so the binding's CLI and workspace
        stand for it (every pane's account only, no "only this pane")."""
        lang = await self._lang()
        info = await (self._seams.account_menu(pane_id) if pane_id else self._seams.account_menu(
            "", workspace_path=binding.workspace_path, agent_key=binding.agent))
        status = str(info.get("status") or "")
        if status == "unsupported":
            agent = self._cli_label(str(info.get("agentKey") or self._seams.pane_agent(pane_id) or "?"))
            await self._reply(msg, account_menu.text(lang, "unsupported", agent=agent))
            return
        if status == "loading":
            # The window has not read its account list yet (just after a restart):
            # an empty list then is not "only one account".
            await self._reply(msg, account_menu.text(lang, "loading",
                                                     agent=self._cli_label(str(info.get("agentKey") or ""))))
            return
        if status != "ok":
            await self._reply(msg, account_menu.text(lang, "no_window"))
            return
        rows = [account_menu.AccountRow.from_window(r) for r in info.get("rows") or [] if isinstance(r, dict)]
        if len(rows) < 2:
            await self._reply(msg, account_menu.text(lang, "no_accounts",
                                                     agent=self._cli_label(str(info.get("agentKey") or ""))))
            return
        fixed = info.get("fixedCount")
        menu = self.accounts.create(
            location_key=msg.location_key(), sender_id=msg.sender_id, lang=lang,
            agent_key=str(info.get("agentKey") or ""), active_id=str(info.get("activeId") or account_menu.DEFAULT_ID),
            rows=rows, fixed_count=fixed if isinstance(fixed, int) and not isinstance(fixed, bool) else 0,
        )
        menu.agent_label = self._cli_label(menu.agent_key)
        if not pane_id:
            menu.offline_workspace = binding.workspace_path
        pane = info.get("pane")
        if pane_id and isinstance(pane, dict) and str(pane.get("name") or "").strip():
            menu.pane_name = str(pane["name"]).strip()
            menu.pane_fixed = pane.get("fixed") is True
            menu.pane_profile = str(pane.get("profileId") or "")
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        if self._kind_at(loc) != "direct":
            self.accounts.close(menu)
            await self._reply(msg, redact.redact_outgoing(self.accounts.body(menu, group=True, cmd=_typed_command(account_menu.OPEN_CALLBACK, msg.platform))))
            return
        if index is not None:
            if not 1 <= index <= len(rows) or rows[index - 1].id == menu.active_id:
                self.accounts.close(menu)
                await self._reply(msg, redact.redact_outgoing(self.accounts.body(menu, numbered=True, cmd=_typed_command(account_menu.OPEN_CALLBACK, msg.platform))))
                return
            await self._account_switch(msg, pane_id, menu, rows[index - 1].id)
            return
        if not self._menu_buttons(msg):
            self.accounts.close(menu)
            await self._reply(msg, redact.redact_outgoing(self.accounts.body(menu, numbered=True, cmd=_typed_command(account_menu.OPEN_CALLBACK, msg.platform))))
            return
        await self._account_show(msg, menu)

    def _cli_label(self, agent_key: str) -> str:
        """The CLI's name in the account menu's text: claude keeps the name the menu has
        always used; another CLI is named as Navide names it."""
        if agent_key == account_menu.SWITCH_AGENT:
            return "Claude"
        try:
            labels = self._seams.cli_labels()
        except Exception:  # noqa: BLE001 — the key is still a name
            labels = {}
        return str(labels.get(agent_key) or agent_key or "CLI")

    async def _account_show(self, msg: InboundMessage, menu: account_menu.Menu) -> None:
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None:
            return
        body, rows = self._account_buttons(menu)
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        try:
            menu.message_id = await adapter.send_menu(loc, redact.redact_outgoing(body), rows)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: sending the account menu on %s failed: %s", msg.platform, exc)
            self.accounts.close(menu)
            await self._reply(msg, quick_menu.text(menu.lang, "send_failed", error=redact.refusal(exc)))

    def _account_buttons(self, menu: account_menu.Menu) -> tuple[str, list[list[tuple[str, str]]]]:
        body, rows = self.accounts.render(menu)
        # The chat menus link to each other: /model and /cli are one press away.
        links = [(account_menu.text(menu.lang, "model_link"), model_menu.OPEN_CALLBACK),
                 (cli_menu.text(menu.lang, "open"), cli_menu.OPEN_CALLBACK)]
        return body, [*rows[:-1], links, rows[-1]]

    async def _account_rescope(self, msg: InboundMessage, menu: account_menu.Menu, scope: str) -> None:
        """The scope toggle: the same message, redrawn for every pane or for the bound one."""
        menu.scope = scope
        body, rows = self._account_buttons(menu)
        adapter = self._adapters.get((msg.platform, msg.account))
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        try:
            if adapter is None or not menu.message_id:
                raise RuntimeError("no menu message to edit")
            await adapter.edit_menu(loc, menu.message_id, redact.redact_outgoing(body), rows)
        except Exception as exc:  # noqa: BLE001 — the old buttons are dead: say so
            log.warning("channels: redrawing the account menu on %s failed: %s", msg.platform, exc)
            self.accounts.close(menu)
            await self._reply(msg, account_menu.text(menu.lang, "expired"))

    async def _account_settle(self, msg: InboundMessage, menu: account_menu.Menu, body: str) -> bool:
        """The menu's message as plain text, its buttons gone; False when there is none to edit."""
        self.accounts.freeze(menu)
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None or not menu.message_id:
            return False
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        try:
            await adapter.edit_menu(loc, menu.message_id, redact.redact_outgoing(body), [])
            return True
        except Exception as exc:  # noqa: BLE001 — its buttons are dead anyway
            log.warning("channels: closing the account menu on %s failed: %s", msg.platform, exc)
            return False

    async def _account_press(self, msg: InboundMessage) -> None:
        token = account_menu.parse_callback(msg.callback_data) or ""
        press, why = self.accounts.press(token, msg.location_key(), msg.sender_id)
        if press is None:
            lang = await self._lang()
            await self._reply(msg, account_menu.text(lang, why or "expired"))
            return
        menu = press.menu
        binding = self._binding_for(msg)
        pane_id = self._seams.resolve_pane(binding.pane_id) if binding is not None else ""
        # A menu opened for an offline pane switches by its CLI; that pane may still be offline.
        offline = bool(menu.offline_workspace) and binding is not None
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        # The chat must still be a bound direct chat; the account must still be one the
        # menu's scope offers (not the one it runs on); a toggle or "follow again" only
        # where the menu showed it.
        action = press.action
        if ((not pane_id and not offline) or self._kind_at(loc) != "direct" or action not in ("switch", "cancel", "scope", "follow")
                or (action == "switch" and menu.scope != "pane"
                    and (press.value == menu.active_id or press.value not in {r.id for r in menu.rows}))
                or (action == "switch" and menu.scope == "pane" and press.value not in {r.id for r in menu.targets()})
                or (action == "scope" and (not menu.pane_name or press.value not in ("all", "pane")))
                or (action == "follow" and not (menu.pane_name and menu.scope == "pane" and menu.pane_fixed))):
            self.accounts.close(menu)
            await self._account_settle(msg, menu, account_menu.text(menu.lang, "expired"))
            return
        if action == "cancel":
            self.accounts.close(menu)
            await self._account_settle(msg, menu, account_menu.text(menu.lang, "cancelled"))
            return
        if action == "scope":
            await self._account_rescope(msg, menu, press.value)
            return
        if action == "follow":
            # Back on the live login: the pane follows every switch again.
            await self._account_switch(msg, pane_id, menu, menu.active_id, scope="follow")
            return
        await self._account_switch(msg, pane_id, menu, press.value, scope=menu.scope)

    async def _account_switch(self, msg: InboundMessage, pane_id: str, menu: account_menu.Menu,
                              target: str, *, scope: str = "all") -> None:
        """Switch to ``target`` once: the menu is closed first, so a second press is expired.
        The window re-checks that the active account is still the one the menu showed.
        ``scope`` "pane" moves only the bound pane; "follow" puts it back on the live login."""
        lang = menu.lang
        to_label = menu.label_of(target)
        self.accounts.close(menu)
        await self._account_settle(msg, menu, account_menu.text(lang, "switching", to=to_label,
                                                                agent=menu.agent_label))

        async def settled(answer: dict[str, Any]) -> None:
            # A queued switch ended: its own message, the queued one stays as it was.
            await self._reply(msg, redact.redact_outgoing(self._account_result(answer, menu, to_label, scope)))

        who = self._model_who(msg)
        extra = self._offline_switch(menu, pane_id)
        if scope == "all":
            result = await self._seams.switch_account(pane_id, target, menu.active_id, who, settled, **extra)
        else:
            result = await self._seams.switch_account(pane_id, target, menu.active_id, who, settled, scope=scope)
        if str(result.get("status") or "") == "needs-window" and await self._account_confirm(
                msg, pane_id, menu, target, to_label, scope):
            body = account_menu.text(lang, "confirm_below", to=account_menu.mask_email(to_label))
        else:
            body = self._account_result(result, menu, to_label, scope)
        if not await self._account_settle(msg, menu, body):
            await self._reply(msg, redact.redact_outgoing(body))

    async def _account_confirm(self, msg: InboundMessage, pane_id: str, menu: account_menu.Menu,
                               target: str, to_label: str, scope: str) -> bool:
        """A switch the window would have asked about (the live sign-in changed and
        cannot be checked): a confirmation card naming the account, whose approve runs
        the same switch once more with the user's word that the live sign-in is still
        the menu's current account. False when no card could be filed."""
        from .. import change_gate

        who = self._model_who(msg)

        async def settled(answer: dict[str, Any]) -> None:
            await self._reply(msg, redact.redact_outgoing(self._account_result(answer, menu, to_label, scope)))

        async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            extra: dict[str, Any] = {"live_is_current": menu.active_id, **self._offline_switch(menu, pane_id)}
            if scope != "all":
                extra["scope"] = scope
            result = await self._seams.switch_account(pane_id, target, menu.active_id, who, settled, **extra)
            await self._reply(msg, redact.redact_outgoing(self._account_result(result, menu, to_label, scope)))
            ok = str(result.get("status") or "") in ("switched", "switched-signed-out", "switched-pane", "queued")
            return [{"id": i["id"], "ok": ok} for i in items]

        decision = await change_gate.authorize(
            {"kind": "channel", "pane_id": pane_id, "pane_name": menu.pane_name or self._pane_name(pane_id),
             "workspace": self._seams.pane_workspace(pane_id) if pane_id else menu.offline_workspace},
            "account.switch", "", [{"id": target, "label": account_menu.mask_email(to_label)}],
            apply=apply, chat_ref=self._card_ref(msg, menu.lang), window=False)
        return decision.decision == "request"

    @staticmethod
    def _offline_switch(menu: account_menu.Menu, pane_id: str) -> dict[str, Any]:
        """What switch_account needs, besides the pane, for a menu opened while it was offline."""
        if pane_id or not menu.offline_workspace:
            return {}
        return {"agent_key": menu.agent_key, "workspace_path": menu.offline_workspace}

    @staticmethod
    def _card_ref(msg: InboundMessage, lang: str) -> dict[str, Any]:
        """Where a confirmation card for this chat's request goes: this chat when it is a
        direct one, else the sender's own Telegram direct chat (its id is the sender's), so
        the press counts as the user's (counts_as_user)."""
        chat, thread = (msg.chat_id, msg.thread_id) if msg.is_direct or msg.platform != "telegram" \
            else (msg.sender_id, "")
        return {"channel": msg.platform, "account": msg.account, "chat_id": chat, "thread_id": thread, "lang": lang}

    @staticmethod
    def _account_result(result: dict[str, Any], menu: account_menu.Menu, to_label: str,
                        scope: str = "all") -> str:
        """What the chat is told about a switch's answer, or about a queued one's end."""
        lang = menu.lang
        status = str(result.get("status") or "")
        # The menu's names, as its buttons showed them: the window's from/to are the
        # agent-facing names ("Account 5"), which tell the person nothing.
        to_shown = account_menu.mask_email(to_label or str(result.get("to") or ""))
        if scope != "all":
            pane = account_menu.mask_email(menu.pane_name)
            audited = account_menu.text(lang, "audited")
            if status == "switched-pane":
                done = (account_menu.text(lang, "ok_follow", pane=pane) if scope == "follow"
                        else account_menu.text(lang, "ok_pane_named", pane=pane, to=to_shown))
                return "\n".join([done, audited])
            if status == "queued":
                return account_menu.text(lang, "queued_pane", pane=pane, to=to_shown)
            if status == "needs-user" and scope == "pane":
                return account_menu.text(lang, "pane_needs_login", to=to_shown)
        if status in ("switched", "switched-signed-out"):
            from_label = account_menu.mask_email(menu.current_label() or str(result.get("from") or ""))
            lines = [account_menu.text(lang, "ok", to=to_shown, agent=menu.agent_label, **{"from": from_label})
                     if status == "switched"
                     else account_menu.text(lang, "ok_signed_out", to=to_shown, agent=menu.agent_label)]
            if menu.fixed_count:
                lines.append(account_menu.text(lang, "fixed", count=menu.fixed_count))
            lines.append(account_menu.text(lang, "audited"))
            return "\n".join(lines)
        if status == "switched-pane":
            return "\n".join([account_menu.text(lang, "ok_pane", to=to_shown), account_menu.text(lang, "audited")])
        if status == "queued":
            waiting = result.get("waiting")
            count = waiting if isinstance(waiting, int) and not isinstance(waiting, bool) else "?"
            return account_menu.text(lang, "queued", count=count, to=to_shown, agent=menu.agent_label)
        if status == "superseded":
            return account_menu.text(lang, "superseded", to=to_shown)
        if status in ("stale", "already-active", "unknown-profile"):
            return account_menu.text(lang, "expired")
        if status == "needs-user":
            return account_menu.text(lang, "needs_user", code=str(result.get("code") or status))
        if status in ("unsupported", "api-key-account"):
            return account_menu.text(lang, "unsupported", agent=menu.agent_label or "?")
        if status == "unavailable":
            return account_menu.text(lang, "unavailable")
        if status in ("no-window", "pane-gone", ""):
            return account_menu.text(lang, "no_window")
        return account_menu.text(lang, "failed", error=str(result.get("code") or status))

    def _menu_buttons(self, msg: InboundMessage) -> bool:
        """Whether this chat's quick menus come as buttons rather than numbered lines."""
        adapter = self._adapters.get((msg.platform, msg.account))
        return adapter is not None and adapter.capabilities.buttons and hasattr(adapter, "send_menu")

    async def _quick_press(self, msg: InboundMessage) -> None:
        settings = await self._ui_settings()
        parsed = quick_menu.parse_callback(msg.callback_data)
        press = self.quick.press(*parsed, msg.location_key()) if parsed else None
        lang = press.menu.lang if press is not None else self.chat_language(settings)
        binding = self._binding_for(msg)
        pane_id = self._seams.resolve_pane(binding.pane_id) if binding is not None else ""
        # A menu made for a pane the chat no longer drives is as dead as an expired one.
        if press is None or not pane_id or pane_id != self._seams.resolve_pane(press.menu.pane_id):
            mcp = press is not None and press.menu.scope == "mcp"
            await self._reply(msg, quick_menu.text(lang, "mcp_expired" if mcp else "expired"))
            return
        if press.kind == "g":
            await self._quick_page(msg, press.menu, int(press.key))
            return
        if press.kind in ("n", "m"):
            await self._mcp_detail(msg, press, pane_id, lang)
            return
        await self._quick_cast(msg, press, binding, pane_id, settings, lang)

    @staticmethod
    def _bound_pane_closed(lang: str, binding: Binding) -> str:
        """A bound chat whose pane is not open: which pane ("workspace / pane") and what to do."""
        workspace = os.path.basename(binding.workspace_path.rstrip("/\\")) if binding.workspace_path else ""
        pane = binding.title.removeprefix("↳ ") or binding.pane_id
        return quick_menu.text(lang, "bound_pane_closed", where=f"{workspace} / {pane}" if workspace else pane)

    async def _quick_pick(self, msg: InboundMessage, number: int, mcp: bool = False,
                          scope: str | None = None) -> None:
        """``/menu <n>``: item ``n`` of the text menu this chat was sent; ``/prompts <n>``
        and ``/skills <n>`` (``scope`` "p" / "s"): of that command's newest one; ``/mcp <n>``
        (``mcp``): server ``n`` of its /mcp list."""
        settings = await self._ui_settings()
        menu = self.quick.latest(msg.location_key(), mcp, scope)
        lang = menu.lang if menu is not None else self.chat_language(settings)
        binding = self._binding_for(msg)
        if binding is None:
            # As /menu: a bot sharing a group with others stays quiet.
            if msg.is_direct or self._sole_bot(msg.platform):
                await self._reply(msg, quick_menu.text(lang, "not_bound"))
            return
        pane_id = self._seams.resolve_pane(binding.pane_id)
        if not pane_id:
            await self._reply(msg, self._bound_pane_closed(lang, binding))
            return
        if menu is None or pane_id != self._seams.resolve_pane(menu.pane_id):
            await self._reply(msg, quick_menu.text(lang, "mcp_expired" if mcp else "expired"))
            return
        press = self.quick.pick(msg.location_key(), number, mcp, scope)
        if press is None:
            await self._reply(msg, quick_menu.text(lang, "bad_pick_mcp" if mcp else "bad_pick"))
            return
        if mcp:
            await self._mcp_detail(msg, press, pane_id, lang)
            return
        await self._quick_cast(msg, press, binding, pane_id, settings, lang)

    async def _agent_mcp(self, agent_key: str) -> list[dict[str, Any]]:
        try:
            return await asyncio.to_thread(self._seams.agent_mcp, agent_key)
        except Exception as exc:  # noqa: BLE001 — an unreadable config leaves Navide's group
            log.warning("channels: listing %s's MCP servers failed: %s", agent_key, exc)
            return []

    async def _navide_mcp(self) -> list[dict[str, Any]]:
        try:
            return await self._seams.navide_mcp()
        except Exception as exc:  # noqa: BLE001 — the CLI's group still lists
            log.warning("channels: listing Navide's MCP servers failed: %s", exc)
            return []

    async def _mcp_detail(self, msg: InboundMessage, press: quick_menu.Press, pane_id: str, lang: str) -> None:
        """One server of an /mcp list, read again now: allowlisted fields, never a change."""
        if press.kind == "n":
            agent_key = self._seams.pane_agent(pane_id)
            row = next((r for r in await self._agent_mcp(agent_key) if r["name"] == press.key), None)
            body = quick_menu.mcp_cli_detail(lang, row, agent_key) if row is not None else ""
        else:
            row = next((r for r in await self._navide_mcp() if r["name"] == press.key), None)
            body = ""
            if row is not None:
                try:
                    tools = await self._seams.navide_mcp_tools(press.key) if row["status"] == "connected" else []
                except Exception as exc:  # noqa: BLE001
                    log.warning("channels: listing %s's MCP tools failed: %s", press.key, exc)
                    tools = []
                body = quick_menu.mcp_navide_detail(lang, row, tools)
        if not body:
            await self._reply(msg, quick_menu.text(lang, "mcp_gone", name=press.label))
            return
        await self._reply(msg, redact.redact_outgoing(body))

    async def _quick_cast(self, msg: InboundMessage, press: quick_menu.Press, binding: Binding,
                          pane_id: str, settings: dict[str, Any], lang: str) -> None:
        """Send the prompt or skill ``press`` stands for to ``pane_id``, once."""
        if press.kind == "p":
            prompt = next((p for p in prompt_skills.castable(prompt_skills.effective(settings))
                           if p["id"] == press.key), None)
            text = prompt["prompt"] if prompt is not None else ""
        else:
            agent_key = self._seams.pane_agent(pane_id)
            available = press.key in await self._agent_skills(agent_key)
            text = quick_menu.skill_command(agent_key, press.key) if available else ""
        if not text:
            await self._reply(msg, quick_menu.text(lang, "gone", name=press.label))
            return

        async def say_sent() -> None:
            await self._reply(msg, quick_menu.text(lang, "sent", name=press.label))

        # Sent once, as if typed: the default prompt skill starts no loop from chat.
        if await self._deliver(dataclasses.replace(msg, text=text, callback_data=""), binding, pane_id, then=say_sent):
            await say_sent()

    async def _quick_page(self, msg: InboundMessage, menu: quick_menu.Menu, page: int) -> None:
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None or not hasattr(adapter, "edit_menu"):
            return
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        body, rows = self.quick.render(menu, page)
        body = redact.redact_outgoing(body)
        try:
            await adapter.edit_menu(loc, menu.message_id, body, rows)
        except Exception as exc:  # noqa: BLE001 — too old to edit, or deleted: post the page anew
            log.info("channels: editing the quick menu failed (%s); sending it again", exc)
            try:
                menu.message_id = await adapter.send_menu(loc, body, rows)
            except Exception as exc2:  # noqa: BLE001
                log.warning("channels: sending the quick menu on %s failed: %s", msg.platform, exc2)
                await self._reply(msg, quick_menu.text(menu.lang, "send_failed",
                                                       error=redact.refusal(exc2)))

    # --- share links -------------------------------------------------------------

    def _shares_reachable(self, msg: InboundMessage) -> bool:
        """Only a bound chat on a machine linked to Navide Cloud handles /shares and
        /revoke; anywhere else they travel on exactly as they did before."""
        from .. import server_link

        return server_link.link_state() == server_link.STATE_CONNECTED and self._binding_for(msg) is not None

    async def _share_call(self, msg: InboundMessage, lang: str, call: Callable[[Any], Awaitable[Any]]) -> tuple[str, Any]:
        """``("ok", result)``; ``("unavailable", None)`` when the server does no share links;
        ``("failed", None)`` once the chat has been told why."""
        from .. import share_links, sync_keyring

        try:
            return "ok", await call(share_links.ServerLinksClient())
        except share_links.ShareRemoteError as exc:
            if exc.code in share_links.UNAVAILABLE_CODES:
                return "unavailable", None
            error: Exception = exc
        except (share_links.ShareError, sync_keyring.KeyringError) as exc:
            error = exc
        log.info("channels: a share link call from %s failed: %s", msg.platform, error)
        await self._reply(msg, quick_menu.text(lang, "shares_failed", error=redact.redact_outgoing(str(error))))
        return "failed", None

    async def _revoke_all_here(self, msg: InboundMessage, lang: str) -> bool:
        """Revoking every link is the user's own, in a direct chat with them:
        True when ``msg`` is that; a group is told to use the direct chat."""
        if self.counts_as_user(msg):
            return True
        if not msg.is_direct:
            await self._reply(msg, quick_menu.text(lang, "revoke_all_dm_only"))
        return False

    async def _share_command(self, msg: InboundMessage, command: str, arg: str) -> bool:
        """``/shares`` or ``/revoke``; False leaves the message to the usual pipeline."""
        from .. import share_links

        if not self._shares_reachable(msg):
            return False
        lang = await self._lang()
        if command == "revoke" and arg.lower() == "all" and not await self._revoke_all_here(msg, lang):
            return True  # nothing is listed or revoked from here
        outcome, links = await self._share_call(msg, lang, share_links.list_links)
        if outcome != "ok":
            return outcome == "failed"
        live = share_cmds.active(links)
        if command == "shares":
            await self._share_list(msg, lang, live[:share_cmds.MAX_LISTED])
            return True
        if arg.lower() == "all":  # only in the user's direct chat (_revoke_all_here)
            if not live:
                await self._reply(msg, quick_menu.text(lang, "shares_empty"))
                return True
            await self._reply(msg, quick_menu.text(lang, "revoke_all_confirm", count=len(live)),
                              self.share_buttons.confirm_all(msg.location_key(), lang))
            return True
        if not share_cmds.valid_prefix(arg):
            await self._reply(msg, quick_menu.text(lang, "revoke_usage"))
            return True
        matches = [link for link in live if str(link.get("linkId") or "").startswith(arg)]
        if len(matches) != 1:
            key = "revoke_none" if not matches else "revoke_ambiguous"
            # Echo no more of the id than a link is ever named by: the full id may be typed in a group.
            await self._reply(msg, quick_menu.text(lang, key, prefix=arg[:share_cmds.SHORT_LEN], count=len(matches)))
            return True
        return await self._share_revoke(msg, lang, matches[0])

    async def _plugin_command(self, msg: InboundMessage, command: str, arg: str) -> bool:
        """``/plugins status`` or ``/plugins stop <id>`` (plan P2); False leaves the
        message to the usual pipeline. Only a bound chat, like ``/shares``: the
        sender is already one the user approved. A stop's reply offers Resume."""
        from ..plugins import plugin_stop

        if self._binding_for(msg) is None:
            return False
        lang = await self._lang()
        if command == "stop" and not arg:
            await self._reply(msg, quick_menu.text(lang, "plugins_stop_usage"))
            return True
        stop_all = command == "stop" and arg.lower() == "all"
        if stop_all:
            answer = await plugin_stop.ask_host("stop-all")
        else:
            answer = await plugin_stop.ask_host(command, arg if command == "stop" else None)
        if answer is None:
            await self._reply(msg, quick_menu.text(lang, "plugins_unavailable"))
        elif stop_all:
            stopped = answer.get("stopped") if isinstance(answer.get("stopped"), list) else None
            if answer.get("ok") is True and stopped is not None:
                await self._reply(msg, quick_menu.text(lang, "plugins_stopped_all", count=len(stopped)))
            else:
                error = str(answer.get("error") or answer.get("error_code") or "")
                await self._reply(msg, redact.redact_outgoing(quick_menu.text(lang, "plugins_stop_failed", id="all", error=error)))
        elif command == "status":
            if answer.get("ok") is True and isinstance(answer.get("plugins"), list):
                await self._reply(msg, redact.redact_outgoing(plugin_cmds.render_status(lang, answer["plugins"])))
            else:
                await self._reply(msg, quick_menu.text(lang, "plugins_unavailable"))
        elif answer.get("ok") is True:
            key = "plugins_stopped" if answer.get("changed") is True else "plugins_already_stopped"
            await self._reply(msg, redact.redact_outgoing(quick_menu.text(lang, key, id=arg)),
                              [notice_actions.resume_plugin_button(lang, arg)])
        elif answer.get("error_code") == "NOT_INSTALLED":
            await self._reply(msg, redact.redact_outgoing(quick_menu.text(lang, "plugins_stop_none", id=arg)))
        else:
            error = str(answer.get("error") or answer.get("error_code") or "")
            await self._reply(msg, redact.redact_outgoing(quick_menu.text(lang, "plugins_stop_failed", id=arg, error=error)))
        return True

    async def _shipped_command(self, msg: InboundMessage, arg: str) -> bool:
        """``/shipped [window]``: the bound pane's workspace Shipped Log, answered here
        without waking the pane. Only a bound chat, like ``/plugins``; False leaves the
        message to the usual pipeline."""
        binding = self._binding_for(msg)
        if binding is None:
            return False
        lang = await self._lang()
        workspace = binding.workspace_path or self._seams.pane_workspace(
            self._seams.resolve_pane(binding.pane_id) or binding.pane_id)
        await self._reply(msg, await shipped_cmds.answer(workspace, arg, lang))
        return True

    async def _share_list(self, msg: InboundMessage, lang: str, links: list[dict[str, Any]]) -> None:
        if not links:
            await self._reply(msg, quick_menu.text(lang, "shares_empty"))
            return
        body = redact.redact_outgoing(share_cmds.render_list(lang, links))
        adapter = self._adapters.get((msg.platform, msg.account))
        if adapter is None or not adapter.capabilities.buttons or not hasattr(adapter, "send_menu"):
            await self._reply(msg, body)  # /revoke still works without buttons
            return
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        rows = self.share_buttons.rows(msg.platform, msg.location_key(), lang, links)
        try:
            await adapter.send_menu(loc, body, rows)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: sending the share list on %s failed: %s", msg.platform, exc)
            await self._reply(msg, body)

    async def _share_revoke(self, msg: InboundMessage, lang: str, link: dict[str, Any]) -> bool:
        from .. import share_links

        link_id = str(link["linkId"])
        outcome, _ = await self._share_call(msg, lang, lambda client: share_links.revoke(client, link_id))
        if outcome == "ok":
            await self._reply(msg, redact.redact_outgoing(quick_menu.text(
                lang, "revoked", title=share_cmds.title(lang, link), short=share_cmds.short(link))))
        return outcome != "unavailable"

    async def _change_press(self, msg: InboundMessage) -> None:
        """Approve or turn down an agent's change from its card. The token is
        spent on the first press; a press by anyone not on the allowlist does nothing,
        and one in any chat but the card's own answers nothing."""
        from .. import change_gate, change_gate_text

        lang = await self._lang()
        token = msg.callback_data[len(CHANGE_CALLBACK_PREFIX):]
        here = {"channel": msg.platform, "account": msg.account, "chat_id": msg.chat_id, "thread_id": msg.thread_id}
        out = await change_gate.decide_by_button(token, self.counts_as_user(msg), pressed_in=here)
        if out.get("error_code") == "not-allowed":
            allowed = self.gate.is_allowed(msg.platform, msg.sender_id, msg.account)
            await self._reply(msg, change_gate_text.s("press_in_dm" if allowed else "press_not_listed", lang))
            return
        if out.get("error_code") == "wrong-chat":
            await self._reply(msg, change_gate_text.s("wrong_chat", lang))
            return
        if out.get("error_code") == "apply-failed":
            await self._reply(msg, change_gate_text.result_text(out, lang))
            return
        if not out.get("ok"):
            await self._reply(msg, change_gate_text.s("spent", lang))
            return
        await self._reply(msg, change_gate_text.result_text(out, lang))

    async def _diff_command(self, msg: InboundMessage, binding: Binding, pane_id: str) -> None:
        """/diff: the uncommitted changes (staged, then not) in the folder the pane runs in,
        redacted; a long one as its head plus diff.txt where the chat takes files."""
        from .. import git_read_settings, git_service

        lang = await self._lang()
        names = {str(p.get("pane_id")): str(p.get("name") or "") for p in self._seams.pane_directory()}
        name = names.get(pane_id) or binding.title or pane_id
        folder = self._seams.pane_cwd(pane_id) or self._seams.pane_workspace(pane_id)
        parts = [await git_service.diff_all(folder, staged) for staged in (True, False)] if folder else []
        if not parts or not all(p.get("ok") for p in parts):
            await self._reply(msg, notices.text(lang, "diff_unavailable", name=name))
            return
        diff = "".join(str(p.get("diff") or "") for p in parts).strip("\n")
        left_out = {path for p in parts for path in p.get("left_out") or ()}
        not_looked = [name for p in parts for name in p.get("not_looked") or ()]
        if not diff:
            await self._reply(msg, notices.nothing_to_show(lang, left_out, not_looked) if left_out or not_looked
                              else notices.text(lang, "diff_none", name=name))
            return
        files = len({line for line in diff.splitlines() if line.startswith("diff --git ")})
        head = notices.text(lang, "diff_head", name=name, files=files)
        if left_out:
            head += "\n" + notices.text(lang, "diff_left_out", n=len(left_out))
        if not_looked:
            head += "\n" + notices.text(lang, "inner_not_looked", names=git_read_settings.names_shown(not_looked))
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        if len(diff) <= DIFF_TEXT_MAX:
            await self.mirror.send(loc, f"{head}\n{diff}", plain=True)
        elif self.mirror._takes_files(loc):
            await self.mirror._post_with_text_file(loc, f"{head}\n{outgoing.head(diff, DIFF_TEXT_MAX)}" + chat_text(lang, "prompt_cut"),
                                                   diff, "", lang, "diff.txt")
        else:
            await self.mirror.send(loc, f"{head}\n{outgoing.head(diff, DIFF_TEXT_MAX * 4)}"
                                   + (chat_text(lang, "prompt_truncated") if len(diff) > DIFF_TEXT_MAX * 4 else ""),
                                   plain=True)

    async def _verbosity_command(self, msg: InboundMessage, binding: Binding, pane_id: str, arg: str) -> None:
        """/verbosity: how much of the pane this chat receives (the same setting as
        channels_set_verbosity). Bare, it shows the level with a button for each."""
        lang = await self._lang()

        def name(level: str) -> str:
            return notices.text(lang, f"verbosity_level_{level}")

        if arg:
            res = await self.set_binding_options(pane_id, arg)
            if not res.get("ok"):
                await self._reply(msg, notices.text(lang, "verbosity_unknown", levels=" · ".join(
                    f"{v} ({name(v)})" for v in VERBOSITIES)))
                return
            await self._reply(msg, notices.text(lang, "verbosity_set", level=name(normalize_verbosity(arg) or arg)))
            return
        current = normalize_verbosity(binding.verbosity) or DEFAULT_VERBOSITY
        await self._reply(msg, notices.text(lang, "verbosity_now", level=name(current)),
                          buttons=[(("✓ " if v == current else "") + name(v), VERBOSITY_CALLBACK_PREFIX + v)
                                   for v in VERBOSITIES])

    async def _card_press_not_listed(self, msg: InboundMessage) -> None:
        """A change card pressed by someone not on the allowlist: say why nothing happened."""
        from .. import change_gate_text

        await self._reply(msg, change_gate_text.s("press_not_listed", await self._lang()))

    async def _change_resend(self, msg: InboundMessage) -> bool:
        """"resend" from the user's own direct message, in a chat a change card
        still waiting went to: each such card is sent again whole. False leaves
        the message to the usual pipeline (anyone else, another text, or a chat
        with no card waiting)."""
        from .. import change_gate, change_gate_text

        # NFC: a resend word with diacritics ("gửi lại") typed in decomposed form still counts.
        said = unicodedata.normalize("NFC", msg.text.strip()).casefold()
        if said not in change_gate_text.RESEND_WORDS or not self.counts_as_user(msg):
            return False

        def here(ref: dict[str, Any]) -> bool:
            return (str(ref.get("channel") or ""), str(ref.get("account") or DEFAULT_ACCOUNT),
                    str(ref.get("chat_id") or ""), str(ref.get("thread_id") or "")) == (
                msg.platform, msg.account, msg.chat_id, msg.thread_id)

        return await change_gate.resend_in_chat(here) > 0

    async def post_change_request(self, chat_ref: dict[str, Any], request: dict[str, Any]) -> bool:
        """Put an agent's change request in the chat the instruction came from,
        every part of it however long, with one Approve and one Decline button
        (each usable once) under its last message. A message that fails is
        tried once more; if it fails again the chat is told to reply "resend"
        and the buttons stay usable. False when nothing reached the chat."""
        from .. import change_gate_text

        lang = str(chat_ref.get("lang") or await self._lang())
        # Sent again (/pending moved it): the card before loses its buttons, which answer nothing now.
        await self._drop_card_buttons(str(request.get("request_id") or ""))
        buttons = sorted(request.get("buttons", {}).items(), key=lambda kv: kv[1] != "approve")
        approve, reject, _counted = change_gate_text.card_labels(request, lang)
        rows = [(approve if d == "approve" else reject, CHANGE_CALLBACK_PREFIX + t) for t, d in buttons]
        try:
            with change_gate_text.for_a_chat():
                parts = change_gate_text.card_parts(request, lang, *self._one_message(chat_ref))
            for i, part in enumerate(parts):
                last = rows if i == len(parts) - 1 else None
                try:
                    ids = await self._post_to_chat(chat_ref, part, last, plain=True)
                except Exception as exc:  # noqa: BLE001 — once more before giving up
                    log.warning("channels: a change card message failed, trying again: %s", exc)
                    ids = await self._post_to_chat(chat_ref, part, last, plain=True)
                if last and ids and request.get("request_id"):
                    self._card_buttons_at[str(request["request_id"])] = (self._chat_ref_loc(chat_ref), ids[-1])
            return True
        except Exception as exc:  # noqa: BLE001 — tell the chat how to have it again
            log.warning("channels: change card not sent in full: %s", exc)
            try:
                await self._post_to_chat(chat_ref, change_gate_text.s("resend_hint", lang), None)
            except Exception as hint_exc:  # noqa: BLE001
                log.warning("channels: telling the chat to resend failed: %s", hint_exc)
                return False
            return True

    def _one_message(self, chat_ref: dict[str, Any]) -> tuple[Callable[[str], bool], Callable[[str], str]]:
        """Whether a text goes to the chat as one message, counted as it is
        sent, and a line as the chat may see it: masked before a card is cut
        into messages."""
        platform, account = str(chat_ref.get("channel") or ""), str(chat_ref.get("account") or DEFAULT_ACCOUNT)
        loc = Location(platform, account, str(chat_ref.get("chat_id") or ""), str(chat_ref.get("thread_id") or ""))

        def shown(line: str) -> str:
            return redact.redact_outgoing(self._for_chat(loc, line))

        adapter = self._adapters.get((platform, account))
        if adapter is None:
            return (lambda text: True), shown
        limit = adapter.capabilities.text_limit

        def fits(text: str) -> bool:
            # Sent as plain text; Telegram counts a message in UTF-16 units.
            return len(text) <= limit and (
                platform != "telegram" or len(text.encode("utf-16-le")) // 2 <= TELEGRAM_MESSAGE_MAX)

        return fits, shown

    async def post_window_notice(self, chat_ref: dict[str, Any], request: dict[str, Any]) -> None:
        """Tell a direct chat that a request waits on the computer: its question and
        where it is confirmed, with no buttons (change_gate.WINDOW_ONLY_KINDS)."""
        from .. import change_gate_text

        if self._kind_at(self._chat_ref_loc(chat_ref)) != "direct":
            return  # never a group, whatever found it
        lang = str(chat_ref.get("lang") or await self._lang())
        with change_gate_text.for_a_chat():
            text = change_gate_text.window_notice_text(request, lang)
        await self._post_to_chat(chat_ref, text, None, plain=True)

    async def post_change_summary(self, chat_ref: dict[str, Any], text: str, items: list[dict[str, Any]]) -> None:
        """Tell the chat an instruction it gave was carried out."""
        await self._post_to_chat(chat_ref, text, None)

    @staticmethod
    def _chat_ref_loc(chat_ref: dict[str, Any]) -> Location:
        return Location(str(chat_ref.get("channel") or ""), str(chat_ref.get("account") or DEFAULT_ACCOUNT),
                        str(chat_ref.get("chat_id") or ""), str(chat_ref.get("thread_id") or ""))

    async def _drop_card_buttons(self, request_id: str) -> None:
        """Take the buttons off the message a change card last carried them on, if the
        platform can (elsewhere they stay, answering nothing)."""
        at = self._card_buttons_at.pop(request_id, None) if request_id else None
        if at is None:
            return
        loc, message_id = at
        adapter = self._adapters.get((loc.platform, loc.account))
        if adapter is None or not hasattr(adapter, "edit_buttons"):
            return
        try:
            await adapter.edit_buttons(loc, message_id, [])
        except Exception as exc:  # noqa: BLE001 — the old buttons are spent either way
            log.warning("channels: taking the buttons off an old change card failed: %s", exc)

    async def _post_to_chat(self, chat_ref: dict[str, Any], text: str,
                            buttons: list[tuple[str, str]] | None, *, plain: bool = False) -> list[str]:
        loc = self._chat_ref_loc(chat_ref)
        adapter = self._adapters.get((loc.platform, loc.account))
        if adapter is None:
            return []
        if buttons and not adapter.capabilities.buttons:
            buttons = None  # the card is still in the window
        return await self.mirror.send(loc, text, buttons=buttons, plain=plain)

    async def _share_press(self, msg: InboundMessage) -> bool:
        """A revoke button; False leaves the press to be dropped as before."""
        from .. import share_links

        if not self._shares_reachable(msg):
            return False
        lang = await self._lang()
        token = share_cmds.parse_callback(msg.callback_data)
        link_id = self.share_buttons.press(token, msg.location_key()) if token else None
        if link_id is None:
            await self._reply(msg, quick_menu.text(lang, "shares_expired"))
            return True
        if link_id in (share_cmds.REVOKE_ALL, share_cmds.KEEP_ALL) and not await self._revoke_all_here(msg, lang):
            return True
        if link_id == share_cmds.KEEP_ALL:
            await self._reply(msg, quick_menu.text(lang, "revoke_all_kept"))
            return True
        if link_id == share_cmds.REVOKE_ALL:
            outcome, _ = await self._share_call(msg, lang, share_links.revoke_all)
            if outcome == "ok":
                await self._reply(msg, quick_menu.text(lang, "revoke_all_done"))
            return outcome != "unavailable"
        # Named from a fresh list: the title shown is the link's current one.
        outcome, links = await self._share_call(msg, lang, share_links.list_links)
        if outcome != "ok":
            return outcome == "failed"
        link = next((row for row in links if row.get("linkId") == link_id), {"linkId": link_id})
        return await self._share_revoke(msg, lang, link)

    def _chat_kind(self, b: Binding) -> str:
        return self._kind_at(b.location())

    def _kind_at(self, loc: Location) -> str:
        """"direct" or "group" as the chat was remembered; "" when never seen."""
        adapter = self._adapters.get((loc.platform, loc.account))
        if adapter is None:
            return ""
        return next((str(c["kind"]) for c in self.store.chats(loc.platform, _bot_key(adapter))
                     if c["chat_id"] == loc.chat_id), "")

    def _for_chat(self, loc: Location, text: str) -> str:
        """``text`` as ``loc`` may see it: a share link whole only in a known direct chat,
        cut to its first characters (key dropped) anywhere else, unknown chats included."""
        masked = share_cmds.mask_links(text)
        if masked == text or self._kind_at(loc) == "direct":
            return text
        return masked

    def _caption_for(self, loc: Location, card: report.Caption) -> report.Caption:
        return report.Caption(self._for_chat(loc, card.title), self._for_chat(loc, card.summary),
                              self._for_chat(loc, card.info))

    def _share_targets(self, pane_id: str, chat_id: str = "") -> list[Location]:
        """Where a share notice goes: only ever a bound direct chat. The one the creator
        picked (``chat_id``, a ``Location.key()``) when given, else the creating pane's;
        nothing when that chat is not a bound direct chat or there is no pane."""
        targets: dict[str, Location] = {}
        for b in self.store.bindings():
            key = b.location().key()
            if (key == chat_id if chat_id else bool(pane_id) and b.pane_id == pane_id) \
                    and self._chat_kind(b) == "direct":
                targets.setdefault(key, b.location())
        return list(targets.values())

    def share_targets(self) -> dict[str, Any]:
        """The chats a new link can be sent to (``channels.share_targets``): every bound
        direct chat once, ``chatId`` being what ``notify_link_created`` takes back. Empty
        without Navide Cloud, read from the link state alone."""
        from .. import server_link

        if server_link.link_state() != server_link.STATE_CONNECTED:
            return {"ok": True, "chats": []}
        chats: dict[str, dict[str, str]] = {}
        for b in self.store.bindings():
            if b.location().key() not in chats and self._chat_kind(b) == "direct":
                chats[b.location().key()] = {"chatId": b.location().key(), "platform": b.platform,
                                             "name": b.title or b.chat_id}
        return {"ok": True, "chats": list(chats.values())}

    async def _share_notice(self, loc: Location, text: str) -> None:
        try:
            await self.mirror.send(loc, text)
        except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
            log.warning("channels: a share-link notice to %s failed: %s", loc.platform,
                        share_cmds.mask_links(str(exc)))

    async def find_change_chat(self, actor: dict[str, Any],
                               prefer: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Where the card of a request no chat asked for goes: ``prefer`` (the chat
        the instruction came from), else a chat bound to the pane that asked, else
        to the pane above it (and up); else, when one of those is bound to a
        main bot's group, the main bot's direct chat that last had a message in.
        Each is taken only as a card chat (:meth:`_card_chat`). No other chat:
        only a related one takes the card (2026-12-17: a pane no chat was bound
        to sent its card to another project's chat).

        The chat the instruction came from may be any bot's: the user is in it.
        A pane's chat (or the one above's) is taken only on the main bot: a pane
        can be bound to a client's bot, whose direct chat is the client's, and no
        bot is marked as the user's own -- Navide does not sort people into
        owners, so the main bot is the one bot known to be the user's. None:
        only the window shows it, as for an outside tool, which has no pane. A
        pairing knock (actor kind "chat") has no pane either: the main bot's
        chat that last had a message in.

        Asked from a chat (``prefer``), the card stays on that chat's platform:
        only its main bot's direct chats, never another platform's (2026-12-17,
        the user's choice). With no ``prefer``, any platform's, as in 0.2.57.
        An instruction given in a group (``sender_id``: by whom) is asked in that
        person's own direct chat with the same bot."""
        platform = str(prefer.get("channel") or "") if prefer else ""
        if platform:
            at = Location(platform, str(prefer.get("account") or DEFAULT_ACCOUNT),
                          str(prefer.get("chat_id") or ""), str(prefer.get("thread_id") or ""))
            if self._card_chat(at):
                return dict(prefer)
            adapter = self._adapters.get((at.platform, at.account))
            for c in self.store.chats(at.platform, _bot_key(adapter)) if adapter and prefer.get("sender_id") else []:
                own = Location(at.platform, at.account, c["chat_id"], "")
                if _direct_sender(at.platform, c) == str(prefer["sender_id"]) and self._card_chat(own):
                    return {**prefer, "chat_id": own.chat_id, "thread_id": ""}
        mains = [b for b in self._main_bot_chats()
                 if (not platform or b.platform == platform) and self._card_chat(b.location())]
        directory = {str(p.get("pane_id") or ""): p for p in self._seams.pane_directory()}
        cur = str(actor.get("pane_id") or "") if actor.get("kind") == "pane" else ""
        seen: set[str] = set()
        in_group = False  # a main bot's group is bound up the chain
        while cur and cur not in seen:
            seen.add(cur)
            mine = next((b for b in mains if self._seams.resolve_pane(b.pane_id) == cur), None)
            if mine is not None:
                return self._chat_ref(mine)
            in_group = in_group or any(b.account == DEFAULT_ACCOUNT and self._seams.resolve_pane(b.pane_id) == cur
                                       and self._chat_kind(b) == "group" for b in self.store.bindings())
            cur = str((directory.get(cur) or {}).get("spawned_by") or "")
        # A chat's own knock (someone asking a bot to let them in) belongs to no pane;
        # a pane bound to a main bot's group, where the card cannot go, is that bot's.
        # Either: the main bot's direct chat that last had a message in, as in 0.2.57.
        if (actor.get("kind") != "chat" and not in_group) or not mains:
            return None

        def recency(b: Binding) -> int:
            """Lower is more recent: store.chats lists the latest message in first."""
            adapter = self._adapters.get((b.platform, b.account))
            ids = [c["chat_id"] for c in self.store.chats(b.platform, _bot_key(adapter))] if adapter else []
            return ids.index(b.chat_id) if b.chat_id in ids else len(ids)

        return self._chat_ref(min(mains, key=recency))

    def _card_chat(self, loc: Location) -> bool:
        """Whether a change card may go to ``loc``: a direct chat, with someone on the
        bot's allowed list, on a platform whose card buttons can be pressed. Who the
        chat is with is :func:`_direct_sender`; one whose sender is unknown takes no card."""
        adapter = self._adapters.get((loc.platform, loc.account))
        if adapter is None or not adapter.capabilities.buttons:
            return False
        chat = next((c for c in self.store.chats(loc.platform, _bot_key(adapter))
                     if c["chat_id"] == loc.chat_id), None)
        who = _direct_sender(loc.platform, chat) if chat is not None else ""
        return bool(who) and self.gate.is_allowed(loc.platform, who, loc.account)

    def main_bot_name(self, chat_ref: dict[str, Any]) -> str:
        """The main bot's name when ``chat_ref`` is a direct chat of it that a card may
        go to (as :meth:`find_change_chat` takes one); "" for any other bot, or unnamed."""
        platform, account = str(chat_ref.get("channel") or ""), str(chat_ref.get("account") or DEFAULT_ACCOUNT)
        at = Location(platform, account, str(chat_ref.get("chat_id") or ""))
        if account != DEFAULT_ACCOUNT or not self._card_chat(at):
            return ""
        _state, name = self.bot_login_states().get(f"{platform}:{account}", (None, account))
        return "" if name == account else name

    @staticmethod
    def _chat_ref(b: Binding) -> dict[str, Any]:
        return {"channel": b.platform, "account": b.account, "chat_id": b.chat_id, "thread_id": b.thread_id}

    def _main_bot_chats(self) -> list[Binding]:
        """Where a notice about no one pane goes: the direct chats of the main bot
        (account "default") only, never every bot. Each bot is bound to one project,
        some to a client's, and a direct chat is not always the user's (2026-11-25: a
        pane's MCP notice reached every bot, client bots included). None: not sent."""
        seen: set[str] = set()
        out: list[Binding] = []
        for b in self.store.bindings():
            key = b.location().key()
            if b.account == DEFAULT_ACCOUNT and key not in seen and self._chat_kind(b) == "direct":
                seen.add(key)
                out.append(b)
        return out

    def _chat_adapter(self, chat_ref: dict[str, Any]) -> Any:
        return self._adapters.get((str(chat_ref.get("channel") or ""), str(chat_ref.get("account") or DEFAULT_ACCOUNT)))

    def takes_files(self, chat_ref: dict[str, Any]) -> bool:
        """Whether the chat a change gate ``chat_ref`` names can be sent a file."""
        return callable(getattr(self._chat_adapter(chat_ref), "send_file", None))

    async def post_text_file(self, chat_ref: dict[str, Any], text: str, filename: str) -> bool:
        """``text`` to the chat as a .txt file, redacted like every message, its
        masked spots marked in the chat's language, and cut to the platform's
        upload limit. False when it was not sent."""
        from .. import change_gate_text

        adapter = self._chat_adapter(chat_ref)
        if not callable(getattr(adapter, "send_file", None)):
            return False
        loc = Location(str(chat_ref.get("channel") or ""), str(chat_ref.get("account") or DEFAULT_ACCOUNT),
                       str(chat_ref.get("chat_id") or ""), str(chat_ref.get("thread_id") or ""))
        lang = str(chat_ref.get("lang") or await self._lang())
        data = change_gate_text.shown(redact.redact_outgoing(self._for_chat(loc, text)), lang).encode("utf-8")
        limit = int(getattr(adapter, "upload_max_bytes", 0) or 0)
        if limit and len(data) > limit:
            data = data[:limit].decode("utf-8", "ignore").encode("utf-8")
        try:
            await adapter.send_file(loc, io.BytesIO(data), filename)
        except Exception as exc:  # noqa: BLE001 — the card is in the chat either way
            log.warning("channels: a card's .txt was not sent: %s", exc)
            return False
        return True

    def _workspace_chats(self, workspace: str) -> list[Binding]:
        """The direct chats bound to a pane of ``workspace``, once each."""
        want = os.path.realpath(workspace) if workspace else ""
        seen: set[str] = set()
        out: list[Binding] = []
        for b in self.store.bindings():
            key = b.location().key()
            if not want or key in seen or self._chat_kind(b) != "direct":
                continue
            bound = self._seams.resolve_pane(b.pane_id)
            ws = self._seams.pane_workspace(bound) if bound else ""
            if ws and os.path.realpath(ws) == want:
                seen.add(key)
                out.append(b)
        return out

    async def notify_plugin_paused(self, plugin_id: str, rule: str, value: float, threshold: float,
                                   detail: str) -> None:
        """Plan P5: a plugin tripped an anomaly rule and keeps running. The main bot's
        direct chat hears which rule, the number against its threshold, and gets
        Disable this plugin."""
        from ..change_gate_text import clean

        lang = await self._lang()
        text = quick_menu.text(lang, "plugins_auto_paused", id=clean(plugin_id),
                               reason=quick_menu.text(lang, f"plugins_rule_{rule}"))
        text += "\n" + notice_actions.pause_measure(lang, rule, value, threshold, detail)
        kept = quick_menu.text(lang, "plugins_auto_paused_late", id=clean(plugin_id),
                               reason=quick_menu.text(lang, f"plugins_rule_{rule}"))
        kept += "\n" + notice_actions.pause_measure(lang, rule, value, threshold, detail)
        await self._send_notice(self._main_bot_chats(), text, [notice_actions.disable_plugin_button(lang, plugin_id)],
                                "a plugin anomaly notice", kept_text=kept)

    async def notify_main_bot(self, key: str, **fields: Any) -> None:
        """A notice (channels.notices `key`) about nothing pane-bound, such as a
        webhook paused for a flood, to the main bot's direct chats in the
        user's language."""
        lang = await self._lang()
        text = notices.text(lang, key, **fields)
        for b in self._main_bot_chats():
            try:
                await self.mirror.send(b.location(), redact.redact_outgoing(text), keep=outbound.RETRY_FOR_S)
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: a main-bot notice to %s failed: %s", b.platform, exc)

    async def notify_webhook_paused(self, *, trigger_id: str, name: str, kind: str, count: int,
                                    weak_key: bool, workspace: str = "") -> int:
        """A webhook turned off for a flood of requests (webhook_service.pause_for_burst), to
        the direct chats bound to a pane of the trigger's ``workspace``, with Reopen; none:
        only the window shows it (never the main bot's). A GitHub trigger whose secret only
        file permissions protect says so, and pressing Reopen is the acknowledgement."""
        from ..change_gate_text import clean

        lang, name = await self._lang(), clean(name)
        label = notice_text.text(lang, "webhook_kind_form") if kind == "form" else {"github": "GitHub"}.get(kind, "Webhook")
        text = notices.text(lang, "webhook_burst_paused", name=name, kind=label, count=count)
        kept = notices.text(lang, "webhook_burst_paused_late", name=name, kind=label, count=count)
        if weak_key:
            text += "\n" + notice_text.text(lang, "webhook_weak_key")
            kept += "\n" + notice_text.text(lang, "webhook_weak_key_late")
        return await self._send_notice(self._workspace_chats(workspace), text,
                                       [notice_actions.reopen_button(lang, trigger_id, name)], "a webhook notice",
                                       kept_text=kept)

    def _user_dms_for(self, pane_id: str) -> list[Location]:
        """Where a notice an agent caused goes, by place, not by who the user is: the
        direct chats bound to ``pane_id`` or to the pane that opened it. None bound: no
        chat (only a related one hears it). Groups never."""
        parent = next((str(p.get("spawned_by") or "") for p in self._seams.pane_directory()
                       if str(p.get("pane_id") or "") == pane_id), "") if pane_id else ""
        want = {p for p in (pane_id, parent) if p}
        seen: set[str] = set()
        out: list[Location] = []
        for b in self.store.bindings() if want else []:
            key = b.location().key()
            if key in seen or self._chat_kind(b) != "direct" or self._seams.resolve_pane(b.pane_id) not in want:
                continue
            seen.add(key)
            out.append(b.location())
        return out

    async def notify_plan_in_review(self, pane_id: str, *, title: str, summary: str, html: bytes,
                                    stem: str) -> int:
        """An agent moved a plan to review: tell the user's direct chats (_user_dms_for), with
        the plan as a PDF where the chat takes files. Returns how many chats it reached."""
        lang = await self._lang()
        text = notices.text(lang, "plan_in_review", title=title, summary=outgoing.head(summary.strip(), 600)).rstrip()
        chats = self._user_dms_for(pane_id)
        sent = 0
        for loc in chats:
            try:
                await self.mirror.send(loc, text)
                sent += 1
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: a plan review notice to %s failed: %s", loc.platform, exc)
        takers = [(loc, a) for loc in chats
                  if callable(getattr(a := self._adapters.get((loc.platform, loc.account)), "send_file", None))]
        if not takers or not html:
            return sent
        # Masked before it is rendered: a PDF cannot be redacted afterwards.
        page = html.decode("utf-8", "replace")
        masked = await asyncio.to_thread(redact.redact_outgoing, page)
        # A page takes "<redacted>" for a tag and shows nothing.
        html = (masked if masked == page else masked.replace(redact.REDACTED, "&lt;redacted&gt;")).encode("utf-8")
        async with pdf.converted(html, self._seams.pdf_root(), self._seams.render_pdf, pdf.TIMEOUT_S) as result:
            if result.path is None:
                log.info("channels: a plan in review went without its PDF: %s", result.failure)
                return sent
            for loc, adapter in takers:
                limit = int(getattr(adapter, "upload_max_bytes", 0) or 0)
                if limit and result.size > limit:
                    continue
                try:
                    data = await asyncio.to_thread(Path(result.path).read_bytes)
                    await adapter.send_file(loc, io.BytesIO(data), f"{stem}.pdf")
                except Exception as exc:  # noqa: BLE001
                    log.warning("channels: a plan PDF to %s failed: %s", loc.platform, exc)
        return sent

    async def notify_app_error(self, code: str, message: str, *, report_key: str = "", locale: str = "",
                               pane_id: str = "") -> bool:
        """An error the app showed (an error toast) or a window main stopped reloading, to
        the main bot's direct chats; the same error at most once per APP_ERROR_REPEAT_S."""
        # The chat sees a toast's own words (cleaned) only when it is one of APP_TOAST_KEYS and
        # was shown in the chat's language; any other is told in plain words. The original
        # goes to the log only.
        from ..change_gate_text import clean

        shown = clean(redact.redact_outgoing(message), APP_ERROR_TEXT_MAX)
        if code != APP_RELOAD_GAVE_UP:
            log.info("channels: app error %s (%s): %s", code, report_key or "no key",
                     redact.redact_always(message[:2000]))
        said, where = APP_TOAST_NOTICES.get(report_key, ("", "")) if code != APP_RELOAD_GAVE_UP else ("", "")
        if where == "told":
            return False
        plain = bool(shown) and report_key in APP_TOAST_KEYS and locale == await self._lang()
        key = (code, f"{said}@{pane_id}" if where == "pane" else said or (shown if plain else ""))
        now = self._clock()
        self._app_errors = {k: t for k, t in self._app_errors.items() if now - t < APP_ERROR_REPEAT_S}
        if key in self._app_errors:
            return False
        self._app_errors[key] = now
        if code == APP_RELOAD_GAVE_UP:
            await self.notify_main_bot("app_reload_gave_up")
        elif where == "pane":
            if pane_id:
                parent = next((str(p.get("spawned_by") or "") for p in self._seams.pane_directory()
                               if str(p.get("pane_id") or "") == pane_id), "")
                await self._notify_pane_chats(notices.text(await self._lang(), said), pane_id,
                                              self._seams.pane_workspace(pane_id), parent)
        elif said:
            await self.notify_main_bot(said)
        else:
            await self.notify_main_bot("app_error", message=shown) if plain else await self.notify_main_bot(
                "app_error_unclear")
        return True

    async def notify_shipped_digest(self, text: str, workspace: str = "") -> int:
        """A workspace's daily Shipped Log digest (already masked by the plugin), to
        the direct chats bound to that workspace's panes; without a workspace, the
        main bot's. Returns how many chats it reached."""
        sent = 0
        for b in self._workspace_chats(workspace) if workspace else self._main_bot_chats():
            try:
                await self.mirror.send(b.location(), redact.redact_outgoing(text), keep=outbound.RETRY_FOR_S)
                sent += 1
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: a shipped-log digest to %s failed: %s", b.platform, exc)
        return sent

    async def notify_panes_not_recovered(self, text: str, workspace: str = "", *, closed_pane_id: str = "") -> int:
        """Panes a window could not bring back after an account switch, a restore or
        a backend restart (plan 0-2-55_72703f G4), already worded by the window in
        the user's language: to the direct chats bound to that workspace's panes;
        without a workspace, the main bot's. ``closed_pane_id`` is a pane that is gone,
        which no workspace knows any more: the direct chat bound to it hears it too.
        Returns how many chats it reached."""
        sent = 0
        chats = self._workspace_chats(workspace) if workspace else self._main_bot_chats()
        chats += [b for b in self.store.bindings()
                  if closed_pane_id and b.pane_id == closed_pane_id and self._chat_kind(b) == "direct" and b not in chats]
        for b in chats:
            try:
                await self.mirror.send(b.location(), redact.redact_outgoing(text), keep=outbound.RETRY_FOR_S)
                sent += 1
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: a pane recovery notice to %s failed: %s", b.platform, exc)
        return sent

    async def notify_schedule_not_sent(self, *, name: str, target_pane_id: str, workspace: str,
                                       wake_code: str = "", owner_pane_id: str = "", job_id: str = "",
                                       model: str = "", resets_at: str = "") -> int:
        """A scheduled message that did not reach its pane (scheduler.LiveBridge.notify_not_sent),
        in the user's language: to the chats bound to the target pane (a parked binding still
        names it) and to the owner's — its pane's chats, or the main bot's direct chats when
        the user owns the job. With ``model`` the run reached its pane but stopped at that
        model's spent quota, which resets at ``resets_at`` (ISO 8601, may be empty). Returns
        how many chats it reached."""
        from ..change_gate_text import clean

        lang, name = await self._lang(), clean(name)
        if model:
            reset = _local_reset(resets_at)
            text = (notices.text(lang, "schedule_model_quota", name=name, model=clean(model), reset=reset) if reset
                    else notices.text(lang, "schedule_model_quota_no_reset", name=name, model=clean(model)))
            sent = await self._send_notice(self._schedule_chats(target_pane_id, owner_pane_id), text, None,
                                           "a schedule model-quota notice")
            log.info("channels: schedule %r stopped at a spent %s quota on %s; told %d chat(s)",
                     name, model, target_pane_id, sent)
            return sent
        reason = (notices.text(lang, "schedule_reason_wake", code=wake_code) if wake_code
                  else notices.text(lang, "schedule_reason_gone"))
        text = notices.text(lang, "schedule_not_sent", name=name, reason=reason)
        buttons = [notice_actions.pick_pane_button(lang, job_id, name, enable=False)] if job_id else None
        sent = await self._send_notice(self._schedule_chats(target_pane_id, owner_pane_id), text, buttons,
                                       "a schedule not-sent notice",
                                       kept_text=notices.text(lang, "schedule_not_sent_late", name=name, reason=reason))
        log.info("channels: schedule %r not sent to %s (%s); told %d chat(s) of %s",
                 name, target_pane_id, wake_code or "gone", sent, workspace)
        return sent

    def _schedule_chats(self, target_pane_id: str, owner_pane_id: str) -> list[Binding]:
        """The chats a scheduled job's news reaches: those bound to its target pane (a parked
        binding still names it) and its owner's (its pane's chats, or the main bot's direct
        chats when the user owns the job), each once."""
        panes = {p for p in (target_pane_id, owner_pane_id) if p}
        chats = [b for b in self.store.bindings()
                 if b.pane_id in panes or (self._seams.resolve_pane(b.pane_id) or "") in panes]
        if not owner_pane_id:
            chats += self._main_bot_chats()
        seen: set[str] = set()
        out: list[Binding] = []
        for b in chats:
            chat = b.location().key()
            if chat not in seen:
                seen.add(chat)
                out.append(b)
        return out

    async def notify_schedule_disabled(self, *, job_id: str, name: str, target_pane_id: str,
                                       owner_pane_id: str, count: int) -> int:
        """A scheduled job turned off because its target pane stayed gone: Choose pane and
        re-enable (scheduler.LiveBridge.notify_disabled)."""
        from ..change_gate_text import clean

        lang, name = await self._lang(), clean(name)
        return await self._send_notice(
            self._schedule_chats(target_pane_id, owner_pane_id),
            notice_text.text(lang, "schedule_disabled", name=name, count=count),
            [notice_actions.pick_pane_button(lang, job_id, name, enable=True)], "a schedule disabled notice",
            kept_text=notice_text.text(lang, "schedule_disabled_late", name=name, count=count),
        )

    async def notify_schedule_runaway(self, *, job_id: str, name: str, target_pane_id: str,
                                      owner_pane_id: str, count: int) -> int:
        """A scheduled job held for starting far more often than its schedule: Re-enable."""
        from .. import scheduler
        from ..change_gate_text import clean

        lang, name = await self._lang(), clean(name)
        return await self._send_notice(
            self._schedule_chats(target_pane_id, owner_pane_id),
            notice_text.text(lang, "schedule_runaway", name=name, count=count,
                             minutes=scheduler.RUNAWAY_WINDOW_MS // 60_000, hold=scheduler.RUNAWAY_BACKOFF_MS // 60_000),
            [notice_actions.release_hold_button(lang, job_id, name)], "a schedule runaway notice",
            kept_text=notice_text.text(lang, "schedule_runaway_late", name=name, count=count,
                                       minutes=scheduler.RUNAWAY_WINDOW_MS // 60_000,
                                       hold=scheduler.RUNAWAY_BACKOFF_MS // 60_000),
        )

    async def notify_cli_switch_failed(self, pane_id: str, code: str, *, restored: bool, current: str,
                                       workspace_path: str = "", parent_pane_id: str = "") -> int:
        """A CLI switch did not happen, or its handoff did not go in: _switch_chats hear it,
        in the user's language, with the short reason for ``code``. Returns how many
        chats it reached."""
        lang = await self._lang()
        if code == "kickoff-failed" and not restored:
            # The switch happened; only the handoff did not go in.
            text = cli_menu.text(lang, "handoff_queued")
        else:
            text = cli_menu.text(lang, "restored" if restored else "refused", reason=cli_menu.reason(lang, code), current=current)
        return await self._send_notice(self._switch_chats(pane_id, workspace_path, parent_pane_id), text, None, "a CLI switch notice")

    async def notify_switch_not_back(self, pane_id: str, workspace_path: str, parent_pane_id: str, old: str, current: str,
                                     *, unsure: bool = False) -> int:
        """The CLI a pane was switched from did not start again: it stays on ``current``.
        ``unsure``: its handoff may be in already and is not sent again."""
        text = cli_menu.text(await self._lang(), "not_back_unsure" if unsure else "not_back", old=old, current=current)
        return await self._send_notice(self._switch_chats(pane_id, workspace_path, parent_pane_id), text, None, "a CLI switch notice")

    async def notify_switch_unverified(self, pane_id: str, workspace_path: str, parent_pane_id: str, label: str) -> int:
        """A pane's handoff went in late and may not have arrived."""
        text = cli_menu.text(await self._lang(), "handoff_unverified", label=label)
        return await self._send_notice(self._switch_chats(pane_id, workspace_path, parent_pane_id), text, None, "a handoff notice")

    def _switch_chats(self, pane_id: str, workspace_path: str, parent_pane_id: str) -> list[Binding]:
        """Who hears of a pane's CLI switch, the same for every word on it: the chats bound
        to the pane, or else those a pane notice reaches."""
        pane_id = self._seams.resolve_pane(pane_id) or pane_id  # a switch that failed tells with the id from before it
        chats = [b for b in self.store.bindings() if (self._seams.resolve_pane(b.pane_id) or b.pane_id) == pane_id]
        return chats or self._pane_chats(pane_id, workspace_path, parent_pane_id)

    async def notify_switch_delivered(self, pane_id: str, workspace_path: str, parent_pane_id: str, label: str) -> int:
        """The handoff the same chats heard was still waiting is in."""
        chats = self._switch_chats(pane_id, workspace_path, parent_pane_id)
        return await self._send_notice(chats, cli_menu.text(await self._lang(), "done", label=label), None, "a handoff notice")

    async def notify_switch_stalled(self, pane_id: str, name: str, workspace_path: str, parent_pane_id: str,
                                    *, screen: str, withheld: bool = False, approval: str = "") -> int:
        """A pane switched to another CLI has not taken its handoff in the first minute.
        ``screen``: the launch prompt it is stopped on, "" while it is only starting.
        ``withheld``, or a ``screen`` that may hold a sign-in (``approval``: the tool's
        approval box in it): only that it waits at the computer. Returns how many it reached."""
        chats = self._switch_chats(pane_id, workspace_path, parent_pane_id)
        if not chats:
            return 0
        lang = await self._lang()
        if withheld or login_panes.holds_sign_in_around(screen, approval):
            return await self._send_notice(chats, cli_menu.text(lang, "stopped_private", name=name), None, "a stalled switch notice")
        if not screen:
            return await self._send_notice(chats, cli_menu.text(lang, "slow_start", name=name), None, "a stalled switch notice")
        shown = self._awaiting_shown.get(pane_id)
        if shown is not None and shown.card is not None and relay.same_prompt(screen, shown.card.prompt):
            card_at = shown.card.loc.key()  # that chat has this very prompt, the others do not
            chats = [b for b in chats if b.location().key() != card_at]
        # Answered at the computer only.
        text = cli_menu.text(lang, "stopped_screen", name=name) + "\n\n" + redact.mask_emails(redact.redact_always(screen.strip()))
        return await self._send_notice(chats, text, None, "a stalled switch notice")

    async def notify_account_needs_login(self, account: str) -> None:
        """The main bot's direct chat, in the user's language: the claude
        account just switched in cannot sign in (account_switch_verify)."""
        lang = await self._lang()
        text = quick_menu.text(lang, "account_needs_login", account=account)
        for b in self._main_bot_chats():
            try:
                await self.mirror.send(b.location(), redact.redact_outgoing(text), keep=outbound.URGENT_FOR_S)
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: an account sign-in notice to %s failed: %s", b.platform, exc)

    def bot_login_states(self) -> dict[str, tuple[str | None, str]]:
        """``"platform:account"`` -> (identity_notice status, the bot's name) for every
        running bot: needs-login once the platform refused its credential, ok when
        ready, None while it is starting or recovering. Never the credential."""
        from .. import identity_notice

        out: dict[str, tuple[str | None, str]] = {}
        accounts = self.store.accounts()
        for (platform, account), adapter in self._adapters.items():
            lifecycle = adapter.status.lifecycle
            state = (identity_notice.NEEDS_LOGIN if lifecycle == "blocked"
                     else identity_notice.OK if lifecycle == "ready" else None)
            name = str(((accounts.get((platform, account)) or {}).get("config") or {}).get("name") or "")
            out[f"{platform}:{account}"] = (state, name or adapter.status.identity or account)
        return out

    async def notify_identity(self, kind: str, status: str, *, label: str = "", platform: str = "",
                              days: int | None = None, relogin: tuple[str, str] | None = None) -> None:
        """The main bot's direct chat, in the user's language: a sign-in lapsed
        (identity_notice). States and names only. ``relogin`` (agent, profile id)
        adds a button that opens that account's sign-in in the Navide window."""
        lang = await self._lang()
        text = quick_menu.text(lang, f"identity_{kind}_{status.replace('-', '_')}",
                               name=label, platform=platform, days=days if days is not None else "")
        buttons = None
        if relogin is not None:
            data = f"{RELOGIN_CALLBACK_PREFIX}{relogin[0]}:{relogin[1]}"
            if len(data.encode("utf-8")) <= 64:  # Telegram's callback_data limit
                buttons = [(quick_menu.text(lang, "identity_relogin_button"), data)]
        for b in self._main_bot_chats():
            try:
                if buttons:
                    await self.mirror.send(b.location(), redact.redact_outgoing(text), buttons=buttons)
                else:
                    # An account's state an hour on is likely stale: told soon or not at all.
                    await self.mirror.send(b.location(), redact.redact_outgoing(text), keep=outbound.URGENT_FOR_S)
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: a sign-in notice to %s failed: %s", b.platform, exc)

    async def notify_mcp_endpoint_down(self) -> None:
        """The main bot's direct chat, in the user's language: Navide's own MCP
        endpoint stopped answering and the automatic MCP restart did not bring it
        back (mcp_server.health). A notice about no one pane: _main_bot_chats."""
        lang = await self._lang()
        await self._send_notice(self._main_bot_chats(), quick_menu.text(lang, "mcp_endpoint_down"),
                                [notice_actions.restart_tools_button(lang)], "an MCP endpoint notice",
                                keep=outbound.URGENT_FOR_S, kept_text=quick_menu.text(lang, "mcp_endpoint_down_late"))

    async def notify_app_unresponsive(self, minutes: int) -> None:
        """The main bot's direct chat, in the user's language: the app's main
        process stopped beating, most likely suspended by macOS (app_heartbeat).
        A notice about no one pane: _main_bot_chats."""
        lang = await self._lang()
        text = quick_menu.text(lang, "app_unresponsive", minutes=minutes)
        panes = await self._reclaimable_lines()
        if panes:
            text += "\n\n" + quick_menu.text(lang, "app_unresponsive_reclaimable", panes=panes)
        for b in self._main_bot_chats():
            try:
                await self.mirror.send(b.location(), redact.redact_outgoing(text), keep=outbound.URGENT_FOR_S)
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: an unresponsive-app notice to %s failed: %s", b.platform, exc)

    async def _reclaimable_lines(self) -> str:
        """The panes the user could reclaim to free memory, one line each; "" when none."""
        from .. import resource_monitor

        try:
            rows = await asyncio.to_thread(resource_monitor.reclaimable_panes)
        except Exception as exc:  # noqa: BLE001 — the notice goes out without the list
            log.warning("channels: listing reclaimable panes failed: %s", exc)
            return ""
        return _pane_lines(rows[:10])

    async def notify_resource_critical(self, sample: dict[str, Any], panes: list[dict[str, Any]]) -> None:
        """The main bot's direct chats, in the user's language: the machine is about to run
        out of memory (resource_monitor, S5). The heaviest panes, and a button that reclaims
        the idle ones only when pressed. A notice about no one pane: _main_bot_chats."""
        lang = await self._lang()
        text = quick_menu.text(
            lang, "resource_critical",
            available=_size(sample.get("available_bytes")), total=_size(sample.get("total_bytes")),
            swap=_size(sample.get("swap_used_bytes")),
            load="-" if sample.get("load1") is None else f"{sample['load1']:.0f}",
            panes=_pane_lines(panes) or "-",
        )
        buttons = [(quick_menu.text(lang, "resource_reclaim_button"), RESOURCE_RECLAIM_CALLBACK)]
        for b in self._main_bot_chats():
            try:
                loc = b.location()
                ids = await self.mirror.send(loc, redact.redact_outgoing(text), buttons=buttons)
                if ids:
                    self._reclaim_notices[loc.key()] = (ids[-1], redact.redact_outgoing(text))
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: a critical-memory notice to %s failed: %s", b.platform, exc)

    async def notify_disk_low(self, disk: dict[str, Any], folders: list[dict[str, Any]]) -> None:
        """The main bot's direct chats, in the user's language: a disk Navide works on is
        running out of space (disk_monitor), with the temp folders that grew the most.
        Advisory: nothing is deleted. A notice about no one pane: _main_bot_chats."""
        lang = await self._lang()
        text = quick_menu.text(
            lang, "disk_low", path=disk.get("path") or "-", free=_size(disk.get("free_bytes")),
            total=_size(disk.get("total_bytes")), threshold=_size(disk.get("threshold_bytes")),
        )
        if folders:
            lines = "\n".join(f"• {f.get('path') or f.get('name')} +{_size(f.get('grew'))}" for f in folders)
            text += "\n" + quick_menu.text(lang, "disk_low_growth", folders=lines)
        for b in self._main_bot_chats():
            try:
                await self.mirror.send(b.location(), redact.redact_outgoing(text), keep=outbound.URGENT_FOR_S)
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: a low-disk notice to %s failed: %s", b.platform, exc)

    async def notify_disk_recovered(self, disk: dict[str, Any]) -> None:
        """The main bot's direct chats: a disk notify_disk_low told about has room again."""
        lang = await self._lang()
        text = quick_menu.text(lang, "disk_recovered", path=disk.get("path") or "-",
                               free=_size(disk.get("free_bytes")))
        for b in self._main_bot_chats():
            try:
                await self.mirror.send(b.location(), redact.redact_outgoing(text), keep=outbound.URGENT_FOR_S)
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: a disk-recovered notice to %s failed: %s", b.platform, exc)

    def _from_allowed_dm(self, msg: InboundMessage) -> bool:
        """Whether ``msg`` is a direct message, through any bot, from a sender on
        that bot's allowlist, on a platform whose sender can be trusted: the same rule
        as ``counts_as_user`` (an iMessage SMS number can be forged). Group chats never
        qualify."""
        return self.counts_as_user(msg)

    async def _relogin_press(self, msg: InboundMessage, target: str) -> None:
        """Open the sign-in of the account a notice named, in the Navide window
        (identity_notice.request_sign_in). The user finishes it in the browser."""
        from .. import identity_notice

        lang = await self._lang()
        agent, _, profile_id = target.partition(":")
        opened = await identity_notice.request_sign_in(agent, profile_id) if agent and profile_id else False
        if not opened and not identity_notice.account_known(agent, profile_id):
            key = "identity_relogin_no_account"  # removed since the notice: no window would help
        else:
            key = "identity_relogin_started" if opened else "identity_relogin_no_window"
        await self._reply(msg, quick_menu.text(lang, key))

    async def notify_update_ready(self, version: str) -> None:
        """The main bot's direct chats: an update is downloaded, with a button that
        restarts to install it (app_update). A notice about no one pane: _main_bot_chats."""
        lang = await self._lang()
        buttons = [(notices.text(lang, "update_install_button"), UPDATE_INSTALL_CALLBACK)]
        for b in self._main_bot_chats():
            try:
                await self.mirror.send(b.location(), notices.text(lang, "update_ready", version=version),
                                       buttons=buttons)
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: an update notice to %s failed: %s", b.platform, exc)

    async def notify_update_available(self, version: str) -> None:
        """The main bot's direct chats: a minor or major update is out but not downloaded
        (only patch releases download on their own), with a Download button."""
        lang = await self._lang()
        await self._send_notice(self._main_bot_chats(), notice_text.text(lang, "update_offer", version=version),
                                [notice_actions.download_button(lang, version)], "an update offer")

    async def notify_update_done(self, version: str, back: int, total: int,
                                 problems: list[tuple[str, str, str]],
                                 resumed: list[str] | None = None) -> None:
        """After an update restart: the new version, how many of the panes open before
        it came back and which, and why each of the others did not."""
        lang = await self._lang()
        lines = [notices.text(lang, "update_done", version=version)] if version else []
        if total:
            lines.append(notices.text(lang, "update_panes_back", back=back, total=total))
        if resumed:
            sep = "、" if lang in ("zh-TW", "zh-CN", "ja-JP") else ", "
            lines.append(notices.text(lang, "update_panes_resumed", names=sep.join(resumed)))
        for name, reason, detail in problems:
            why = notices.text(lang, f"update_reason_{reason}")
            if detail:
                why = f"{why} ({detail})"
            lines.append(notices.text(lang, "update_pane_problem", name=name, reason=why))
        text = redact.redact_outgoing("\n".join(lines))
        for b in self._main_bot_chats():
            try:
                await self.mirror.send(b.location(), text)
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: an update report to %s failed: %s", b.platform, exc)

    async def notify_update_blocked(self, windows: list[str]) -> None:
        """The install asked for from a chat did not take the app down: Give up and retry
        installs anyway, and the card says unsaved plugin work in those windows is lost."""
        from ..change_gate_text import clean

        lang = await self._lang()
        await self._send_notice(self._main_bot_chats(),
                                notices.text(lang, "update_blocked", windows=", ".join(clean(w) for w in windows) or "Navide"),
                                [notice_actions.force_install_button(lang)], "an update notice")

    async def _update_install(self, msg: InboundMessage) -> None:
        """Restart to update when an update is downloaded; otherwise say where it stands."""
        from .. import agent_messaging

        lang = await self._lang()
        state = app_update.current_state()
        if state is None:
            await self._reply(msg, notices.text(lang, "update_no_app"))
            return
        status = state.get("status")
        current = str(state.get("currentVersion") or "")
        available = str(state.get("availableVersion") or "")
        if status != "downloaded":
            key = {"checking": "update_checking", "available": "update_available",
                   "downloading": "update_downloading", "installing": "update_installing",
                   "error": "update_error", "unsupported": "update_unsupported"}.get(str(status), "update_none")
            await self._reply(msg, notices.text(lang, key, version=available or current),
                              [notice_actions.retry_button(lang)] if status == "error" else None)
            return
        registered = agent_messaging.list_panes()
        busy = [p.qualified_name or p.name for p in registered if p.busy]
        text = notices.text(lang, "update_restarting", version=available)
        if busy:
            text += "\n" + notices.text(lang, "update_restarting_busy", panes=", ".join(busy))
        await self._reply(msg, redact.redact_outgoing(text))
        app_update.remember_request(current, [{"name": p.name, "workspace": p.workspace_path} for p in registered if p.realized])
        result = await app_update.request_install()
        if result.get("ok"):
            return
        app_update.forget_request()
        if result.get("error") == "no-host":
            await self._reply(msg, notices.text(lang, "update_no_app"))
            return
        after = result.get("state") if isinstance(result.get("state"), dict) else {}
        if after.get("status") == "installing":
            await self._reply(msg, notices.text(lang, "update_installing"))
        else:
            await self._reply(msg, notices.text(lang, "update_error"), [notice_actions.retry_button(lang)])

    async def _resource_reclaim_edit(self, msg: InboundMessage, question: str, rows: list) -> bool:
        """Show this chat's critical-memory notice with ``question`` under it and ``rows`` as
        its buttons ("" and the notice's own button put it back). False when there is no
        such notice to edit, or the edit failed."""
        loc = Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)
        notice = self._reclaim_notices.get(loc.key())
        adapter = self._adapters.get((msg.platform, msg.account))
        if notice is None or adapter is None or not hasattr(adapter, "edit_menu"):
            return False
        message_id, text = notice
        body = f"{text}\n\n{question}" if question else text
        try:
            await adapter.edit_menu(loc, message_id, redact.redact_outgoing(self._for_chat(loc, body)), rows)
        except Exception as exc:  # noqa: BLE001 — asked in a new message instead
            log.warning("channels: editing the critical-memory notice on %s failed: %s", msg.platform, exc)
            return False
        return True

    async def _resource_reclaim_ask(self, msg: InboundMessage) -> None:
        """The notice's button: ask "close N idle panes now?" in place; nothing is reclaimed."""
        from .. import resource_monitor

        lang = await self._lang()
        out = await resource_monitor.reclaim_now_count(f"chat:{msg.platform}")
        if not out.get("ok"):
            if out.get("error") == "unavailable":
                await self._reply(msg, quick_menu.text(lang, "resource_reclaim_unavailable"))
            else:
                await self._reply(msg, quick_menu.text(lang, "resource_reclaim_failed"))
            return
        count = int(out.get("count") or 0)
        if count == 0:
            await self._reply(msg, _with_skipped(lang, quick_menu.text(lang, "resource_reclaim_none"), out))
            return
        question = quick_menu.text(lang, "resource_reclaim_confirm_one" if count == 1 else "resource_reclaim_confirm",
                                   count=count)
        buttons = [(quick_menu.text(lang, "resource_reclaim_yes"), RESOURCE_RECLAIM_YES_CALLBACK),
                   (quick_menu.text(lang, "resource_reclaim_no"), RESOURCE_RECLAIM_NO_CALLBACK)]
        if not await self._resource_reclaim_edit(msg, question, [buttons]):
            await self._reply(msg, question, buttons)

    async def _resource_reclaim_answer(self, msg: InboundMessage, ok: bool) -> None:
        """OK or Cancel on the question. OK reclaims: once panes were reclaimed the notice
        says so and keeps no button; otherwise (and on Cancel) it gets its button back."""
        lang = await self._lang()
        button = [[(quick_menu.text(lang, "resource_reclaim_button"), RESOURCE_RECLAIM_CALLBACK)]]
        if not ok:
            if not await self._resource_reclaim_edit(msg, "", button):
                await self._reply(msg, quick_menu.text(lang, "resource_reclaim_cancelled"))
            return
        text, done = await self._resource_reclaim_press(msg)
        if done:
            if not await self._resource_reclaim_edit(msg, text, []):
                await self._reply(msg, text)
            self._reclaim_notices.pop(Location(msg.platform, msg.account, msg.chat_id, msg.thread_id).key(), None)
            return
        await self._resource_reclaim_edit(msg, "", button)
        await self._reply(msg, text)

    async def _resource_reclaim_press(self, msg: InboundMessage) -> tuple[str, bool]:
        """Reclaim the idle panes now: what the chat is told, and whether any were."""
        from .. import resource_monitor

        lang = await self._lang()
        result = await resource_monitor.reclaim_idle(f"chat:{msg.platform}")
        names = [str(n) for n in result.get("names") or []]
        if result.get("ok") and names:
            return _with_skipped(
                lang, quick_menu.text(lang, "resource_reclaimed", count=len(names), names=", ".join(names)), result,
            ), True
        if result.get("ok"):
            return _with_skipped(lang, quick_menu.text(lang, "resource_reclaim_none"), result), False
        if result.get("error") == "unavailable":
            return quick_menu.text(lang, "resource_reclaim_unavailable"), False
        # Its reason is the reclaimer's own word ("busy") or an exception's text: never shown.
        key = "resource_reclaim_busy" if result.get("error") == "busy" else "resource_reclaim_failed"
        return quick_menu.text(lang, key), False

    async def notify_mcp_never_connected(self, pane: str, pane_id: str = "", workspace_path: str = "",
                                         parent_pane_id: str = "") -> None:
        """Each bound direct chat of the pane, its workspace or the pane that opened it
        once, in the user's language: a pane's CLI never reached Navide's tool server
        and Navide's automatic reconnects all failed (mcp_connect_watch.sweep_given_up)."""
        await self._notify_mcp_connection("mcp_never_connected", pane, pane_id, workspace_path, parent_pane_id)

    async def notify_mcp_disconnected(self, pane: str, pane_id: str = "", workspace_path: str = "",
                                      parent_pane_id: str = "") -> None:
        """The same, for a pane's CLI that was connected, lost the connection and
        could not be reconnected automatically either."""
        await self._notify_mcp_connection("mcp_disconnected", pane, pane_id, workspace_path, parent_pane_id)

    async def _notify_mcp_connection(self, key: str, pane: str, pane_id: str, workspace_path: str,
                                     parent_pane_id: str) -> None:
        # A pane-level event: only chats bound to that pane, to a pane of its workspace or
        # to its direct parent (2026-11-23: one stuck pane told every client's bot). None
        # of them, no chat notice; the window still badges and toasts the pane.
        from ..change_gate_text import clean

        lang, pane = await self._lang(), clean(pane)
        buttons = [notice_actions.reconnect_button(lang, pane_id, workspace_path, pane)] if pane_id else None
        # A lost connection lasts, so a failed notice of it is sent again within the hour as
        # its words without the button (a never-connected one is told again by its sweep).
        late = {"keep": outbound.URGENT_FOR_S, "kept_text": quick_menu.text(lang, "mcp_disconnected_late", pane=pane)} \
            if key == "mcp_disconnected" else {}
        await self._notify_pane_chats(quick_menu.text(lang, key, pane=pane), pane_id, workspace_path,
                                      parent_pane_id, buttons, **late)

    async def _notify_pane_chats(self, text: str, pane_id: str, workspace_path: str, parent_pane_id: str,
                                 buttons: list[tuple[str, str]] | None = None, *,
                                 keep: float = outbound.RETRY_FOR_S, kept_text: str = "") -> int:
        """Returns how many chats it reached."""
        chats = self._pane_chats(pane_id, workspace_path, parent_pane_id)
        return await self._send_notice(chats, text, buttons, "a pane notice", keep=keep, kept_text=kept_text)

    def _pane_chats(self, pane_id: str, workspace_path: str, parent_pane_id: str) -> list[Binding]:
        """The direct chats bound to the pane, its commander or its workspace, each once."""
        parent = self._seams.resolve_pane(parent_pane_id) if parent_pane_id else ""
        seen: set[str] = set()
        chats: list[Binding] = []
        for b in self.store.bindings():
            chat = b.location().key()
            if chat in seen or self._chat_kind(b) != "direct":
                continue
            bound = self._seams.resolve_pane(b.pane_id)
            if not bound or not ((pane_id and bound == pane_id) or (parent and bound == parent)
                                 or (workspace_path and self._seams.pane_workspace(bound) == workspace_path)):
                continue
            seen.add(chat)
            chats.append(b)
        return chats

    def pane_chats_are_one_person(self, pane_id: str, workspace_path: str, parent_pane_id: str) -> bool:
        """Whether everyone a pane's notice goes to is one account of one platform; False
        when that is not known of any of them."""
        people = {(b.platform, next((c["sender_id"] for c in self.store.chats(b.platform, _bot_key(self._adapters[(b.platform, b.account)]))
                                     if c["chat_id"] == b.chat_id), ""))
                  for b in self._pane_chats(pane_id, workspace_path, parent_pane_id)}
        return len(people) == 1 and all(sender for _platform, sender in people)

    async def _send_notice(self, chats: list[Binding], text: str, buttons: list[tuple[str, str]] | None,
                           what: str, *, keep: float = outbound.RETRY_FOR_S, kept_text: str = "") -> int:
        """Send one notice (masked) to each of ``chats``, with ``buttons`` when given; one
        without buttons that does not go out is sent again for ``keep`` seconds (mirror.send).
        One with buttons is never sent again as itself: given ``kept_text`` (its words without
        pointing at a button), that is sent again instead, without the buttons.
        Returns how many it reached."""
        text = redact.redact_outgoing(text)
        sent = 0
        for b in chats:
            try:
                if buttons:
                    await self.mirror.send(b.location(), text, buttons=buttons, keep=keep)
                else:
                    await self.mirror.send(b.location(), text, keep=keep)
                sent += 1
            except Exception as exc:  # noqa: BLE001 — one chat failing must not stop the others
                log.warning("channels: %s to %s failed: %s", what, b.platform, exc)
                if buttons and kept_text and keep > 0:
                    loc = b.location()
                    self.outbound.keep(loc, redact.redact_outgoing(self._for_chat(loc, kept_text)), keep_for=keep)
        return sent

    async def notify_routing_fallback(self, pane: str, pane_id: str, workspace_path: str, parent_pane_id: str,
                                      *, category: str, used: str, skipped: list[dict]) -> None:
        """A pane opened by task routing on a backup pick: the same chats an MCP
        connection notice reaches hear which CLI it used and which picks it passed."""
        names = ", ".join(dict.fromkeys(str(s.get("agent") or "") for s in skipped if s.get("agent")))
        await self._notify_pane_chats(quick_menu.text(
            await self._lang(), "routing_fallback",
            pane=pane, category=category, used=used, skipped=names,
        ), pane_id, workspace_path, parent_pane_id)

    def _direct_chats(self, pane_ids: list[str]) -> list[Location]:
        """The direct chats bound to those panes, each once. Read before the first send: a
        pane that is reopened meanwhile gets a new id, and its chat would no longer match."""
        now = {self._seams.resolve_pane(p) for p in pane_ids} - {""}
        return list({b.location().key(): b.location() for b in self.store.bindings()
                     if self._seams.resolve_pane(b.pane_id) in now and self._chat_kind(b) == "direct"}.values())

    async def notify_failover_switch(self, *, agent_key: str, pane_ids: list[str], from_id: str,
                                     from_label: str, to_id: str, to_label: str,
                                     needs_login: bool = False, from_builtin: bool = False,
                                     to_builtin: bool = False, on_key: bool = False) -> int:
        """An automatic quota switch (plan agent-0-2-42_3f728e P3): once per bound direct
        chat whose pane was moved by the switch. Where the chat has
        buttons, a claude switch carries "switch back": a one-row /account menu, so the
        press goes the /account way (owner and chat checked, the active account
        re-checked by the window, written to account_switch_log). Any other chat with an
        open run on a moved pane (a group, say) hears one "carrying on" line instead.
        Returns the chats told."""
        # Only the panes the switch moved: "runs that CLI" reached every bot.
        chats = self._direct_chats(pane_ids)
        runs = [pending for pane_id, pending in self._pending.items() if pane_id in pane_ids]
        lang = await self._lang()
        from_row = account_menu.AccountRow(id=from_id, label=account_menu.mask_email(from_label or from_id),
                                           builtin=from_builtin)
        to_row = account_menu.AccountRow(id=to_id, label=account_menu.mask_email(to_label or to_id),
                                         builtin=to_builtin, active=True)
        shown_from, shown_to = from_row.name(lang), to_row.name(lang)
        body = account_menu.text(lang, "failover_needs_login" if needs_login else "failover_done",
                                 to=shown_to, **{"from": shown_from})
        if on_key:  # it charges from now on; the key is not named
            body = account_menu.text(lang, "failover_on_key", agent=agent_key.capitalize())
        told = 0
        heard: set[str] = set()  # chats the switch notice reached
        for loc in chats:
            adapter = self._adapters.get((loc.platform, loc.account))
            if adapter is None:
                continue
            buttons = None
            if (agent_key == account_menu.SWITCH_AGENT and not needs_login and adapter.capabilities.buttons
                    and loc.platform == "telegram"):
                # A Telegram direct chat's id is its one person's id: the menu's owner.
                # It lasts as long as the other notice buttons: a press is re-checked against
                # the live account, so after a later switch it only says it is out of date.
                menu = self.accounts.create(
                    location_key=loc.key(), sender_id=loc.chat_id, lang=lang, agent_key=agent_key,
                    active_id=to_id,
                    rows=[from_row, to_row], ttl=notice_buttons.TTL_S,
                )
                rows = self.accounts.render_single(menu, from_id, account_menu.text(lang, "switch_back", to=shown_from))
                buttons = [row[0] for row in rows]
            if await self._notice(adapter, loc, redact.redact_outgoing(body), buttons=buttons):
                told += 1
                heard.add(loc.key())
        if needs_login:
            return told
        # Every other chat with an open run on a moved pane (a group, say) hears it carries
        # on: the correction of a "wait for the reset" it may have been told. It names no
        # account: a group's members are not the account's owner.
        line = body if on_key else account_menu.text(lang, "failover_carry_on")  # a key charges: said here too
        for pending in [p for p in self._pending.values() if p in runs]:
            pending.limit_noticed = False
            pending.limit_deferred = 0
            loc = pending.loc
            if loc.key() in heard:
                continue
            adapter = self._adapters.get((loc.platform, loc.account))
            if adapter is not None and await self._notice(adapter, loc, line):
                told += 1
                heard.add(loc.key())
        return told

    async def notify_on_key(self, *, agent_key: str, pane_ids: list[str], told: set[str]) -> int:
        """Panes whose subscription ran out go on by an API key, which charges: once per
        bound direct chat of those panes. ``told`` holds the chats that heard it already.
        A group is not told: its members are not the account's owner. Returns the chats told."""
        chats = self._direct_chats(pane_ids)
        body = account_menu.text(await self._lang(), "failover_on_key", agent=agent_key.capitalize())
        sent = 0
        for loc in chats:
            adapter = self._adapters.get((loc.platform, loc.account))
            if adapter is None or loc.key() in told:
                continue
            told.add(loc.key())
            if await self._notice(adapter, loc, redact.redact_outgoing(body)):
                sent += 1
            else:
                told.discard(loc.key())
        return sent

    def spent_notice_wait(self, agent_key: str, at: float) -> float | None:
        """Seconds until the chats that could not hear the last notice yet may."""
        held = self._spent_held.get(agent_key)
        return min(held.values()) - at if held else None

    def _spent_full(self, chat: tuple[str, str, str], spent_round: str) -> bool:
        """The chat had all the notices there are of this running out."""
        from ..quota_failover import SPENT_REMINDERS_MAX

        return self._spent_count.get((chat, spent_round), 0) > SPENT_REMINDERS_MAX

    def _spent_chats(self, agent_key: str, pane_ids: list[str], first_pane: str,
                     ) -> list[tuple[tuple[str, str, str], Location, set[str]]]:
        """The bound direct chats with a pane of ``pane_ids``, each once whatever its
        topics: the chat, where to post and every pane bound there. Posted where the last
        notice went, else in the topic of ``first_pane``, else in the first."""
        chats: dict[tuple[str, str, str], list[tuple[str, Location]]] = {}
        for b in self.store.bindings():
            pane_id = self._seams.resolve_pane(b.pane_id)
            if pane_id and self._chat_kind(b) == "direct":
                chats.setdefault(_chat_of(b.location()), []).append((pane_id, b.location()))
        named = set(pane_ids)
        found = []
        for chat, bound in chats.items():
            places = [(pane_id, loc) for pane_id, loc in bound if pane_id in named]
            if not places:
                continue
            topic = self._spent_topic.get((chat, agent_key))
            place = next((loc for _, loc in places if loc.key() == topic), None) \
                or next((loc for pane_id, loc in places if pane_id == first_pane), places[0][1])
            found.append((chat, place, {pane_id for pane_id, _ in bound}))
        return found

    async def _tell_spent(self, chat: tuple[str, str, str], loc: Location, agent_key: str, body: str, *,
                          at: float | None, only: dict[tuple[str, str, str], float] | None = None,
                          rounds: Sequence[str] = (), given_up_at: float | None = None,
                          force: bool = False, joined: bool = False, beside: bool = False) -> bool:
        """Post ``body``, with "switch account" where the chat has buttons. ``at``: a chat
        that heard one less than SPENT_NOTICE_GAP_S before is held back until then, one
        that could not be reached gets it that much later, SPENT_RETRIES_MAX times
        (None = neither). ``only``: the chats that wait. ``rounds``: what it is counted
        for. ``given_up_at``: a switch was, then; no chat waits longer than the gap for
        that. ``force``: do not wait for the next try. ``joined``: a forced one said this
        too. ``beside``: neither held back nor holding others back."""
        from ..quota_failover import SPENT_NOTICE_GAP_S, SPENT_RETRIES_MAX

        adapter = self._adapters.get((loc.platform, loc.account))
        if adapter is None or (only is not None and chat not in only):
            return False
        key = (chat, agent_key)
        last, topic = self._spent_last.get(chat), self._spent_topic.get(key)
        held = self._spent_held.setdefault(agent_key, {})
        if at is not None:
            if joined and self._spent_at.get(key) == at:
                return False
            due = only[chat] if only is not None and not force else at
            if last is not None and not beside:
                free = last + SPENT_NOTICE_GAP_S
                due = max(due, free if given_up_at is None else min(free, given_up_at + SPENT_NOTICE_GAP_S))
            if due > at:
                held[chat] = min(due, held.get(chat, due))
                return False
            held.pop(chat, None)
            if not beside:
                self._spent_last[chat], self._spent_topic[key] = at, loc.key()
        lang = await self._lang()
        buttons = ([(account_menu.text(lang, "open"), account_menu.OPEN_CALLBACK)]
                   if adapter.capabilities.buttons and loc.platform == "telegram" else None)
        if await self._notice(adapter, loc, redact.redact_outgoing(body), buttons=buttons):
            self._spent_failed.pop(key, None)
            if at is not None:
                self._spent_at[key] = at
            for spent_round in {r for r in rounds if r}:
                self._spent_count[(chat, spent_round)] = self._spent_count.get((chat, spent_round), 0) + 1
            return True
        if at is not None:  # not heard: nothing is held back for it, and it is tried again
            failed = self._spent_failed[key] = 1 + (self._spent_failed.get(key, 0) if only is not None else 0)
            if failed <= SPENT_RETRIES_MAX:
                held[chat] = at + SPENT_NOTICE_GAP_S
            else:
                del self._spent_failed[key]
            if not beside:
                self._spent_last.pop(chat, None)
                self._spent_topic.pop(key, None)
                if last is not None:
                    self._spent_last[chat] = last
                if topic is not None:
                    self._spent_topic[key] = topic
        return False

    @staticmethod
    def _spent_lines(lang: str, agent: str, accounts: list[dict[str, Any]], *, named: bool) -> list[str]:
        """One "out of quota" line per account."""
        lines = []
        for account in accounts:
            who = agent
            if named:
                row = account_menu.AccountRow(id="", label=account_menu.mask_email(account["label"]),
                                              builtin=account["builtin"])
                who = f"{agent} ({row.name(lang)})"
            try:
                t = datetime.fromisoformat(account["resets_at"].replace("Z", "+00:00")).astimezone()
                lines.append(notices.text(lang, "usage_limit", agent=who,
                                          reset=f"{t.month}/{t.day} {t.hour:02d}:{t.minute:02d}"))
            except ValueError:
                lines.append(notices.text(lang, "usage_limit_no_reset", agent=who))
        return lines

    async def notify_quota_spent(self, *, agent_key: str, pane_ids: list[str], resets_at: str,
                                 told_pane_ids: list[str], at: float,
                                 accounts: Sequence[dict[str, Any]] = (), first_pane: str = "",
                                 held: bool = False, spent_round: str = "", capped: bool = False,
                                 force: bool = False, joined: bool = False) -> int:
        """An account ran out while the policy only notifies: once per bound direct chat
        of a pane on that account, whatever its topics, with a line for each of
        ``accounts`` the chat has a pane on. A chat with an open run on one of
        ``told_pane_ids`` hears it from there (_check_usage_limit). ``held``: only the chats that could not
        hear it before. ``capped``: an account a chat had all its notices of is left out;
        ``spent_round`` is the one of an account that is not among ``accounts``. ``force``
        and ``joined``: see _tell_spent. Returns the chats told."""
        only = self._spent_held.pop(agent_key, {}) if held else None
        lang = await self._lang()
        running = {_chat_of(pending.loc) for pane_id, pending in self._pending.items() if pane_id in told_pane_ids}
        told = 0
        for chat, loc, bound in self._spent_chats(agent_key, pane_ids, first_pane):
            mine = [a for a in accounts if bound & set(a["pane_ids"])] or [
                {"resets_at": resets_at, "round": spent_round}]
            said = [a for a in mine if not (capped and self._spent_full(chat, a.get("round", "")))]
            rounds = [a.get("round", "") for a in said]
            if not said:
                continue
            if chat in running:
                self._spent_last[chat], self._spent_topic[(chat, agent_key)] = at, loc.key()
                for r in filter(None, rounds):
                    self._spent_count[(chat, r)] = self._spent_count.get((chat, r), 0) + 1
                continue
            lines = self._spent_lines(lang, agent_key.capitalize(), said, named=len(mine) > 1)
            told += await self._tell_spent(chat, loc, agent_key, "\n".join(lines), at=at, only=only,
                                           rounds=rounds, force=force, joined=joined)
        return told

    async def notify_failover_stuck(self, *, agent_key: str, pane_ids: list[str], reason: str,
                                    minutes: int, expires_in: str, final: bool,
                                    blocked_pane: dict[str, Any] | None = None,
                                    held_pane: dict[str, Any] | None = None, held_follows: bool = False,
                                    target: tuple[str, bool] = ("", False),
                                    current: tuple[str, bool] = ("", False),
                                    all_spent: bool = False, back_at: str | None = None,
                                    key_held: tuple[str, bool] | None = None,
                                    key_held_builtin: bool = False, key_held_why: str = "",
                                    at: float | None = None, held: bool = False,
                                    accounts: Sequence[dict[str, Any]] = (), first_pane: str = "",
                                    busy_panes: Sequence[dict[str, Any]] = (),
                                    own_panes: set[str] | None = None, spent_round: str = "",
                                    capped: bool = False, given_up_at: float | None = None,
                                    force: bool = False, joined: bool = False) -> int:
        """A stopped automatic continuation nobody acted on (a reminder), or its
        expiry (``final``): once per bound direct chat whose pane reported the
        exhaustion, whatever its topics. ``key_held``: the account whose unread quota kept an
        API key from being used. ``at`` and ``held``: see _tell_spent. Several spent
        ``accounts`` of the chat are named, a line each. What names one pane to act on is
        never held back and goes to that pane's topic. ``busy_panes``: who the run waited
        for in vain. A pane is named only
        in a chat with a pane of ``own_panes``, those on the run's account. Where the chat has buttons, a
        Telegram one carries "switch account": the /account menu, the same as typing it.
        ``spent_round`` and ``capped``: see notify_quota_spent; a switch given up on
        (``given_up_at``) is told whatever the count. Returns the chats told."""
        lang = await self._lang()
        agent = agent_key.capitalize()
        # Stopped by one pane waiting on a prompt: name it, so the reader knows
        # which pane to answer.
        def named_pane(ref: dict[str, Any]) -> str:
            ref_id = str(ref.get("paneId") or "")
            name = next((str(p.get("name") or "") for p in self._seams.pane_directory()
                         if str(p.get("pane_id")) == ref_id), "")
            return name or os.path.basename(str(ref.get("workspacePath") or "").rstrip("/\\"))

        blocked_name = ""
        if not final and blocked_pane and blocked_pane.get("reason") == "permission-pending":
            blocked_name = named_pane(blocked_pane)
        def account(label: str, builtin: bool) -> str:
            return account_menu.AccountRow(id="", label=account_menu.mask_email(label), builtin=builtin).name(lang)

        # A pane the switch left behind that did not follow: how it ended. One
        # its window still follows (``held_follows``) moves once it can.
        end = str((held_pane or {}).get("end") or "")
        held_key = {"unanswered": "failover_held_unanswered", "no-account": "failover_held_no_account",
                    "background": "failover_held_failed", "busy": "failover_held_failed",
                    "failed": "failover_held_failed"}.get(end)
        if held_follows:
            held_key = {"unanswered": "failover_held_needs_user", "background": "failover_held_background",
                        "busy": None}.get(end, held_key)
        reason_key = "failover_reason_" + reason.replace("-", "_")
        held_name = named_pane(held_pane) if final and held_pane else ""
        waited_for, listed = False, ""
        if final and held_pane:
            if not held_name or not held_key:
                return 0
            body = account_menu.text(lang, held_key, agent=agent, pane=held_name, account=account(*current))
        elif final:
            body = account_menu.text(lang, "failover_stuck_expired", agent=agent)
        elif blocked_name:
            body = account_menu.text(lang, "failover_stuck_awaiting", agent=agent, pane=blocked_name,
                                     minutes=minutes, expires=expires_in)
        elif busy_panes and not final:
            waited_for = True
            names = [f"「{n}」" if lang in ("zh-TW", "zh-CN", "ja-JP") else f'"{n}"'
                     for n in map(named_pane, busy_panes)]
            listed = ("、" if names[0][0] == "「" else ", ").join(names[:3])
            listed += f" +{len(names) - 3}" if len(names) > 3 else ""
            body = account_menu.text(lang, "failover_stuck_busy", agent=agent, panes=listed)
        elif all_spent:
            back = account_menu.back_time(lang, back_at) if back_at else ""
            body = (account_menu.text(lang, "failover_all_spent_until", agent=agent, time=back) if back
                    else account_menu.text(lang, "failover_all_spent", agent=agent))
        elif key_held is not None:
            body = account_menu.text(lang, "failover_stuck", agent=agent, reason=account_menu.text(
                lang, "_".join(["failover_key_held", *key_held_why.split("-")]).rstrip("_")
                + ("_default" if key_held_builtin and key_held_why in ("", "signed-out") else ""),
                account=account(*key_held)))
        elif reason_key in account_menu.STRINGS["en-US"]:
            body = account_menu.text(lang, "failover_stuck", agent=agent, reason=account_menu.text(
                lang, reason_key, target=account(*target), source=account(*current)))
        else:
            body = account_menu.text(lang, "failover_stuck_plain", agent=agent)
        one_pane = blocked_pane if blocked_name else held_pane if held_name else None
        only = self._spent_held.pop(agent_key, {}) if held else None
        if one_pane:
            first_pane = str(one_pane.get("paneId") or "")
        told = 0
        for chat, loc, bound in self._spent_chats(agent_key, pane_ids, first_pane):
            may_name = own_panes is None or bool(bound & own_panes)
            mine = [a for a in accounts if bound & set(a["pane_ids"])]
            listed_now = [a for a in mine if not (capped and self._spent_full(chat, a.get("round", "")))]
            if capped and given_up_at is None and not (
                    listed_now if mine else not self._spent_full(chat, spent_round)):
                continue
            how: dict[str, Any] = {"only": only, "given_up_at": given_up_at, "force": force, "joined": joined}
            if not may_name and (final or one_pane or waited_for):  # these name a pane
                if final:
                    continue
                plain = account_menu.text(lang, "failover_stuck_plain", agent=agent)
                told += await self._tell_spent(chat, loc, agent_key, plain, at=at,
                                               rounds=[a.get("round", "") for a in listed_now], **how)
                continue
            if one_pane:
                loc = next((b.location() for b in self.store.bindings() if _chat_of(b.location()) == chat
                            and self._seams.resolve_pane(b.pane_id) == first_pane), loc)
            more = (self._spent_lines(lang, agent, listed_now, named=True)
                    if len(mine) > 1 and not final and not one_pane else [])
            said = body
            if waited_for and loc.platform != "telegram":  # no "switch account" button there
                said = account_menu.text(lang, "failover_stuck_busy_typed", agent=agent, panes=listed,
                                         cmd=_typed_command(account_menu.OPEN_CALLBACK, loc.platform))
            told += await self._tell_spent(chat, loc, agent_key, "\n".join([said, *more]), at=at,
                                           rounds=[spent_round, *(a.get("round", "") for a in listed_now)],
                                           beside=bool(one_pane) and given_up_at is None, **how)
        return told

    async def notify_switch_interrupted(self, *, pane_ids: list[str], pane: str, to_label: str,
                                        to_builtin: bool = False) -> int:
        """An account switch restarted a pane in the middle of a turn (plan fb667e,
        scheme A): once per bound direct chat of that pane. Where the chat has
        buttons, "continue" types the chat-language word into the pane, as if sent
        from the chat (the resend button's path). ``pane_ids`` names the pane before
        and after its restart, so a binding not yet re-keyed still matches. Returns
        the chats told."""
        lang = await self._lang()
        to_row = account_menu.AccountRow(id="", label=account_menu.mask_email(to_label), builtin=to_builtin)
        body = account_menu.text(lang, "switch_interrupted", pane=pane, to=to_row.name(lang))
        named = {pid for pid in pane_ids if pid}
        told = 0
        seen: set[str] = set()
        for b in self.store.bindings():
            loc = b.location()
            if loc.key() in seen or self._chat_kind(b) != "direct":
                continue
            bound = self._seams.resolve_pane(b.pane_id)
            if not ((bound and bound in named) or b.pane_id in named):
                continue
            seen.add(loc.key())
            adapter = self._adapters.get((loc.platform, loc.account))
            if adapter is None:
                continue
            buttons = None
            text = body
            if adapter.capabilities.buttons:
                _, data = self.resend_buttons.button(loc.key(), account_menu.text(lang, "continue_text"), lang)
                buttons = [(account_menu.text(lang, "continue_button"), data)]
            else:
                text = account_menu.text(lang, "switch_interrupted_window", pane=pane, to=to_row.name(lang))
            if await self._notice(adapter, loc, redact.redact_outgoing(text), buttons=buttons):
                told += 1
        return told

    async def ask_new_conversation(self, *, agent_key: str, pane_ids: list[str], to_label: str,
                                   confirm: Callable[[], Awaitable[None]],
                                   cancel: Callable[[], Awaitable[None]]) -> list[str]:
        """A switch onto ``agent_key`` cannot resume its panes' conversations and waits
        for the user: one confirmation card per bound direct chat of those panes.
        Approve runs ``confirm``, turning it down runs ``cancel``; the window asks the
        same question and the first answer wins. Returns the request ids filed."""
        from .. import change_gate

        lang = await self._lang()
        named = {pid for pid in pane_ids if pid}
        filed: list[str] = []
        seen: set[str] = set()
        for b in self.store.bindings():
            loc = b.location()
            if loc.key() in seen or self._chat_kind(b) != "direct":
                continue
            bound = self._seams.resolve_pane(b.pane_id)
            if not ((bound and bound in named) or b.pane_id in named):
                continue
            seen.add(loc.key())
            if (loc.platform, loc.account) not in self._adapters:
                continue

            async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
                await confirm()
                return [{"id": i["id"], "ok": True} for i in items]

            decision = await change_gate.authorize(
                {"kind": "channel", "pane_id": b.pane_id, "pane_name": self._pane_name(b.pane_id),
                 "workspace": self._seams.pane_workspace(b.pane_id), "agent_key": agent_key},
                "pane.new_conversation", "", [{"id": b.pane_id, "label": account_menu.mask_email(to_label)}],
                apply=apply, on_reject=cancel, window=False,
                chat_ref={"channel": loc.platform, "account": loc.account, "chat_id": loc.chat_id,
                          "thread_id": loc.thread_id, "lang": lang})
            if decision.decision == "request" and decision.request_id:
                filed.append(decision.request_id)
        return filed

    async def notify_share_created(self, link: dict[str, Any]) -> None:
        chat_id = str(link.get("chatId") or "")
        targets = self._share_targets(str(link.get("paneId") or ""), chat_id)
        if chat_id and not targets:
            log.info("channels: the chat picked for share link %s is not a bound direct chat; not sent",
                     share_cmds.short(link))
        lang = await self._lang()
        for loc in targets:
            await self._share_notice(loc, share_cmds.created_text(lang, link))

    async def notify_share_opened(self, event: dict[str, Any]) -> None:
        """Only for a new viewer, only with the switch on, and only on the device that
        created the link, so an account with several machines hears it once."""
        from .. import server_link, share_links, sync_keyring

        if not event.get("newViewer") or not self.store.share_open_notify():
            return
        me = server_link.local_device_id()
        if not me:
            return
        try:
            links = await share_links.list_links(share_links.ServerLinksClient())
        except (share_links.ShareError, sync_keyring.KeyringError) as exc:
            log.info("channels: listing share links for an opened notice failed: %s", exc)
            return
        link = next((row for row in links if row.get("linkId") == event.get("linkId")), None)
        if link is None or link.get("deviceId") != me:
            return
        opens = event.get("openCount")
        opens = opens if isinstance(opens, int) else int(link.get("openCount") or 0)
        lang = await self._lang()
        for loc in self._share_targets(str(link.get("paneId") or "")):
            await self._share_notice(loc, share_cmds.opened_text(lang, link, opens))

    async def _watch_delivery(self, pane_id: str, msg_key: str, pending: _Pending,
                              resend: tuple[str, str] | None = None, ids: tuple[int, ...] = ()) -> None:
        """Follow one message into the pane. ``resend``: (location key, text) the failure
        notice offers to send again. ``ids``: its channel_inbound rows, deleted once it is
        settled; a stop (cancel) keeps them for the next start to send again."""
        adapter = self._adapters.get((pending.loc.platform, pending.loc.account))
        started = self._clock()
        held_notice = False
        cancelled = False
        try:
            while True:
                shows_position = pending.position_key == msg_key and pending.armed_at is None
                verdict = await self._seams.await_verdict(
                    msg_key, min(VERDICT_POLL_S, QUEUE_POSITION_EVERY_S) if shows_position else VERDICT_POLL_S)
                status = verdict.get("status")
                # "unconfirmed" was typed and submitted, only not seen taken:
                # the reply, if any, is the pane's next turn — same as delivered.
                if status in ("delivered", "unconfirmed"):
                    self._arm(pane_id, pending)
                    return
                if status in ("failed", "cancelled"):
                    if adapter is not None and status == "failed":
                        # Named: a bot can drive several panes, and "the pane" alone does not
                        # say which one dropped it (inject-failed 2026-11-15).
                        lang = await self._lang()
                        text = notices.text(lang, "not_delivered", name=self._pane_name(pane_id),
                                            reason=verdict.get("reason") or "failed")
                        buttons = [self.resend_buttons.button(*resend, lang)] if resend and resend[1] else []
                        if verdict.get("reason") == "queue-full":
                            buttons = [*queue_full_buttons(lang), *buttons]
                        await self._notice(adapter, pending.loc, text, buttons=buttons or None)
                    return
                age = self._clock() - started
                held = verdict.get("hold") or {}
                hold = held.get("key") or ""
                if adapter is not None and status == "queued" and shows_position and pending.position_key == msg_key:
                    line = self._position_line(await self._lang(), held)
                    if line != pending.position_text:
                        pending.position_text = line
                        await self._edit_status(adapter, pending, line, force=True)
                if (adapter is not None and pane_id not in self._backlog_told
                        and (hold == "queue-full" or self._backlog_size(pane_id, held) >= BACKLOG_NOTICE_AT)):
                    # Kept past the window's queue cap rather than refused, or a long queue of
                    # anyone's messages ahead: said once per backlog.
                    self._backlog_told.add(pane_id)
                    lang = await self._lang()
                    await self._notice(adapter, pending.loc,
                                       notices.text(lang, "backlog", name=self._pane_name(pane_id),
                                                    n=self._backlog_size(pane_id, held)),
                                       buttons=queue_full_buttons(lang))
                if adapter is not None and not held_notice:
                    if hold in HOLD_FAILURE_KEYS and age >= HOLD_FAILURE_AFTER_S:
                        held_notice = True
                        # A pane a person stopped holds its queue on purpose; the chat can lift it.
                        stopped = self._seams.pane_state(pane_id).get("display_status") == "stopped"
                        lang = await self._lang()
                        await self._notice(adapter, pending.loc, notices.text(lang, "cannot_receive", hold=hold),
                                           buttons=resume_buttons(lang) if stopped else None)
                    elif age >= HELD_NOTICE_AFTER_S:
                        held_notice = True
                        await self._notice(adapter, pending.loc, notices.text(
                            await self._lang(), "queued_long", minutes=int(age // 60), hold=hold or "queued"))
                # A message still waiting its turn is followed for as long as it waits: no
                # cap on the queue means no cap on how long the last one may wait.
                if verdict.get("unknown") or (age >= VERDICT_WATCH_MAX_S and status != "queued"):
                    return
                # await_verdict only parks while the status is "queued"; any
                # other status comes straight back, and the loop must not spin.
                if status != "queued":
                    await asyncio.sleep(VERDICT_POLL_S)
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            q = self._queued.get(pane_id)
            if q is not None:
                q.discard(msg_key)
                if not q:
                    self._queued.pop(pane_id, None)
                    self._backlog_told.discard(pane_id)
            self._queued_loc.pop(msg_key, None)
            if not cancelled:
                await self._finish_inbound(ids)

    def _pane_name(self, pane_id: str) -> str:
        """The pane's name as Navide shows it, or its id when the directory does not know it."""
        resolved = self._seams.resolve_pane(pane_id) or pane_id
        for row in self._seams.pane_directory():
            if str(row.get("pane_id")) in (pane_id, resolved) and row.get("name"):
                return str(row["name"])
        return pane_id

    def _arm(self, pane_id: str, pending: _Pending) -> None:
        """The message is in the pane: its next turn_complete is the reply.

        The pending this delivery started with may already be gone — an earlier
        message's turn ended (and was answered) while this one sat in the pane's
        queue. Re-create it for the same location, unless the pane was unbound
        or rebound meanwhile.
        """
        current = self._pending.get(pane_id)
        if current is None or current.loc != pending.loc:
            route = self.mirror.route(pane_id)
            if route is None or route.binding.location() != pending.loc:
                return
            current = _Pending(loc=pending.loc, source=pending.source, chat=pending.chat, child=pending.child,
                               owner=pending.owner)
            self._pending[pane_id] = current
        if current.armed_at is None:
            current.armed_at = self._clock()
            current.started = current.armed_at
        # A message of this chat is in: the status message now follows its run.
        current.position_key = ""
        if current.task is None or current.task.done():
            current.task = self._spawn(self._while_running(pane_id, current))

    async def _notice(self, adapter: ChannelAdapter, loc: Location, text: str,
                      buttons: list[tuple[str, str]] | None = None) -> bool:
        """Post ``text`` to ``loc``; False (logged) when it did not go."""
        try:
            await self.mirror.send(loc, text, buttons=buttons) if buttons else await self.mirror.send(loc, text)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: notice to %s failed: %s", loc.key(), exc)
            return False
        return True

    async def _while_running(self, pane_id: str, pending: _Pending) -> None:
        """Typing every 4s, one status message edited in place, awaiting notices."""
        adapter = self._adapters.get((pending.loc.platform, pending.loc.account))
        if adapter is None:
            return
        caps = adapter.capabilities
        working = notices.text(await self._lang(), "working")
        if caps.edit and not pending.quiet:
            if pending.status_id:
                await self._edit_status(adapter, pending, working, force=True)
            else:
                first = pending.status_first = pending.chat

                async def send_status() -> str:
                    try:
                        ids = await self.mirror.send(pending.loc, working, first=first,
                                                     level="" if first else "standard")
                    except Exception:  # noqa: BLE001
                        return ""
                    return ids[0] if ids else ""

                # Its own task: a turn end cancels this run, not the send, and settles it.
                pending.status_send = self._spawn(send_status())
                pending.status_id = await asyncio.shield(pending.status_send)
                pending.status_send = None
        next_typing = next_edit = next_probe = self._clock()
        capped = False
        while self._pending.get(pane_id) is pending:
            now = self._clock()
            if not capped and now - pending.started >= RUN_WATCH_MAX_S:
                # No turn end in sight (crashed pane, missed event): stop the
                # indicators but keep the pending so a late turn_complete still replies.
                # The awaiting probe goes on: a prompt can outlive its relay id.
                capped = True
                await self._edit_status(adapter, pending, notices.text(await self._lang(), "still_running"), force=True)
            if not capped and caps.typing and not pending.quiet and now >= next_typing:
                next_typing = now + TYPING_EVERY_S
                try:
                    await adapter.send_typing(pending.loc)
                except Exception:  # noqa: BLE001
                    pass
            if not capped and caps.edit and not pending.quiet and pending.status_id and now >= next_edit:
                next_edit = now + STATUS_EDIT_EVERY_S
                await self._edit_status(adapter, pending, working)
            if now >= next_probe:
                next_probe = now + AWAITING_PROBE_EVERY_S
                await self._check_awaiting(adapter, pane_id, pending)
            if not pending.limit_noticed and now >= pending.next_limit_probe:
                pending.next_limit_probe = now + LIMIT_PROBE_EVERY_S
                await self._check_usage_limit(adapter, pane_id, pending)
            await asyncio.sleep(RUN_TICK_S)

    async def _check_usage_limit(self, adapter: ChannelAdapter, pane_id: str, pending: _Pending) -> None:
        """Tell the chat, once per run, that its pane hit a usage limit. A limited turn writes
        no turn end, so the run stays open: the reply after the reset still lands under it."""
        if self._seams.pane_state(pane_id).get("display_status") == "awaiting":
            return  # the awaiting relay has the screen
        try:
            info = await self._seams.limit_info(pane_id)
        except Exception:  # noqa: BLE001
            return
        until = info.get("until")
        if isinstance(until, bool) or not isinstance(until, (int, float)) or until <= 0:
            until = None
        # The window says whether the pane is parked on Claude's limit menu now (the menu is
        # the live thing on screen and the pane's quota flag is up) and hands over that
        # screen. The same words in scrollback, a menu answered or a screen replayed after a
        # reload, are not the pane stopped (12-22).
        # Without that flag, the menu ending the visible screen on LIMIT_SCREEN_PROBES probes
        # running counts too, so a pane whose flag never came up is still told.
        on_screen = info.get("menu_on_screen") is True
        pending.limit_screen_seen = pending.limit_screen_seen + 1 if on_screen else 0
        menu = info.get("menu") is True or pending.limit_screen_seen >= LIMIT_SCREEN_PROBES
        screen = " ".join(str(info.get("screen") or "").split()) if menu else ""
        told_key = pending.loc.key()
        if until is None and not menu:
            self._limit_told.pop(told_key, None)  # working again: a later limit is news
            return
        found = None if until is not None else _LIMIT_RESETS_RE.search(screen)
        episode = repr(until) if until is not None else (found.group(1) if found else "menu")
        if self._limit_told.get(told_key) == episode:
            pending.limit_noticed = True  # this chat already heard of this limit
            return
        if pending.limit_deferred < LIMIT_HOLD_MAX:
            # A quota switch may carry the pane on: hold "wait for the reset" a little.
            try:
                hold = await self._seams.limit_hold(self._seams.pane_agent(pane_id) or "claude")
            except Exception:  # noqa: BLE001 — unknown, so the chat hears the limit
                hold = False
            if hold:
                pending.limit_deferred += 1
                return
        pending.limit_noticed = True
        self._limit_told[told_key] = episode
        if until is not None:
            t = time.localtime(until / 1000)
            reset = f"{t.tm_mon}/{t.tm_mday} {t.tm_hour:02d}:{t.tm_min:02d}"
        else:
            reset = found.group(1) if found else ""
        agent = self._seams.pane_agent(pane_id)
        agent = "Claude" if agent in ("", "claude") else agent
        lang = await self._lang()
        lines = [notices.text(lang, "usage_limit", agent=agent, reset=reset) if reset
                 else notices.text(lang, "usage_limit_no_reset", agent=agent)]
        if menu:
            lines.append(notices.text(lang, "usage_limit_menu"))
        lines.append(notices.text(lang, "usage_limit_kept"))
        buttons = None
        # Another account may still have quota: offer the switch where a press can make it.
        if (agent == "Claude" and adapter.capabilities.buttons
                and self._kind_at(pending.loc) == "direct"):
            lang = await self._lang()
            buttons = [(account_menu.text(lang, "open"), account_menu.OPEN_CALLBACK)]
        await self._notice(adapter, pending.loc, "\n".join(lines), buttons=buttons)

    async def _edit_status(self, adapter: ChannelAdapter, pending: _Pending, text: str, *, force: bool = False) -> None:
        """Change the status message to ``text``. It never waits out a rate limit, which would
        hold up the reply behind it: a ``force``d text is put there afterwards instead."""
        if not pending.status_id and pending.status_send is not None:
            # The turn ended before the status message's id came back: wait for it, bounded.
            # No id in time, and the text goes as a fresh message, ahead of the reply.
            send, pending.status_send = pending.status_send, None
            try:
                pending.status_id = await asyncio.wait_for(asyncio.shield(send), STATUS_SEND_WAIT_S)
            except asyncio.TimeoutError:
                pass
            if not pending.status_id:
                # In the line the status message waits in, so it still comes after it.
                self.mirror.post(pending.loc, text, first=pending.status_first,
                                 level="" if pending.status_first else "standard")
                return
        if not pending.status_id or pending.status_failures >= STATUS_EDIT_MAX_FAILURES:
            return
        now = self._clock()
        if not force and now - pending.last_edit < STATUS_EDIT_MIN_INTERVAL_S:
            return
        pending.last_edit = now
        pending.status_text = text
        yields = {"wait": False} if "wait" in inspect.signature(adapter.edit_text).parameters else {}
        try:
            await adapter.edit_text(pending.loc, pending.status_id, text, **yields)
            pending.status_failures = 0
        except ChannelSendError as exc:
            # A rate limit is not a broken status message.
            if exc.retry_after is None:
                pending.status_failures += 1
            elif force:
                self._spawn(self._edit_status_later(adapter, pending, text, exc.retry_after))
        except Exception:  # noqa: BLE001
            pending.status_failures += 1

    async def _edit_status_later(self, adapter: ChannelAdapter, pending: _Pending, text: str,
                                 wait_s: float) -> None:
        await asyncio.sleep(min(max(wait_s, 0.0), RETRY_AFTER_CAP_S) + STATUS_YIELD_S)
        if pending.status_text == text:  # else a newer one took its place
            await self._edit_status(adapter, pending, text, force=True)

    async def _check_awaiting(self, adapter: ChannelAdapter, pane_id: str, pending: _Pending) -> None:
        state = self._seams.pane_state(pane_id)
        if state.get("display_status") != "awaiting":
            if pending.awaiting_posted or pane_id in self._awaiting_posted:
                self._retire_relay(pane_id, "relay_done_locally")  # answered at the keyboard
            pending.awaiting_posted = False
            self._awaiting_posted.discard(pane_id)
            self._awaiting_failures.pop(pane_id, None)
            self._awaiting_shown.pop(pane_id, None)
            return
        if pending.awaiting_posted or pane_id in self._awaiting_posted:
            # Still awaiting: a follow-up question or an expired id is relayed again.
            await self._post_awaiting(pane_id, pending.loc, pending.child, only_if_changed=True)
            return
        pending.awaiting_posted = True
        self._awaiting_posted.add(pane_id)
        await self._post_awaiting(pane_id, pending.loc, pending.child)

    async def _post_awaiting(self, pane_id: str, loc: Location, child: str = "", *,
                             only_if_changed: bool = False, again: bool = False,
                             follows: bool = False) -> None:
        """Relay a pane's permission/question to ``loc`` (always pushed, whoever started the turn).

        ``only_if_changed``: the pane's prompt was relayed already; post again only when
        the screen shows a different prompt or the posted id ran out unanswered.
        ``again``: see _ask_again. ``follows``: sent only because a card before it was, not by
        what sends every card (_sends_every_card)."""
        if pane_id in self._awaiting_busy:
            return  # a probe and a status change raced: one relay is enough
        self._awaiting_busy.add(pane_id)
        try:
            await self._relay_awaiting(pane_id, loc, child, only_if_changed, again, follows)
        finally:
            self._awaiting_busy.discard(pane_id)

    async def relay_pane_menu(self, pane_id: str, loc: Location) -> None:
        """The menu a pane is parked on, sent to ``loc`` as the card a chat's own run gets
        (_post_awaiting), for a pane no run from a chat watches: a rescue notice's pane,
        which neither Bring back nor a reclaim can move off a menu only the user answers."""
        if self._seams.pane_state(pane_id).get("display_status") == "awaiting":
            await self._post_awaiting(pane_id, loc)

    async def relay_pane_menu_to_chats(self, pane_id: str, workspace_path: str, parent_pane_id: str) -> None:
        """relay_pane_menu to the first chat a pane notice reaches (_notify_pane_chats):
        one card, since a pane keeps one live answer request (_retire_relay)."""
        chats = self._pane_chats(pane_id, workspace_path, parent_pane_id)
        if chats:
            await self.relay_pane_menu(pane_id, chats[0].location())

    async def _follow_up(self, pane_id: str, loc: Location, child: str) -> None:
        """After an answer, relay the pane's next prompt even with no run probing it."""
        await asyncio.sleep(AWAITING_PROBE_EVERY_S)
        if self._seams.pane_state(pane_id).get("display_status") == "awaiting":
            await self._post_awaiting(pane_id, loc, child, only_if_changed=True, follows=True)

    def _sends_every_card(self, pane_id: str) -> bool:
        """The chat gets each of the pane's prompts without anyone asking: a run from a chat is
        watching it (_check_awaiting), or its chat shows prompts at all (Mirror.on_status)."""
        pending, route = self._pending.get(pane_id), self.mirror.route(pane_id)
        return (pending is not None and pending.armed_at is not None) \
            or (route is not None and shows(route.binding.verbosity, "minimal"))

    @staticmethod
    def _asks_the_same(info: dict[str, Any], kind: str, old: relay.RelayRequest | None) -> bool:
        """Whether the screen still asks what the card ``old`` asked; False when that cannot be
        told. ``old`` is gone once the pane has left its prompt: the same words may be asked twice."""
        if old is None or kind != old.kind or not str(info.get("prompt") or "").strip() or not old.command.strip():
            return False
        if kind == "permission" and (info.get("command_cut") or old.cut):
            return False  # the start of the box, and so the command, was not on screen
        return relay.same_question(info, old)

    async def _relay_awaiting(self, pane_id: str, loc: Location, child: str, only_if_changed: bool,
                              again: bool = False, follows: bool = False) -> None:
        adapter = self._adapters.get((loc.platform, loc.account))
        if only_if_changed:
            shown = self._awaiting_shown.get(pane_id)
            if adapter is None or shown is None:
                return  # still being relayed, or given up on
            try:
                info = await self._seams.awaiting_info(pane_id)
            except Exception:  # noqa: BLE001
                return  # the next probe looks again
            expired = bool(shown.request_id) and self.relay.get(shown.request_id) is None
            if relay.same_prompt(str(info.get("prompt") or ""), shown.prompt) and not expired:
                return
        elif adapter is None:
            self._awaiting_failed(pane_id, "not connected")
            return
        else:
            try:
                info = await self._seams.awaiting_info(pane_id)
            except Exception as exc:  # noqa: BLE001
                if self._awaiting_failures.get(pane_id, 0) + 1 < AWAITING_RETRY_MAX:
                    self._awaiting_failed(pane_id, f"awaiting_info: {exc}")
                    return
                info = {}  # last attempt: a generic prompt beats none
        prompt = str(info.get("prompt") or "")
        if again:
            if self._seams.pane_state(pane_id).get("display_status") != "awaiting":
                return  # cleared while the screen was read
            if self._just_answered(pane_id) and relay.same_prompt(prompt, self._awaiting_shown[pane_id].prompt):
                return  # answered a moment ago: the screen has not caught up
        kind = str(info.get("kind") or "") or "permission"
        options = [str(o) for o in (info.get("options") or [])]
        if not options and str(info.get("agent") or "") in relay.MENU_AGENTS:
            # No menu on screen, nothing to answer: the input box and footer an
            # answered question leaves while the pane's AWAITING badge settles.
            # A prompt relayed earlier stays up; leaving awaiting settles it.
            shown = self._awaiting_shown.get(pane_id)
            self._awaiting_failures.pop(pane_id, None)
            self._awaiting_shown[pane_id] = _Shown(prompt, shown.request_id if shown else "",
                                                   card=shown.card if shown else None)
            return
        if kind == "question" and not options:
            # A plain-text question at turn end: the turn's text already reached the
            # chat, and a typed reply goes in like any message.
            self._awaiting_failures.pop(pane_id, None)
            self._awaiting_shown[pane_id] = _Shown(prompt)
            return
        # Claude's AskUserQuestion reports "permission"; the options tell them apart.
        if options:
            kind = relay.prompt_kind(str(info.get("agent") or ""), options)
        who = f"↳ {child} " if child else ""
        lang = await self._lang()
        if not info.get("answerable", True):
            # No keys Navide could press for this vendor: buttons would only fail.
            await self._send_awaiting(pane_id, loc, prompt, who + notices.text(lang, "awaiting_local"))
            return
        if not self._relay_enabled(loc.platform, loc.account):
            await self._notice(adapter, loc, who + notices.text(lang, "awaiting_kind", kind=kind))
            self._awaiting_shown[pane_id] = _Shown(prompt)
            return
        self.relay.prune()  # one that ran out says so, rather than "superseded"
        self._retire_relay(pane_id, "relay_superseded")  # one live request per pane
        request = self.relay.create(pane_id, kind, options, loc, prompt=prompt,
                                    agent_key=str(info.get("agent") or ""),
                                    multi=any(relay.is_multi_select(o) for o in options))
        request.reissued = again or pane_id not in self._awaiting_answered
        self._awaiting_answered.discard(pane_id)
        # The whole permission box, read from its start: the card shows it and Guard screens it.
        request.command = str(info.get("command") or "")
        request.cut = bool(info.get("command_cut"))
        request.run = str(info.get("run") or "")
        if follows:
            request.needs_id = pane_id in self._asked_again and not self._sends_every_card(pane_id)
            if again:  # at once, not some seconds later as by _follow_up
                request.needs_id = request.replaced = True
        elif again:
            shown = self._awaiting_shown.get(pane_id)
            last = shown.card if shown is not None else None
            request.needs_id = (last is not None and last.needs_id) or not self._asks_the_same(info, kind, last)
            self._asked_again.add(pane_id)
        request.scopes = relay.option_scopes(info.get("option_scopes"), options)
        # Offered the "don't ask again" rows only where an answer can count as the
        # user's own (user_chat, as counts_as_user decides it for the answer).
        request.direct = user_chat(loc.platform, self._kind_at(loc) == "direct")
        self._describe(request, self._grade(request), lang)
        text = who + relay.prompt_text(request, request.command or prompt, lang, bold=_bold(loc))
        buttons = _relay_buttons(adapter, request, lang)
        try:
            ids = await self.mirror.send(loc, text, owner=pane_id, buttons=buttons or None)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: relay prompt to %s failed: %s", loc.key(), exc)
            self.relay.expire_pane(pane_id)  # never delivered: nothing may answer it
            self._awaiting_failed(pane_id, str(exc))
            return
        if ids:
            self._card_sent(request, ids, text)
        self._awaiting_failures.pop(pane_id, None)
        self._awaiting_shown[pane_id] = _Shown(prompt, request.id, card=request)
        # Relayed: a run's probe that has not seen it yet must not post it a second time.
        self._awaiting_posted.add(pane_id)

    def _grade(self, request: relay.RelayRequest) -> Any:
        """What Guard makes of a permission prompt, for its card: the Decision (None
        for a question). An 允許 the guard is bound to refuse would only look like a
        dead button; a plugin chat never approves (its plugin alone says who spoke),
        only denies; a group chat offers to confirm it in a private chat instead."""
        if request.kind != "permission":
            return None
        decision = self._screen(request, direct=request.direct, record=False)
        request.local_only = _plugin_cannot_approve(request) or decision.action != "allow"
        # A group on a platform whose private chat can count as the user's: what it
        # may not allow (Guard's refusal, or an 允許 that lasts for good) goes there.
        request.confirm_in_dm = (self._kind_at(request.loc) != "direct" and request.loc.platform in USER_PLATFORMS
                                 and not relay.presses_paid(request, "y")
                                 and (decision.action != "allow" or relay.presses_permanent(request, "y")))
        seen = (request.command or request.prompt).strip()
        request.level = "unknown" if not seen or (request.cut and decision.level == "normal") else decision.level
        request.top_rule = getattr(decision, "top_rule", "")
        request.tainted = bool(decision.tainted)
        return decision

    def _describe(self, request: relay.RelayRequest, decision: Any, lang: str) -> None:
        """What the permission card says it asks for (prompt_action), kept on the request."""
        if request.kind != "permission":
            return
        pane = next((str(p.get("name") or "") for p in self._seams.pane_directory()
                     if str(p.get("pane_id") or "") == request.pane_id), "")
        request.card = prompt_action.describe(
            request.prompt, request.command, request.agent_key, decision, request.kind, lang, pane=pane,
            cut=request.cut, options=request.options, scopes=request.scopes,
            blocked=request.local_only and request.top_rule.startswith("user-deny:"),
            masked=secret_values.on())

    def _retire_relay(self, pane_id: str, note: str) -> None:
        """Expire the pane's relay requests and mark their chat prompts settled, so a
        button nobody can use any more is not left to be pressed. An edit replaces
        the message, buttons included; a platform that cannot edit keeps it as is.
        ``note`` is a notices key."""
        for request in self.relay.expire_pane(pane_id):
            if request.message_id:
                self._spawn(self._settle_prompt(request, note))

    def _relay_expired(self, request: relay.RelayRequest) -> None:
        """A request the TTL removed: its chat prompt says so and drops its buttons."""
        if request.message_id:
            note, fields = relay.expired_note(request)
            self._spawn(self._settle_prompt(request, note, fields=fields))

    async def _settle_prompt(self, request: relay.RelayRequest, note: str, answer: dict[str, Any] | None = None,
                             fields: dict[str, Any] | None = None) -> None:
        """Append notices key ``note`` (filled with ``fields``, ``answer`` described
        after it) to the prompt."""
        adapter = self._adapters.get((request.loc.platform, request.loc.account))
        if not request.message_id or adapter is None or not adapter.capabilities.edit:
            return
        lang = await self._lang()
        note = notices.text(lang, note, **(fields or {})) + (relay.describe_answer(answer, lang, request.options) if answer is not None else "")
        for message_id, message_text in [(request.message_id, request.message_text), *request.held]:
            text = f"{message_text}\n\n{note}" if message_text else note
            try:
                await adapter.edit_text(request.loc, message_id, redact.redact_outgoing(self._for_chat(request.loc, text)))
            except Exception as exc:  # noqa: BLE001
                log.warning("channels: settling relay prompt in %s failed: %s", request.loc.key(), exc)

    async def _send_awaiting(self, pane_id: str, loc: Location, prompt: str, text: str) -> None:
        """An awaiting notice with nothing to answer, retried like a relay prompt."""
        self._retire_relay(pane_id, "relay_superseded")  # an earlier prompt's id no longer applies
        try:
            await self.mirror.send(loc, text, owner=pane_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: awaiting notice to %s failed: %s", loc.key(), exc)
            self._awaiting_failed(pane_id, str(exc))
            return
        self._awaiting_failures.pop(pane_id, None)
        self._awaiting_shown[pane_id] = _Shown(prompt)

    def _awaiting_failed(self, pane_id: str, why: str) -> None:
        """An awaiting prompt did not reach the chat: unmark it so the next probe or
        status change retries, up to AWAITING_RETRY_MAX attempts per prompt."""
        failures = self._awaiting_failures.get(pane_id, 0) + 1
        self._awaiting_failures[pane_id] = failures
        if failures >= AWAITING_RETRY_MAX:
            log.warning("channels: giving up relaying %s's awaiting prompt: %s", pane_id, why)
            return
        self._awaiting_unmark(pane_id)

    def _awaiting_unmark(self, pane_id: str) -> None:
        """Let the next probe or status change relay the pane's prompt again."""
        self._awaiting_posted.discard(pane_id)
        pending = self._pending.get(pane_id)
        if pending is not None:
            pending.awaiting_posted = False

    def _keep_run(self, pane_id: str) -> None:
        """A pane went away on the chat's own question: a restart (an account switch)
        carries on with it under a new id, and its answer is still the chat's."""
        waiting = self._await_text.get(pane_id)
        run = waiting[0].pending if waiting else self._pending.get(pane_id)
        if run is not None and run.chat and run.armed_at is not None:
            self._left_runs[pane_id] = (self._clock(), run)

    def _take_run(self, from_pane_id: str, to_pane_id: str) -> None:
        """Give the pane restarted as ``to_pane_id`` the run ``from_pane_id`` left."""
        left_at, run = self._left_runs.pop(from_pane_id, (0.0, None))
        if run is None or to_pane_id in self._pending or self._clock() - left_at > LEFT_RUN_KEEP_S:
            return
        route = self.mirror.route(to_pane_id)
        if route is None or route.binding.location() != run.loc:  # that chat has another pane by now
            return
        run.owner = to_pane_id
        run.task = None
        self._pending[to_pane_id] = run
        run.task = self._spawn(self._while_running(to_pane_id, run))

    def _drop_pending(self, pane_id: str) -> None:
        pending = self._pending.pop(pane_id, None)
        if pending and pending.task:
            pending.task.cancel()
        # A run held for the text half of its turn end goes too: what the pane says next is
        # no longer that chat's to read (unbound, or the pane went away).
        held = self._textless.pop(pane_id, None)
        if held is not None:
            held[1].cancel()
        for waiting in self._await_text.pop(pane_id, []):
            if waiting.timer is not None:
                waiting.timer.cancel()
            self._count_awaiting(waiting.pending, -1)
        self._awaiting_posted.discard(pane_id)
        self._awaiting_failures.pop(pane_id, None)
        self._awaiting_shown.pop(pane_id, None)
        self._awaiting_answered.discard(pane_id)
        self._asked_again.discard(pane_id)


    # --- Settings overview (channels.overview / unbind_many / focus_pane) ------------

    def _pane_info(self, binding: Binding, directory: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """Who a binding drives, from the messaging registry (no I/O). A pane that no
        longer resolves keeps the title it was bound under so the row still says who."""
        current = self._seams.resolve_pane(binding.pane_id)
        entry = directory.get(current) if current else None
        if not current:
            return {"exists": False, "name": binding.title.removeprefix("↳ "), "qualified_name": "",
                    "workspace_path": "", "display_status": "", "agent_key": ""}
        return {
            "exists": True,
            "name": str((entry or {}).get("name") or binding.title.removeprefix("↳ ")),
            "qualified_name": str((entry or {}).get("qualified_name") or ""),
            "workspace_path": self._seams.pane_workspace(current),
            "display_status": str((entry or {}).get("display_status") or ""),
            "agent_key": self._seams.pane_agent(current),
        }

    def overview(self) -> dict[str, Any]:
        """Every bot with the chats it knows and the panes bound to each, in one answer."""
        self._sync_bindings()
        directory = {str(p.get("pane_id")): p for p in self._seams.pane_directory()}
        bots: dict[BotKey, dict[str, Any]] = {}

        def bot(platform: str, account: str) -> dict[str, Any]:
            if (platform, account) not in bots:
                chats: dict[str, dict[str, Any]] = {}
                if (platform, account) in self._adapters:
                    for loc in self.locations(platform, account)["locations"]:
                        chat_id = str(loc.get("chat_id"))
                        chats[chat_id] = {"chat_id": chat_id, "title": str(loc.get("title") or ""),
                                          "kind": str(loc.get("kind") or ""),
                                          "supports_topics": bool(loc.get("supports_topics")),
                                          "bindings": []}
                bots[(platform, account)] = {"platform": platform, "account": account,
                                             "chats": chats, "orphans": []}
            return bots[(platform, account)]

        for platform, account in self.store.accounts():
            bot(platform, account)
        for b in self.store.bindings():
            entry = bot(b.platform, b.account)
            # A chat bound under another token (or never seen again) still shows up.
            # Untitled: a binding's title is the pane's name at bind time, not the chat's.
            chat = entry["chats"].setdefault(b.chat_id, {
                "chat_id": b.chat_id, "title": "", "kind": "",
                "supports_topics": bool(b.thread_id), "bindings": []})
            pane = self._pane_info(b, directory)
            usable = self._chat_usable(b.platform, b.account, b.chat_id, chat["kind"])
            chat["bindings"].append({**b.public(), "pane_id": self._seams.resolve_pane(b.pane_id) or b.pane_id,
                                     "created_at": b.created_at, "pane": pane,
                                     **({} if usable else {"needs_approval": True})})
            if not pane["exists"]:
                entry["orphans"].append(b.pane_id)
        for b in self.store.group_chat_bindings():
            entry = bot(b.platform, b.account)
            chat = entry["chats"].setdefault(b.chat_id, {
                "chat_id": b.chat_id, "title": "", "kind": "",
                "supports_topics": bool(b.thread_id), "bindings": []})
            group = self.group_chats.chat_now(b.group_chat_id)
            usable = self._chat_usable(b.platform, b.account, b.chat_id, chat["kind"])
            # A group chat's row: unbound from here like a pane's (unbind_many takes its id).
            chat["bindings"].append({**b.public(), "created_at": b.created_at, "pane": {
                "exists": True, "name": group.name if group is not None else b.title, "qualified_name": "",
                "workspace_path": group.workspace if group is not None else "", "display_status": "",
                "agent_key": ""}, **({} if usable else {"needs_approval": True})})
        return {"ok": True, "bots": [{**v, "chats": list(v["chats"].values())} for v in bots.values()]}

    async def unbind_many(self, pane_ids: list[str]) -> dict[str, Any]:
        """unbind() each pane (each chat is told, auto children are released) with one
        channels.changed at the end; a failure is reported per pane, not for the batch."""
        names = {str(p.get("pane_id")): str(p.get("name") or "") for p in self._seams.pane_directory()}
        results: list[dict[str, Any]] = []
        self._changed_hold += 1
        try:
            for pane_id in pane_ids:
                try:
                    if pane_id.startswith(GROUP_CHAT_PANE_PREFIX):
                        res = await self.group_chats.unbind(pane_id.removeprefix(GROUP_CHAT_PANE_PREFIX))
                        results.append({"pane_id": pane_id, "ok": True, "removed": bool(res.get("removed"))})
                        continue
                    res = await self.unbind(pane_id, pane_name=names.get(self._seams.resolve_pane(pane_id), ""))
                    results.append({"pane_id": pane_id, "ok": True, "removed": bool(res.get("removed"))})
                except Exception as exc:  # noqa: BLE001 — one bad row must not stop the rest
                    log.warning("channels: unbind of %s failed", pane_id, exc_info=True)
                    results.append({"pane_id": pane_id, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
        finally:
            self._changed_hold -= 1
        if not self._changed_hold and self._changed_missed:
            self._changed_missed = False
            await self._changed()
        return {"ok": True, "results": results}

    def focus_pane(self, pane_id: str) -> dict[str, Any]:
        """The pane a binding row names, as it is now: the window raises it by this id."""
        current = self._seams.resolve_pane(pane_id) if pane_id else ""
        if not current:
            return {"ok": False, "error": "pane not found"}
        return {"ok": True, "pane_id": current, "workspace_path": self._seams.pane_workspace(current)}


def _default_managed_username(manager_username: str) -> str:
    """``{manager}_{4 random}_bot``, the manager part cut to keep it within the username limit."""
    suffix = f"_{secrets.token_hex(2)}_bot"
    return f"{manager_username[:TELEGRAM_USERNAME_MAX - len(suffix)]}{suffix}"


_PLUGIN_PLATFORM_RE = re.compile(r"^ext\.[a-z0-9][a-z0-9.-]{2,155}$")


def _check_platform(platform: str) -> None:
    # A plugin platform's bot can be configured only while the Host announces it (the
    # adapter factory refuses otherwise), but it can always be listed, disabled or removed.
    if platform not in PLATFORMS and not _PLUGIN_PLATFORM_RE.match(platform or ""):
        raise ValueError(f"unknown platform {platform!r}")


def _check_account(account: str) -> None:
    if not _ACCOUNT_RE.match(account or ""):
        raise ValueError(f"invalid account id {account!r}")


def _bot_label(bot: BotKey) -> str:
    """How errors name a bot: the bare platform for "default", as they always have."""
    platform, account = bot
    return platform if account == DEFAULT_ACCOUNT else f"{platform}/{account}"


def _loc_log(msg: InboundMessage) -> str:
    """A chat location in the log: its bot and a hash of the chat, never the chat id."""
    return f"{_bot_label((msg.platform, msg.account))} chat={inbound.chat_hash(msg.location_key())}"


def _local_reset(resets_at: str) -> str:
    """An ISO 8601 reset time as the chat's usage-limit notice words it ("7/28 08:00",
    local time), or "" when there is none."""
    from ..pane_account_history import parse_event_time

    at = parse_event_time(resets_at)
    if at is None:
        return ""
    t = time.localtime(at)
    return f"{t.tm_mon}/{t.tm_mday} {t.tm_hour:02d}:{t.tm_min:02d}"


def _failure_text(exc: BaseException) -> str:
    """What the chat is told about a failed file: an OS error's reason only (its message
    names a folder on this computer), anything else redacted."""
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    if isinstance(exc, OSError):
        return type(exc).__name__
    return redact.redact_outgoing(str(exc))


def _default_media_root() -> Path:
    from ..applog import app_data_dir

    return media.media_root(app_data_dir())


def _default_pdf_root() -> Path:
    from ..applog import app_data_dir

    return pdf.pdf_root(app_data_dir())


def _with_turn_msgs(earlier: str, final: str) -> str:
    """``final`` (a turn's last message) with the chat-addressed MSG blocks its turn
    wrote in ``earlier`` messages put back in front, in the order written."""
    blocks = [(target, content) for target, content in msg_blocks(earlier)
              if target.split(":", 1)[0] in all_platforms() and ":" in target]
    if not blocks:
        return final
    rebuilt = [f"---MSG-START--- to: {target}\n{content}\n---MSG-END---" for target, content in blocks]
    return "\n\n".join([*rebuilt, final])


def _chat_msg_bodies(text: str) -> list[str]:
    """Bodies of the MSG blocks in a turn that are addressed to a chat sender."""
    return [content for target, content in msg_blocks(text)
            if target.split(":", 1)[0] in all_platforms() and ":" in target]


def _with_reply_quote(msg: InboundMessage, trusted: bool, report_ref: tuple[str, str] | None = None) -> str:
    """``msg.text`` under a quote of the message it natively replies to, when known.
    A reply to a report card (``report_ref``: title, path) names that report, quote or not.

    An untrusted author's text is left out: the allowlist screens who may reach a pane,
    and quoting would let anyone in the group speak through an allowed sender's reply.
    """
    report_header = ""
    if report_ref is not None:
        title, path = (" ".join(_strip_controls(part, keep="").split()) for part in report_ref)
        report_header = f'[Replying to report "{title}" — {path}]'
    quoted = msg.reply_to_text.strip()
    if not quoted:
        return f"{report_header}\n{msg.text}" if report_header else msg.text
    if not trusted:
        return f"{REPLY_QUOTE_OMITTED}\n{msg.text}"
    if len(quoted) > REPLY_QUOTE_MAX_CHARS:
        quoted = quoted[:REPLY_QUOTE_MAX_CHARS] + "…"
    # Every line (splitlines also breaks on \r, \u2028 ...) starts with "> ", so a quoted
    # MSG marker or "[Navide MSG]" prefix can never sit at the start of a line.
    lines = "\n".join(f"> {_strip_controls(line)}" for line in quoted.splitlines())
    name = " ".join(_strip_controls(msg.reply_to_sender, keep="").split())[:REPLY_QUOTE_NAME_MAX_CHARS]
    header = report_header or (f"[Replying to {name}]" if name else "[Replying to a message]")
    return f"{header}\n{lines}\n{msg.text}"


def _strip_controls(text: str, keep: str = "\t") -> str:
    """``text`` without C0/C1 control characters (ESC, ^C ...) other than ``keep``; a
    line break or tab in ``keep=""`` mode becomes a space."""
    return "".join(
        ch if ch in keep or unicodedata.category(ch) != "Cc" else (" " if ch in "\t\n\r" else "")
        for ch in text)


def _preview(msg: InboundMessage) -> str:
    return wake.preview(msg.text) or "📎"


def _typed_hint(buttons: list[tuple[str, str]], template: str = MSG_TYPED_HINT, platform: str = "") -> str:
    """The commands ``buttons`` stand for, for a platform that cannot show them; "" when
    none of them has a typed form."""
    commands = [f"{_typed_command(data, platform)} {label.split(' ', 1)[-1]}"
                for label, data in buttons if data in _CALLBACK_COMMANDS]
    return "\n" + template.format(commands=" · ".join(commands)) if commands else ""


def _typed_command(data: str, platform: str) -> str:
    if platform == "mattermost" and data in _MATTERMOST_BARE:
        return _CALLBACK_COMMANDS[data].lstrip("/")
    return _CALLBACK_COMMANDS[data]


def _words(platform: str, words: set[str]) -> set[str]:
    """``words``, and on Mattermost their bare forms too."""
    return words | {w.lstrip("/") for w in words} if platform == "mattermost" else words


def _reconnect_arg(text: str, platform: str, identity: str) -> str | None:
    """What follows /reconnect ("" for none; the bare word too where "/" cannot be typed
    first, as _words), or None when ``text`` is not /reconnect."""
    head, _, rest = quick_menu.strip_mention(text, identity).partition(" ")
    word, rest = _command_word(head), rest.strip()
    if word in RECONNECT_WORDS:
        return rest
    if word not in _words(platform, RECONNECT_WORDS):
        return None
    # Bare, only the whole message is the command ("reconnect", "reconnect 2", "reconnect
    # <a pane to reconnect>"): "reconnect the db first" is still a message for the pane.
    return rest if not rest or rest.isdigit() or _reconnect_named(_reconnect_rows(), rest) else None


def _reconnect_rows() -> list[Any]:
    """The panes /reconnect lists: those whose connection to Navide's tools dropped."""
    from .. import agent_messaging, mcp_connect_watch

    return [e for e in agent_messaging.list_panes() if mcp_connect_watch.state(e.pane_id)]


def _reconnect_where(e: Any) -> str:
    """"workspace/pane": the same name can be open in two workspaces."""
    return os.path.basename(e.workspace_path.rstrip("/\\")) + "/" + e.name


def _reconnect_named(rows: list[Any], choice: str) -> list[Any]:
    want = choice.casefold()
    return [e for e in rows if want in (e.name.casefold(), _reconnect_where(e).casefold())]


def _wake_words(platform: str) -> set[str]:
    return _words(platform, WAKE_WORDS)




def fresh_buttons(lang: str) -> list[tuple[str, str]]:
    """For a binding whose conversation cannot be resumed: a new one, or unlink."""
    return [(wake.text(lang, "fresh_button"), FRESH_CALLBACK), (wake.text(lang, "unlink_button"), UNLINK_CALLBACK)]


def unlink_buttons(lang: str) -> list[tuple[str, str]]:
    return [(wake.text(lang, "unlink_button"), UNLINK_CALLBACK)]


def _offer_buttons(lang: str, binding: Binding) -> list[tuple[str, str]]:
    """What the chat of a pane that is not online can do: wake its conversation back, start a
    new one where none is known, or (always) unlink."""
    if binding.workspace_path and binding.session_id:
        return wake_buttons(lang)
    if binding.workspace_path and binding.agent:
        return fresh_buttons(lang)
    return unlink_buttons(lang)


def _clear_draft_request_id(text: str) -> str:
    """The prompt id in ``/cancel <id>``, or ''."""
    parts = (text or "").split()
    return parts[1].lower() if len(parts) == 2 and _command_word(parts[0]) in CANCEL_WORDS else ""


def _command_word(text: str) -> str:
    word = (text or "").strip().lower()
    if word.startswith("/") and "@" in word:
        word = word.split("@", 1)[0]
    return word


def _is_stop_word(text: str) -> bool:
    word = (text or "").strip().lower()
    if word.startswith("/") and "@" in word:
        word = word.split("@", 1)[0]  # Telegram group command form: /stop@navide_bot
    return word in STOP_WORDS


def _mask_secret(secret: dict[str, Any]) -> str:
    for value in secret.values():
        if isinstance(value, str) and value:
            return f"{value[:4]}…{value[-4:]}" if len(value) > 12 else "••••"
    return ""


def _size(n: Any) -> str:
    """Bytes as a short GB/MB figure for a chat line; "-" when unknown."""
    if not isinstance(n, int) or n < 0:
        return "-"
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f} GB"
    return f"{n / (1 << 20):.0f} MB"


def _reclaim_skipped_text(lang: str, skipped: list[dict[str, Any]]) -> str:
    """'Skipped 3: 2 used by a schedule, 1 still running something'; "" for none."""
    rows = [r for r in skipped if isinstance(r, dict) and r.get("count")]
    if not rows:
        return ""
    reasons = quick_menu.text(lang, "reclaim_skip_separator").join(
        quick_menu.text(lang, f"reclaim_skip_{r['reason']}", count=r["count"]) for r in rows)
    return quick_menu.text(lang, "resource_reclaim_skipped", count=sum(r["count"] for r in rows), reasons=reasons)


def _pane_lines(rows: list[dict[str, Any]]) -> str:
    return "\n".join(f"• {r.get('name') or r.get('pane_id')} {_size(r.get('bytes'))}" for r in rows)
