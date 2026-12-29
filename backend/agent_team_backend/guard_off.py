"""What an agent may do unasked while Guard is off.

With Guard's master switch off, a change an agent makes is carried out at
once, recorded and told to the user, instead of waiting on a card. Three
sorts are still asked, exactly as with Guard on (the user's choice,
2026-12-25): a deletion that cannot be brought back, Guard's own settings, and
letting a new person or device in. A kind of two sorts is asked if either is.
What is written over and cannot be put back, and a developer key that takes
another's place, are carried out too; the notice and the record say so.

Every kind of the change gate is listed on one side or the other; one that is
on neither is asked, and tests/test_guard_off.py fails until it is placed.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import re
import unicodedata
from typing import Any

log = logging.getLogger(__name__)

#: How long to wait for the switch when nothing has read it yet.
READ_S = 2.0
#: What the audit says of a change nobody was asked about.
WHY = "Guard is off, so this was not asked"

#: Cannot be brought back.
IRREVERSIBLE = frozenset({
    # A group chat takes its messages with it.
    "account.delete", "channel_bot.remove", "developer_member.remove", "device.rebuild_trust",
    "device.unpair", "group_chat.delete", "pairing.remove", "plan_note.delete", "plan_todo.delete",
    "plugin.purge", "plugin.remove", "plugin_version.yank", "share.purge",
})
#: Settings whose change deletes something (a longer retention never gets here:
#: settings_changes applies it at once).
IRREVERSIBLE_SETTINGS = frozenset({"agent_message_log.retention_days"})
#: Guard's own settings (with every ``guard.`` setting, see :func:`asks`). A
#: plugin's network limit is a switch of the Guard page, and one taken off now
#: stays off once Guard is on again.
GUARD_RULES = frozenset({
    "guard_allow.add_exemption", "guard_allow.add_pattern", "guard_allow.branches.remove",
    "guard_allow.builtin.set_level", "guard_allow.remove_pattern", "guard_allow.rules.add",
    "guard_allow.rules.remove", "guard_allow.terminal.set_category", "plugin.network_off",
})
#: Lets a new person or device in, or lets outsiders start work.
LETS_IN = frozenset({
    "channel.bind_group", "channel.bind_new_chat", "device.approve_access", "device.confirm_pairing",
    "developer_member.add", "device.unblock", "pairing.approve", "webhook.create",
    "webhook.create_unguarded", "webhook.enable", "webhook.unattended_on",
})
#: Not a protection: the user types the sign-in, or the card follows Guard by
#: itself (folder_start).
NEEDS_THE_USER = frozenset({
    "folder.start", "plugin.web_credential_enter",
})
ASKED = IRREVERSIBLE | GUARD_RULES | LETS_IN | NEEDS_THE_USER

DIRECT = frozenset({
    "account.add", "account.rename", "account.reorder", "account.sign_in", "account.switch",
    "app_update.channel_beta", "app_update.download", "app_update.install", "app_update.settings",
    "channel.bind", "channel.remove", "commander.create", "developer.apply", "developer.sign_in",
    "developer_key.register", "device.block", "device.defer",
    "execution.disable", "execution.enable", "execution.remove",
    "failover.policy", "group_chat.create", "group_chat.members", "group_chat.update",
    "mcp_server.add", "mcp_server.command", "mcp_server.disable", "mcp_server.enable", "mcp_server.update",
    "memory.restore", "memory.update", "pane.collapse", "pane.expand", "pane.minimize", "pane.mute",
    "pane.new_conversation", "pane.reorder", "pane.restore", "pane.unmute", "pane.wake_elsewhere",
    "pane.wake_key_unclear", "plan.approve", "plan.archive", "plan.delete", "plan.pin", "plan.rename",
    "plan.unarchive", "plan.unpin", "plan_note.edit", "plan_todo.edit", "plugin.action_confirm",
    "plugin.agent_write", "plugin.backend_run", "plugin.browser_write", "plugin.disable", "plugin.enable",
    "plugin.git_account_add", "plugin.git_account_bind", "plugin.git_account_use", "plugin.group_members",
    "plugin.install", "plugin.install_file", "plugin.issue_dispatch", "plugin.issue_spawn",
    "plugin.keybindings", "plugin.network_on", "plugin.notify_agents_off",
    "plugin.notify_agents_on", "plugin.open_panes", "plugin.prerelease", "plugin.restart",
    "plugin.resume_all", "plugin.rollback", "plugin.send_to_pane", "plugin.setting", "plugin.share_chat",
    "plugin.share_publish", "plugin.update", "plugin.web_credential_use", "plugin.web_port",
    "plugin.web_credential_use_high", "plugin.workspace_write", "plugin_dev.reload", "plugin_dev.remove", "plugin_pack.remove",
    "plugin_version.publish", "plugin_version.publish_changed", "scheduler.disable", "scheduler.enable",
    "scheduler.remove", "scheduler.run_now", "scheduler.update", "setting.set", "share.create",
    "share.export", "share.extend", "share.import", "share.import_command", "share.rekey", "share.revoke",
    "ship_log.detection_confirm", "ship_log.detection_dismiss", "skill.create", "skill.delete",
    "skill.delivery", "skill.install", "skill.migrate", "skill.restore", "skill.update", "tab.reorder",
    "testplace.code_revoke", "testplace.join", "testplace.leave", "testplace.promote", "webhook.attended",
    "webhook.disable", "webhook.rotate", "window.detach_group", "workspace.pin", "workspace.remove",
    "workspace.rename", "workspace.unpin",
})

#: Writes over or removes something. Each target says ``kept`` when nothing is
#: lost, or the record holds what was there (:func:`may_keep`); the notice and
#: the record say so of one that does not (the user's choice, 2026-12-25).
#: Importing a whole settings file is not share.import: the user does that by
#: hand in Settings, and it asks there.
KEPT = frozenset({
    "execution.remove", "mcp_server.command", "mcp_server.update", "memory.update", "plan_note.edit",
    "plan_todo.edit", "plugin_pack.remove", "share.import", "share.import_command", "skill.update",
})
#: The ones of these that delete: asked when a target does not say ``kept``.
KEPT_OR_ASKED = frozenset({"execution.remove", "plugin_pack.remove"})
#: The longest text the record keeps to put something back from.
KEEP_MAX = 200_000

#: A secret named in words the other rules do not know, with a value after it.
_SECRET_SAID = re.compile(
    r"(?:密碼|密码|口令|帳密|账密|金鑰|密鑰|密钥|權杖|权杖|令牌|パスワード|暗証番号|秘密鍵|비밀번호|암호|토큰|トークン"
    r"|(?:비밀|액세스|API) ?키|(?:API|秘密|アクセス) ?キー|passwort|kennwort|(?:api|zugangs|zugriffs|geheim)-?schlüssel"
    r"|mot de passe|jeton|clé (?:api|secrète|privée|d['’]accès)"
    r"|contraseña|clave|ficha de acceso|senha|chave (?:da api|de api|api|secreta|privada|de acesso)"
    r"|пароль|токен|(?:секретный|закрытый) ключ|ключ (?:api|доступа)|api[- ]?ключ"
    r"|mật khẩu|mã thông báo|khóa (?:api|bí mật|riêng)"
    r"|password|passwd|token|(?:api|secret|access|encryption|private)[ _-]?key|passphrase|passcode|_pass|credentials?)"
    # One run of blanks and marks at a time: two side by side take a time the
    # square of their length.
    r"[ \t\"'`*]*(?:[(（][^)）\n]{0,30}[)）][ \t\"'`*]*)?"
    r"(?:[:：=＝|][ \t]*[^\s|]|(?:是|は|is\b)[ \t]*[!-~])", re.IGNORECASE)

#: What a plugin's own confirmation says when it is about one of the asked
#: sorts: deleting, Guard's settings, or letting someone in. A plugin's words
#: are all there is to go by; one that says none of this is carried out.
_PLUGIN_SAYS = re.compile("|".join((
    r"\b(delet|remov|eras|purg|wip(e|ing)|destroy|trash|revok|uninstall|overwrit|truncat|discard|drop(s|ped|ping)?\b"
    r"|(clear|empt(y|ie)|reset)(s|ed|d|ing|ting)?\b)",
    r"permanent|irreversibl|(cannot|can't|can not) be undone",
    r"(?<![a-z])guard(?![a-z])|allow.?list|\b(pair(s|ed|ing)?\b|invit|unblock)|grant\w{0,10} access"
    r"|add (an? |the )?(new )?(member|user|person|people|device)",
    "刪除|删除|移除|清除|清空|抹除|銷毀|销毁|覆寫|覆盖|覆蓋|撤銷|撤销|永久|無法復原|无法恢复|不可復原|不可恢复"
    "|重設|重设|重置|捨棄|舍弃|丟棄|丢弃",
    "配對|配对|邀請|邀请|解除封鎖|解除封锁|允許清單|允许列表|(新增|加入|添加).{0,6}(成員|成员|裝置|设备|使用者|用户)",
    "削除|消去|上書き|元に戻せ|ペアリング|招待|삭제|제거|덮어쓰|되돌릴 수 없|페어링|초대"
    "|クリア|リセット|破棄|空にする|지우|지웁|초기화|비우|폐기",
    r"lösch|entfern|überschreib|unwiderruflich|koppel|einlad|supprim|effac|écras|irréversibl|définitiv|appair|invit",
    r"elimin|borr(ar|a|e)|sobrescrib|irrevers|emparej|exclu(ir|i|são)|apag(ar|a|ue)|remover|convid|parear|emparelh",
    r"\b(ge)?leer(en|t)\b|zurück(ge)?setz|verw[eio]rf|\bvid(e[rz]|ée?s?)\b|réinitialis|vac[ií]a|restablec|descart"
    r"|limp(iar\w*|ar|e)\b|esvazi|redefin",
    "сброс|сбрас|отброс|đặt lại|làm trống|loại bỏ|удал|стереть|очист|перезапис|безвозврат|необратим|сопряж|приглас|xóa|xoá|gỡ bỏ|ghi đè|không thể hoàn tác|ghép nối|mời",
)), re.IGNORECASE)

#: Whose changes this is about: a pane, a plugin, or a program outside Navide
#: the user let connect. A menu the user opened in a chat (``channel``) and
#: another machine (``remote``) are asked as before.
ACTORS = frozenset({"pane", "plugin", "external"})

#: What the outside program making the current call says it is.
outside_client: contextvars.ContextVar[str] = contextvars.ContextVar("outside_client", default="")


def note_client(ctx: Any) -> None:
    """Remember what a program calls itself, for its changes' record: the name it
    connected with, else its User-Agent (each request here is a session of its
    own, so the name is often gone). Its own word, never checked."""
    try:
        name = ctx.session.client_params.clientInfo.name
    except AttributeError:
        name = ""
    if not name:
        headers = getattr(getattr(ctx.request_context, "request", None), "headers", None) or {}
        name = str(headers.get("user-agent") or "").split(" ")[0]
    outside_client.set(name if isinstance(name, str) else "")


def named(actor: dict[str, Any]) -> dict[str, Any]:
    """``actor`` with what a program outside Navide calls itself, kept apart
    from ``pane_name``: anyone may call themselves by a pane's name."""
    from .change_gate_text import clean

    name = clean(outside_client.get()) if actor.get("kind") == "external" else ""
    return {**actor, "client_name": name} if name else actor


