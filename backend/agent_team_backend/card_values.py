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
#: A commit, a file's hash or a UUID. Its start tells it apart and is no key.
_ID = re.compile(r"(?<![0-9A-Za-z])(?:[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"
                 r"|[0-9a-fA-F]{64}|[0-9a-fA-F]{40}|[0-9a-fA-F]{32})(?![0-9A-Za-z])")
#: Where owner and repository are what is being approved, and never a key.
_REPO_HOSTS = frozenset({"github.com", "gitlab.com", "bitbucket.org"})
_REPO = re.compile(r"/([\w.-]+)/([\w.-]+)(?:([@#])([\w./-]+))?")
#: What comes before a segment's program: assignments, quoted or not.
_BEFORE_PROGRAM = re.compile(r"\s*(?:[A-Za-z_]\w*=(?:'[^']*'|\"[^\"]*\"|[^\s'\"])*\s+)*")
_PROGRAM = re.compile(r"(['\"]?)([^\s<>'\"$)]+)")
_QUERY_FIELD = re.compile(r"&[\w.%\[\]-]+=")
_HELD = "\ue000"  # stands for the program while the rest of its segment is masked
#: A name with one short id in it: a file's, or a few lowercase hex digits.
_FILE_END = re.compile(r"\.(?:html?|md|json|ya?ml|toml|txt|py|js|ts|sh|plist|log|csv)$")
_SHORT_ID = re.compile(r"[0-9a-f]{1,8}|[0-9a-z]{1,12}|[0-9A-Z]{1,12}")
#: Base64 long enough to be a key; a path looks the same but for its words.
_BASE64 = re.compile(r"(?<![\w+/.~-])[A-Za-z0-9+/]{32,}(={0,2})(?![\w+/.=-])")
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
    return len(part) < 8 or len(part) >= (4 if len(part) < 24 else 5) * len(words)


def _hide_run(match: re.Match[str]) -> str:
    """A run stays only when its parts read as a name's (``web-app-2026``),
    but for one short one (``plan_3fa2b1.html``); a key mixes letters and
    digits all along."""
    run = match.group(0)
    parts = re.split(r"[-_.+~]", run)
    odd = [part for part in parts if not _reads_as_word(part)]
    if not odd:
        return run
    short = len(odd) == 1 < len(parts) and _SHORT_ID.fullmatch(odd[0])
    return run if short and (_FILE_END.search(run) or re.fullmatch(r"[0-9a-f]{1,8}", odd[0])) else _HIDDEN


def _hide_base64(match: re.Match[str]) -> str:
    """What the padding gives away, or what reads as no path: most of its
    parts are no words."""
    parts = [part for part in re.split(r"[+/]", match.group(0).rstrip("=")) if len(part) > 2]
    words = [part for part in parts if part.isalpha() and len(part) >= 3 * len(_CAMEL.findall(part))]
    if _ID.fullmatch(match.group(0)) or not (match.group(1) or 2 * len(words) < len(parts)):
        return match.group(0)
    return _HIDDEN


def _names_only(text: str) -> str:
    """``text`` without the runs that could be a key; an id keeps its start."""
    text = _BASE64.sub(_hide_base64, text)
    out, at = [], 0
    for match in _ID.finditer(text):
        out += [_RUN.sub(_hide_run, text[at:match.start()]), match.group(0)[:8] + "\u2026"]
        at = match.end()
    return "".join([*out, _RUN.sub(_hide_run, text[at:])])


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
    repo = _REPO.match(after) if host.lower() in _REPO_HOSTS else None
    if repo and all(_reads_as_word(p) or len(p) <= 12 for name in repo.group(1, 2) for p in re.split(r"[-_.]", name)):
        said = f"{scheme}{host}/{repo.group(1)}/{repo.group(2)}"
        said += repo.group(3) + _names_only(repo.group(4)) if repo.group(3) else ""
        return said + ("" if repo.end() == len(after) else "/\u2026")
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
        out += [_names_only(text[at:match.start()]), _host_only(match)]
        at = match.end()
    return "".join([*out, _names_only(text[at:])])


