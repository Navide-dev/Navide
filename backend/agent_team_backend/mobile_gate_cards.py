"""Agents' change requests (change_gate) as confirmation cards on the paired phones.

apps/docs/mobile/protocol.md, "Confirmation cards". Every request the gate
files and shows in the window becomes one ``mobile.confirm`` for every
trusted phone, worded as the window's card (change_gate_text.window_card).
The first decision wins wherever it is made: a phone's answer goes through
change_gate.decide, as a press in the window or on Telegram does, and a
decision made anywhere else clears the phones' card.

Only what the phone's own settings would let it decide becomes a card: never
what changes who or what this machine trusts, never a card the gate keeps to
the main window or to a direct chat. The relay reads cards in the clear, so
a card's words are masked like a chat's that is not direct: secrets and
share links never reach the phone.
"""

from __future__ import annotations

import secrets
from typing import Any

from . import card_paths, card_values, change_gate

#: Every gate card's confirmId starts with this; a settings card's id is
#: base64url and has no ":" in it, so the two never meet.
ID_PREFIX = "gate:"
#: A card's body and each item's text are cut here, and a request with more
#: items stays in the window and the chat: the frame stays under the relay's
#: 16 KiB (a frame the relay still refuses is simply not on the phone).
BODY_MAX = 1500
LABEL_MAX = 300
ITEMS_MAX = 40


#: The kinds whose card a phone is sent in full, each one named: a kind added
#: later goes with its items' names only, and says that the rest is hidden,
#: until what its card shows was checked for values a key could be in
#: (card_values) and it is added here.
PHONE_KINDS = frozenset({
    "account.add", "account.delete", "account.rename", "account.reorder", "account.sign_in",
    "app_update.channel_beta", "app_update.download", "app_update.install", "app_update.settings",
    "channel.bind", "channel.remove", "channel_bot.remove", "commander.create", "developer.sign_in",
    "developer_key.register", "developer_member.add", "developer_member.remove", "execution.disable",
    "execution.enable", "execution.remove", "failover.policy", "group_chat.create", "group_chat.delete",
    "group_chat.members", "group_chat.update", "guard_allow.add_exemption", "guard_allow.add_pattern",
    "guard_allow.branches.remove", "guard_allow.builtin.set_level", "guard_allow.remove_pattern",
    "guard_allow.rules.add", "guard_allow.rules.remove", "guard_allow.terminal.set_category", "mcp_server.add",
    "mcp_server.command", "mcp_server.disable", "mcp_server.enable", "mcp_server.update", "memory.restore",
    "memory.update", "pane.collapse", "pane.expand", "pane.minimize", "pane.mute", "pane.reorder",
    "pane.restore", "pane.unmute", "plan.approve", "plan.archive", "plan.delete", "plan.pin", "plan.rename",
    "plan_note.delete", "plan_note.edit", "plan_todo.delete", "plan_todo.edit", "plugin.agent_write",
    "plugin.backend_run", "plugin.browser_write", "plugin.disable", "plugin.enable", "plugin.git_account_add",
    "plugin.git_account_bind", "plugin.git_account_use", "plugin.group_members", "plugin.install",
    "plugin.install_file", "plugin.issue_dispatch", "plugin.issue_spawn", "plugin.keybindings",
    "plugin.network_on", "plugin.notify_agents_off", "plugin.notify_agents_on", "plugin.open_panes",
    "plugin.prerelease", "plugin.purge", "plugin.remove", "plugin.restart", "plugin.resume_all",
    "plugin.rollback", "plugin.send_to_pane", "plugin.setting", "plugin.share_chat", "plugin.share_publish",
    "plugin.update", "plugin.web_port", "plugin.workspace_write", "plugin_dev.reload", "plugin_dev.remove",
    "plugin_pack.remove", "plugin_version.publish", "plugin_version.publish_changed", "plugin_version.yank",
    "scheduler.disable", "scheduler.enable", "scheduler.remove", "scheduler.run_now", "scheduler.update",
    "setting.set", "share.create", "share.export", "share.extend", "share.import", "share.import_command",
    "share.purge", "share.rekey", "share.revoke", "ship_log.detection_confirm", "ship_log.detection_dismiss",
    "skill.create", "skill.delete", "skill.delivery", "skill.install", "skill.migrate", "skill.restore",
    "skill.update", "tab.reorder", "testplace.code_revoke", "testplace.join", "testplace.leave",
    "testplace.promote", "webhook.attended", "webhook.create", "webhook.create_unguarded", "webhook.disable",
    "webhook.enable", "webhook.rotate", "window.detach_group", "workspace.pin", "workspace.remove",
    "workspace.rename", "workspace.unpin",
})