def may_keep(*texts: str) -> bool:
    """Whether the record may hold these to put something back from: not too
    long, and nothing in them reads as a secret, which it must never hold: to
    any of the rules there are, as asking once too often costs little."""
    from .channels import redact
    from .guard import engine

    return (sum(len(text) for text in texts) <= KEEP_MAX
            and not any(_SECRET_SAID.search(unicodedata.normalize("NFKC", text)) for text in texts)
            and all(hide(text) == text for text in texts
                    for hide in (redact.redact_always, redact.redact_secret_strict, engine.redact)))


def gone(kind: str, item: dict[str, Any]) -> bool:
    """Whether what ``kind`` wrote over there is lost: not ``kept``, nor a
    memory whose last version Navide keeps by itself (``last_kept``)."""
    return kind in KEPT and item.get("kept") is not True and item.get("last_kept") is not True


def _plugin_words(target: dict[str, Any]) -> str:
    """All a plugin says of an action it asks to have confirmed."""
    detail = target.get("detail") if isinstance(target.get("detail"), dict) else {}
    said = [target.get("label"), detail.get("destination"), *(detail.get("text_lines") or [])]
    return unicodedata.normalize("NFKC", "\n".join(str(text) for text in said if text))


def _settings(targets: list[dict[str, Any]]) -> set[str]:
    """The settings a ``setting.set`` is about."""
    details = [target.get("detail") if isinstance(target.get("detail"), dict) else {} for target in targets]
    return {str(key or "") for key in (*(t.get("id") for t in targets), *(d.get("setting") for d in details))}