def _program(word: str, first: bool) -> str:
    """A program's path with its name always there. A name that has a known
    key's shape keeps its first four characters; so does one that merely looks
    like a key after a ``;`` or a ``|``, which may be an argument's own text."""
    from . import mobile_mask
    from .channels import redact

    at = max(word.rfind("/"), word.rfind("\\")) + 1
    folder, name = word[:at], word[at:]
    if (mobile_mask.mask_secrets(redact.redact_secret_strict(name)) != name
            or (not first and _names_only(name) != name)):
        name = name[:4] + "\u2026"
    return _names_only(folder) + name


def _segments(text: str) -> list[str]:
    """``text`` cut where a shell starts another command, each separator a
    piece of its own. Inside quotes nothing is one, nor is the ``&`` between
    the fields of a URL's query."""
    out, start, quote, i = [], 0, "", 0
    while i < len(text):
        c = text[i]
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"" and c in text[i + 1:]:
            quote = c
        elif c in ";|&(`\n":
            word = re.split(r"\s", text[start:i])[-1]
            if not (c == "&" and "://" in word and _QUERY_FIELD.match(text, i)):
                out += [text[start:i], c]
                start = i + 1
        i += 1
    return [*out, text[start:]]


def _segment(text: str, first: bool) -> str:
    """One command of a line: its program named, every argument in its place."""
    begin = _BEFORE_PROGRAM.match(text)
    at = begin.end() if begin else 0
    found = _PROGRAM.match(text, at)
    program = ""
    if found and "://" not in found.group(2):
        program = _program(found.group(2), first)
        text = text[:found.start(2)] + _HELD + text[found.end(2):]
    said = _without_values(text)
    words = text.split()
    if len(said.split()) != len(words) or said.count(_HELD) != bool(program):
        # A mask took several words at once: word by word, what it left stays.
        left = said.split()
        lead = text[:len(text) - len(text.lstrip())]
        said = lead + " ".join(_HELD if _HELD in word else word if word in left else _HIDDEN for word in words)
    return said.replace(_HELD, program)


def _command(text: str) -> str:
    """A command without the values in it: every program it runs is named,
    and every argument is there, if only as ``***``."""
    pieces = _segments(text.replace(_HELD, ""))
    # Even pieces are commands, odd ones what separates them.
    return "".join(piece if n % 2 else _segment(piece, n == 0) for n, piece in enumerate(pieces))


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
    out = {k: _field("command", v) if k == "command" else _cut(v) if k in ("args", "url") else v
           for k, v in value.items()}
    hidden = 0
    for key in ("command", "args", "url"):
        was, now = value.get(key), out.get(key)
        pairs = zip(was, now) if isinstance(was, list) else [(was, now)]
        hidden += sum(1 for a, b in pairs if a != b)
    return {**out, "masked": int(value.get("masked") or 0) + hidden} if hidden else out


def _field(key: str, value: Any) -> Any:
    if key == "sync" and isinstance(value, dict):
        return _synced(value)
    if key == "command" and isinstance(value, str):
        return _command(value)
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
        item.update({k: _command(item[k]) for k in ("label", "hint") if isinstance(item.get(k), str)})
    return item


def for_sending(request: dict[str, Any]) -> dict[str, Any]:
    """``request`` (or a summary's payload) without the values its items
    could carry a key in. The request itself is not changed. When something
    was hidden, ``hidden_content`` makes the card say so (change_gate_text)."""
    kind = str(request.get("kind") or "")
    items = [item for item in request.get("items") or []]
    sent = [item_for_sending(kind, item) for item in items]
    out = {**request, "items": sent}
    return {**out, "hidden_content": True} if any(_differs(a, b) for a, b in zip(items, sent)) else out


def _differs(item: Any, sent: Any) -> bool:
    if isinstance(item, dict) and isinstance(item.get("detail"), dict) and item["detail"].get("env_values") == {}:
        item = {**item, "detail": {**{k: v for k, v in item["detail"].items() if k != "env_values"}, "env": []}}
    return item != sent


def names_only(request: dict[str, Any]) -> dict[str, Any]:
    """``request`` with nothing but the names of its items: for a kind nobody
    checked the card of yet."""
    items = [{k: v for k, v in item.items() if k != "detail"} if isinstance(item, dict) else item
             for item in request.get("items") or []]
    return {**request, "items": items, "hidden_content": True}