def phone_may_decide(request: dict[str, Any]) -> bool:
    """Whether a gate request gets a phone card: a pending request the
    window shows, of a kind that does not change what this machine trusts
    and whose card the gate does not keep to the window or a direct chat."""
    kind = str(request.get("kind") or "")
    area = kind.split(".", 1)[0]
    return (
        request.get("status") == "pending"
        and bool(request.get("request_id"))
        and area not in change_gate.TRUST_KINDS
        and kind not in change_gate.WINDOW_ONLY_KINDS
        and kind not in change_gate.DM_ONLY_KINDS
        and kind not in change_gate.BUTTON_ONLY_KINDS
        and len(request.get("items") or []) <= ITEMS_MAX
    )


def _shown(text: str, limit: int) -> str:
    """``text`` as the phone may see it: secrets masked, share links cut and
    their keys dropped (channels' own rules for a chat that is not direct),
    then the relay's credential patterns masked (mobile_mask), and only then
    cut, never inside a mask."""
    from . import mobile_mask
    from .channels import redact, share_cmds

    text = mobile_mask.mask_secrets(share_cmds.mask_links(redact.redact_secret_strict(str(text or ""))))
    return mobile_mask.cut_chars(text, limit)


def _hides(text: str, said: str) -> bool:
    """Whether ``said`` is ``text`` masked or cut, not only tidied."""
    return str(text or "") != said


def card_words(request: dict[str, Any], lang: str
               ) -> tuple[str, str, list[dict[str, str]], dict[str, str], dict[str, Any]]:
    """The card's (title, body, items, phone item id -> request item id,
    wording). Items get positional ids (``i0``, ``i1`` …): a request's own
    item ids can be paths or names, and are never sent. ``wording`` is the
    window card's warning, button labels, "requested by" line and
    destination under their wire names (protocol.md "confirm-wording/v1"),
    masked like the rest; a field the window card has none of is left out."""
    from . import change_gate_text

    if str(request.get("kind") or "") not in PHONE_KINDS:
        request = card_values.names_only(request)
    sent = card_paths.short(card_values.for_sending(request))
    hidden = bool(sent.get("hidden_content"))
    card = change_gate_text.window_card(sent, lang)
    body = "\n".join(line for line in [*card.get("lead", []), *card.get("lines", []), *card.get("notes", [])] if line)
    items: list[dict[str, str]] = []
    ids: dict[str, str] = {}
    for n, item in enumerate(card.get("items", [])):
        lines = ([item["group"]] if item.get("group") else []) + [str(x) for x in item.get("lines", [])]
        whole = "\n".join(lines)
        said = _shown(whole, LABEL_MAX)
        hidden = hidden or _hides(whole, said)
        phone_id = f"i{n}"
        ids[phone_id] = str(item.get("id") or "")
        items.append({"id": phone_id, "label": said})
    wording: dict[str, Any] = {}
    warning = card.get("warning")
    if isinstance(warning, dict) and warning.get("tone") and warning.get("text"):
        wording["warning"] = {"tone": str(warning["tone"]), "text": _shown(str(warning["text"]), LABEL_MAX)}
    for key, wire in (("approve_label", "approveLabel"), ("reject_label", "rejectLabel"),
                      ("approve_label_template", "approveLabelTemplate"), ("requested_by", "requestedBy"),
                      ("destination", "destination")):
        if card.get(key):
            wording[wire] = _shown(str(card[key]), LABEL_MAX)
    title = _shown(str(card.get("title") or ""), LABEL_MAX)
    said = _shown(body, BODY_MAX)
    if hidden or _hides(body, said) or _hides(card.get("title") or "", title):
        # Last, and never cut itself: a body that is too long gives way to it.
        note = change_gate_text.s("hidden_content", lang)
        said = "\n".join(line for line in (_shown(body, BODY_MAX - len(note) - 1), note) if line)
    return title, said, items, ids, wording


#: Gate kinds that carry out a phone catalog action, by that action's id.
KIND_ACTIONS = {
    "share.revoke": "share.revoke",  # share_revoke and share_revoke_all file this kind
    "account.delete": "cli_profiles.delete",
    "channel_bot.remove": "channels.bot.remove",
    "channel.remove": "channels.binding.unbind",
}


def destructive(request: dict[str, Any]) -> bool:
    """Whether the request does what a destructive catalog action does."""
    from .mobile_settings import action_by_id

    action = action_by_id(KIND_ACTIONS.get(str(request.get("kind") or ""), ""))
    return action is not None and action.destructive


def notice_only(request: dict[str, Any]) -> bool:
    """Whether the request is answered on the computer's card alone: the
    phone shows it as a notice, with no buttons (as a chat does)."""
    return str(request.get("kind") or "") in change_gate.NOTICE_ONLY_KINDS


def new_confirm_id() -> str:
    return ID_PREFIX + secrets.token_urlsafe(16)


def outcome(status: str, answering: list[bool]) -> str:
    """What a settled request's card tells the phones (as mobile_settings._outcome)."""
    if status == "expired":
        return "expired"
    if status == "completed" and True in answering:
        return "approved"
    if status == "rejected" and False in answering:
        return "rejected"
    return "decided_elsewhere"
