"""Agents' change requests (change_gate) as confirmation cards on the paired phones.

apps/docs/mobile/protocol.md, "Confirmation cards". Every request the gate
files and shows in the window becomes a ``mobile.confirm`` for each
trusted phone, worded as the window's card (change_gate_text.window_card).
The first decision wins wherever it is made: a phone's answer goes through
change_gate.decide, as a press in the window or on Telegram does, and a
decision made anywhere else clears the phones' card.

Only what the phone's own settings would let it decide becomes a card: never
what changes who or what this machine trusts, never a card the gate keeps to
the main window or to a direct chat. A card is sealed for its phone, and its
words are masked like a chat's that is not direct while Guard is on: then
secrets are masked and share links cut.
"""

from __future__ import annotations

import secrets
from typing import Any

from . import change_gate

#: Every gate card's confirmId starts with this; a settings card's id is
#: base64url and has no ":" in it, so the two never meet.
ID_PREFIX = "gate:"
#: A card's body and each item's text are cut here, and a request with more
#: items stays in the window and the chat: most cards stay under what may be
#: sealed for a phone (mobile_e2e.INNER_MAX); one over it is simply not on the
#: phone.
BODY_MAX = 1500
LABEL_MAX = 300
ITEMS_MAX = 40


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
        and (kind in change_gate.PHONE_TOO_KINDS
             or kind not in change_gate.DM_ONLY_KINDS | change_gate.BUTTON_ONLY_KINDS)
        and len(request.get("items") or []) <= ITEMS_MAX
        and (kind not in change_gate.PHONE_TOO_KINDS or _fits(request))
    )


def _fits(request: dict[str, Any]) -> bool:
    """Whether every item is shown whole: what is said yes to is what is listed
    (another language can be a little longer than the English one)."""
    from . import change_gate_text

    def size(item: dict[str, Any]) -> int:
        return len("\n".join(change_gate_text.item_lines(request, item, "en")))

    return all(size(item) <= LABEL_MAX - 60 for item in request.get("items") or [])


def _shown(text: str, limit: int) -> str:
    """``text`` as the phone may see it, while Guard is on: secrets masked, share links cut and
    their keys dropped (channels' own rules for a chat that is not direct),
    then the relay's credential patterns masked (mobile_mask), and only then
    cut, never inside a mask."""
    from . import mobile_mask, mobile_words

    text = mobile_words.shown(str(text or ""), mobile_words.read_max(limit))
    return mobile_mask.cut_chars(text, limit)


def card_words(request: dict[str, Any], lang: str
               ) -> tuple[str, str, list[dict[str, str]], dict[str, str], dict[str, Any]]:
    """The card's (title, body, items, phone item id -> request item id,
    wording). Items get positional ids (``i0``, ``i1`` …): a request's own
    item ids can be paths or names, and are never sent. ``wording`` is the
    window card's warning, button labels, "requested by" line and
    destination under their wire names (protocol.md "confirm-wording/v1"),
    masked like the rest; a field the window card has none of is left out."""
    from . import change_gate_text, mobile_words

    with mobile_words.for_a_phone():
        card = change_gate_text.window_card(request, lang)
    body = "\n".join(line for line in [*card.get("lead", []), *card.get("lines", []), *card.get("notes", [])] if line)
    items: list[dict[str, str]] = []
    ids: dict[str, str] = {}
    for n, item in enumerate(card.get("items", [])):
        lines = ([item["group"]] if item.get("group") else []) + [str(x) for x in item.get("lines", [])]
        phone_id = f"i{n}"
        ids[phone_id] = str(item.get("id") or "")
        items.append({"id": phone_id, "label": _shown("\n".join(lines), LABEL_MAX)})
    wording: dict[str, Any] = {}
    warning = card.get("warning")
    if isinstance(warning, dict) and warning.get("tone") and warning.get("text"):
        wording["warning"] = {"tone": str(warning["tone"]), "text": _shown(str(warning["text"]), LABEL_MAX)}
    for key, wire in (("approve_label", "approveLabel"), ("reject_label", "rejectLabel"),
                      ("approve_label_template", "approveLabelTemplate"), ("requested_by", "requestedBy"),
                      ("destination", "destination")):
        if card.get(key):
            wording[wire] = _shown(str(card[key]), LABEL_MAX)
    return _shown(str(card.get("title") or ""), LABEL_MAX), _shown(body, BODY_MAX), items, ids, wording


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
