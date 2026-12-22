"""What a confirmation card may say once it leaves this computer.

The window's card masks a value by its name and shape, and a key can look like
neither. A phone's card can be read on the way and a chat's stays in somebody
else's cloud, a direct chat as much as a group, so both are worded from
``for_sending(request)`` instead of the request itself: environment variables
by name only, a URL down to its host, and nothing in a command or a setting's
value that does not read as a name. The window keeps the whole of it.
"""

from __future__ import annotations

import re
from typing import Any

#: A URL in a command or on its own: its scheme, then everything up to a space,
#: a quote or what ends a word in a shell, so a command after it still shows.
#: ``&`` ends it unless a query's next field follows.
_URL = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)((?:[^\s'\"`;|<>()$&]|&(?=[\w.%\[\]-]+=))*)")
_HOST = re.compile(r"([A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?")
#: A run long enough to be a key. A path is judged part by part.
_RUN = re.compile(r"[A-Za-z0-9_+.~-]{16,}")
#: Beside words, a name has short numbers and versions between its separators.
_NUMBER = re.compile(r"[vV]?\d{1,4}")
_CAMEL = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
_HIDDEN = "***"


def _reads_as_word(part: str) -> bool:
    """Whether letters between separators are a word or a CamelCase name: a
    key's upper and lower case change every letter or two."""
    if not part.isalpha():
        return not part or bool(_NUMBER.fullmatch(part))
    if part.islower() or part.isupper():
        return len(part) <= 24
    words = _CAMEL.findall(part)
    return len(part) < 8 or len(part) >= 4 * len(words)


def _hide_run(match: re.Match[str]) -> str:
    """A run stays only when every part of it reads as a name's
    (``web-app-2026``); a key mixes letters and digits within a part."""
    run = match.group(0)
    return run if all(_reads_as_word(part) for part in re.split(r"[-_.+~]", run)) else _HIDDEN


def _host_only(match: re.Match[str]) -> str:
    """A URL down to its host: a sign-in, a path or a query can be the key.
    The host is never guessed: one that does not read as a host, or an ``@``
    after a ``:`` the sign-in was not cut at, hides it all."""
    scheme, rest = match.groups()
    authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
    after = rest[len(authority):]
    host = authority.rpartition("@")[2]
    if not _HOST.fullmatch(host) or ("@" in after and ":" in authority):
        return scheme + _HIDDEN
    host = ".".join(_RUN.sub(_hide_run, label) for label in host.split("."))
    return scheme + host + (after if after in ("", "/") else "/…")


def _without_values(text: str) -> str:
    """What a command runs or connects to, for a card sent away. A short
    value, or one made of words, still shows."""
    from .channels import redact

    # First what can be told on the whole text: a base64 key has "/" in it.
    text = redact.redact_secret_strict(text).replace(redact.REDACTED, _HIDDEN)
    out, at = [], 0
    for match in _URL.finditer(text):
        out += [_RUN.sub(_hide_run, text[at:match.start()]), _host_only(match)]
        at = match.end()
    return "".join([*out, _RUN.sub(_hide_run, text[at:])])


#: Detail fields whose value somebody typed for a program: cut before they are sent.
CUT_FIELDS = frozenset({"command", "url", "new_value", "from", "to"})
#: The other fields a card shows, checked to be names, choices, counts, or text
#: the user is asked to read. ``env_values`` is sent as ``env``. A field in
#: neither set is sent as ``***``: a new one is a decision, here or above.
CHECKED_FIELDS = frozenset({
    "account", "action", "add", "added", "also_resume", "application", "archived", "asker", "beta_warning",
    "bind_pane", "block_hint", "body_pane", "bot", "budget", "builtin", "capabilities", "chat", "chat_kind",
    "cli", "code_id", "commander", "commander_id", "compared", "content", "current_hint", "current_text",
    "current_version", "days", "delisted", "description", "destination", "detected_at", "device_ref", "duty",
    "effort", "elsewhere", "enabled", "env", "env_values", "fingerprint", "folder", "folder_note", "granted", "group_chat",
    "headers", "hidden_args", "keep_members", "keys_dropped_destination", "keys_dropped_neighbours",
    "keys_dropped_program", "keys_dropped_unstored", "leave_note", "location", "masked_keys", "mcp", "members",
    "memory", "mode", "model", "moves", "name", "network_warning", "new_name", "new_order", "new_permissions",
    "new_text", "notify_warning", "offline", "old_order", "open_document", "pair_code", "pane", "path",
    "pinned", "pipeline", "place_of", "plugin_source", "policy", "promote_note", "prompts", "provider",
    "public_warning", "publisher", "qualifier", "receive", "recent_note", "reload_note", "remote_org",
    "remote_workspace", "remove", "removed", "replaces", "resume", "resume_note", "revoke_note", "risk",
    "rounds", "same_name", "schedule", "setting", "share_days", "share_login", "share_no_login",
    "share_outside", "share_to_chat", "shipped_line", "signature", "skills", "source", "summary_writer", "sync",
    "text_lines", "turn", "type", "unattended_warning", "uncompared", "uninstall_members", "unlisted",
    "untrusted", "update_settings", "version", "widened", "workspace",
})
#: Kinds whose item is named by the command it runs when it has no name.
_NAMED_BY_COMMAND = ("execution", "mcp_server")


def _cut(value: Any) -> Any:
    if isinstance(value, str):
        return _without_values(value)
    if isinstance(value, dict):  # a value shown by its name: label_key is the App's own wording
        return {k: v if k == "label_key" else _cut(v) for k, v in value.items()}
    return [_cut(v) for v in value] if isinstance(value, (list, tuple)) else value


def _synced(value: dict[str, Any]) -> dict[str, Any]:
    """A synced record's own fields (sync_approval_cards), and how many of
    their values were hidden: the card says so, and that it is not whole."""
    out = {k: _cut(v) if k in ("command", "args", "url") else v for k, v in value.items()}
    hidden = 0
    for key in ("command", "args", "url"):
        was, now = value.get(key), out.get(key)
        pairs = zip(was, now) if isinstance(was, list) else [(was, now)]
        hidden += sum(1 for a, b in pairs if a != b)
    return {**out, "masked": int(value.get("masked") or 0) + hidden} if hidden else out


def _field(key: str, value: Any) -> Any:
    if key == "sync" and isinstance(value, dict):
        return _synced(value)
    if key in CUT_FIELDS:
        return _cut(value)
    return value if key in CHECKED_FIELDS else _HIDDEN


def item_for_sending(kind: str, item: Any) -> Any:
    """One item of a request (or a summary) of ``kind``; see ``for_sending``."""
    if not isinstance(item, dict):
        return item
    item = dict(item)
    if isinstance(item.get("detail"), dict):
        item["detail"] = detail = {k: _field(k, v) for k, v in item["detail"].items()}
        if isinstance(detail.get("env_values"), dict):
            detail["env"] = sorted(detail.pop("env_values"))
    if kind.split(".", 1)[0] in _NAMED_BY_COMMAND:
        item.update({k: _without_values(item[k]) for k in ("label", "hint") if isinstance(item.get(k), str)})
    return item


def for_sending(request: dict[str, Any]) -> dict[str, Any]:
    """``request`` (or a summary's payload) without the values its items
    could carry a key in. The request itself is not changed."""
    kind = str(request.get("kind") or "")
    return {**request, "items": [item_for_sending(kind, item) for item in request.get("items") or []]}