def keeps(kind: str, targets: list[dict[str, Any]]) -> bool:
    """Whether ``kind`` changes Guard's own settings or lets someone in: any words the pane was given since
    end the instruction for it (user_commands.verify, ``strict``), also those that ended none in 0.2.59."""
    return kind in GUARD_RULES | LETS_IN or (kind == "setting.set" and any(key.startswith("guard.") for key in _settings(targets)))


def asks(kind: str, targets: list[dict[str, Any]]) -> bool:
    """Whether ``kind`` is asked with Guard off too."""
    if kind not in DIRECT or kind in ASKED:
        return True
    if kind in KEPT_OR_ASKED:
        return any(target.get("kept") is not True for target in targets) or not targets
    if kind == "plugin.action_confirm":
        return any(_PLUGIN_SAYS.search(_plugin_words(target)) for target in targets) or not targets
    if kind != "setting.set":
        return False
    for target in targets:
        detail = target.get("detail") if isinstance(target.get("detail"), dict) else {}
        if any(str(key or "").startswith("guard.") or key in IRREVERSIBLE_SETTINGS
               for key in (target.get("id"), detail.get("setting"))):
            return True
    return not targets


def needs_latest(kind: str, targets: list[dict[str, Any]]) -> bool:
    """Whether ``kind`` waits for the user's latest word to be read (user_commands.verify, ``latest``): what is
    asked with Guard off too, and what leaves nothing to go back to: a link or key that stops working, or a text
    written over that is not kept (:func:`gone`)."""
    from .change_gate_text import CANNOT_UNDO

    return kind in CANNOT_UNDO or asks(kind, targets) or any(
        gone(kind, target) or target.get("label_key") == "developer_key_replace" for target in targets)


async def is_off() -> bool:
    """Guard's master switch is off. Unknown or unreadable counts as on."""
    from .guard import runtime

    guard = runtime.master_cached()
    if guard is None:
        try:
            guard = await asyncio.wait_for(asyncio.to_thread(lambda: runtime.store().master_enabled()), READ_S)
        except Exception as error:  # noqa: BLE001 - unknown counts as on
            log.warning("guard_off: Guard's switch could not be read, taken as on: %r", error)
            return False
    return guard is False


async def carries_out(actor: dict[str, Any], kind: str, targets: list[dict[str, Any]]) -> bool:
    """Whether this change is carried out unasked."""
    return actor.get("kind") in ACTORS and not asks(kind, targets) and await is_off()


async def read_outside(actor: dict[str, Any]) -> bool:
    """Whether the pane has read content from outside; said in the notice."""
    from .guard import taint

    pane_id = str(actor.get("pane_id") or "")
    if not pane_id:
        return False
    try:
        return await asyncio.to_thread(taint.is_tainted, pane_id)
    except Exception as error:  # noqa: BLE001 - only the notice's wording depends on it
        log.warning("guard_off: could not tell what a pane has read: %r", error)
        return False
