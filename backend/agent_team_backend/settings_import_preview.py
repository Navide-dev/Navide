"""What importing a settings bundle would do to this machine, before it does.

A bundle replaces the roles, pipelines and MCP servers it carries as whole
sets, so whatever is here and not in the file goes away. ``build`` checks the
file the way the stores will and names what would be removed, what would be
replaced and which keys would have to be filled in again. It writes nothing.
Those parts are names only, never a value. What the file would have this
machine run or connect to is shown as the file writes it; only pieces that are
plainly a key are masked, so nothing that could run is hidden.

``subject`` ties the user's yes to this file and to the settings the preview
was made from: the import handler works it out again and refuses when either
has changed since.
"""

from __future__ import annotations

import copy
import hashlib
import re
from typing import Any

from pydantic import ValidationError

from . import confirm_token, native_mcp, sync_scopes
from .mcp_settings import MCPServersDocument, restore_mcp_server_secrets, unfilled_mcp_secrets, validation_message
from .stages_store import LOCAL_ONLY_PIPELINE_KEYS


class BundleInvalid(ValueError):
    """The bundle cannot be imported; nothing was written."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def build(bundle: Any) -> dict[str, Any]:
    """The preview of *bundle*. Raises ``BundleInvalid`` for a file the stores
    would refuse, and ``MCPSettingsError`` when this machine's own MCP file
    cannot be read. A section the file does not carry is left alone."""
    from . import app

    if not isinstance(bundle, dict):
        raise BundleInvalid("INVALID_BUNDLE", "settings bundle must be an object")
    # The pipeline check migrates old stages in place.
    bundle = copy.deepcopy(bundle)
    roles_now = app.roles_store.list()
    pipelines_now = app.stages_store.export_document(include_local=True)
    # Of the MCP file only the revision is in it: its content holds keys.
    seen: dict[str, Any] = {"bundle": copy.deepcopy(bundle), "roles": roles_now, "pipelines": pipelines_now}
    removed: dict[str, list[str]] = {}
    replaced: dict[str, list[str]] = {}
    keys_to_fill: list[dict[str, str]] = []
    mcp_cleared = False
    mcp_sync = ""
    mcp_incoming: list[dict[str, Any]] = []
    mcp_turned_on: list[str] = []
    analyzer = {"programs": [], "url": ""}

    try:
        if isinstance(bundle.get("roles"), list):
            removed["roles"], replaced["roles"] = _roles(bundle["roles"], roles_now)
        if isinstance(bundle.get("pipelines_document"), dict):
            removed["pipelines"], replaced["pipelines"] = _pipelines(bundle["pipelines_document"], pipelines_now)
    except (ValueError, TypeError, AttributeError, KeyError) as err:
        raise BundleInvalid("INVALID_BUNDLE", str(err)) from err

    if isinstance(bundle.get("mcp_servers"), list):
        incoming = bundle["mcp_servers"]
        if not all(isinstance(server, dict) for server in incoming):
            raise BundleInvalid("MCP_VALIDATION_ERROR", "mcp_servers must contain only server objects")
        # The first read can write the defaults. The revision is taken before
        # the list the user is shown, so a later change never matches it.
        app.mcp_settings_store.list_servers()
        seen["mcp"] = app.mcp_settings_store.revision
        servers_now = app.mcp_settings_store.list_servers()
        restored = restore_mcp_server_secrets(incoming, servers_now)
        try:
            servers_next = [s.model_dump() for s in MCPServersDocument(servers=restored).servers]
        except ValidationError as err:
            raise BundleInvalid("MCP_VALIDATION_ERROR", validation_message(err)) from err
        removed["mcp"], replaced["mcp"] = _compare(
            {s["name"]: s for s in servers_now}, {s["name"]: s for s in servers_next}, lambda s: s["name"],
        )
        mcp_cleared = not servers_next and bool(servers_now)
        for server, result in zip(incoming, restored):
            name = str(server.get("name"))
            for entry in unfilled_mcp_secrets([server], [result]):
                keys_to_fill.append({"server": name, "key": entry[len(name) + 1:]})
        mcp_sync = _mcp_sync(removed["mcp"])
        # One the file only switches on starts to run, so it is listed; one it
        # only switches off is not.
        mcp_incoming = [
            _as_run(server) for server, after in zip(incoming, servers_next)
            if not any({**now, "enabled": now["enabled"] or not after["enabled"]} == {**after, "enabled": True} for now in servers_now)
        ]
        off_now = {s["name"] for s in servers_now if not s["enabled"]}
        mcp_turned_on = [s["name"] for s in servers_next if s["enabled"] and s["name"] in off_now]
    seen["mcp_sync"] = mcp_sync
    if isinstance(bundle.get("analyzer"), dict):
        seen["analyzer"] = app.analyzer_settings_store.get()
        analyzer = _analyzer(bundle["analyzer"], seen["analyzer"])

    return {
        "removed": removed,
        "replaced": replaced,
        "keys_to_fill": keys_to_fill,
        "mcp_cleared": mcp_cleared,
        "mcp_sync": mcp_sync,
        "mcp_incoming": mcp_incoming,
        "mcp_turned_on": mcp_turned_on,
        "analyzer": analyzer,
        "subject": hashlib.sha256(confirm_token.canonical_json(seen).encode("utf-8")).hexdigest(),
    }


def _compare(now: dict[str, Any], after: dict[str, Any], name: Any) -> tuple[list[str], list[str]]:
    """Names of the entries of *now* missing from *after*, and of the ones
    whose content differs there."""
    return (
        [name(entry) for key, entry in now.items() if key not in after],
        [name(entry) for key, entry in now.items() if key in after and after[key] != entry],
    )


def _roles(incoming: list[Any], now: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    from . import app

    def content(role: dict[str, Any]) -> dict[str, Any]:
        return {
            "key": role.get("key"),
            "label": str(role.get("label", "")).strip(),
            "one_line": str(role.get("one_line", "")).strip(),
            "system_prompt": role.get("system_prompt"),
            "is_default": bool(role.get("is_default", False)),
            "properties": role.get("properties") or [],
        }

    after = app.roles_store.checked(incoming)
    return _compare(
        {str(r.get("key")): content(r) for r in now},
        {r["key"]: content(r) for r in after},
        lambda role: role["label"] or role["key"],
    )


def _pipelines(incoming: dict[str, Any], now: dict[str, Any]) -> tuple[list[str], list[str]]:
    from . import app

    after = app.stages_store.document_after_import(incoming)
    try:
        # As the same content would be written, so only a real difference counts.
        as_written = {p["id"]: p for p in app.stages_store.checked_document(copy.deepcopy(now))["pipelines"]}
    except (ValueError, TypeError, AttributeError, KeyError):
        as_written = {}
    current: dict[str, Any] = {}
    for pipeline in now.get("pipelines", []):
        # An imported pipeline's source and credential list are never in a
        # bundle, so replacing the pipeline drops them.
        local = {k: pipeline[k] for k in LOCAL_ONLY_PIPELINE_KEYS if pipeline.get(k)}
        current[str(pipeline.get("id"))] = {**as_written.get(pipeline.get("id"), pipeline), **local}
    return _compare(
        current,
        {p["id"]: p for p in after["pipelines"]},
        lambda pipeline: str(pipeline.get("name") or pipeline.get("id")),
    )


def _as_run(server: dict[str, Any]) -> dict[str, Any]:
    """What *server*, as the file has it, runs here or connects to: one line
    of the command or url, and the names of its env entries and headers, never
    their values. Built from the file's own record, so no key of this machine
    is in it."""
    words = [server["command"].strip(), *map(str, server.get("args") or [])] if server.get("command") else []
    return {
        "name": str(server.get("name")).strip(),
        "command": " ".join(_word(word) for word in _masked(words)),
        "url": _url(str(server.get("url") or "").strip()),
        "fields": [*(server.get("env") or {}), *(server.get("headers") or {})],
    }


#: Programs that run the package named by their first argument that is not a
#: flag, and the ones that do so after a subcommand.
_RUNNERS = {"npx", "uvx", "bunx", "pnpx"}
_RUNNERS_AFTER = {("pnpm", "dlx"), ("yarn", "dlx"), ("npm", "exec"), ("bun", "x"), ("pipx", "run")}
#: ``name=value``, ``Name: value`` or ``Name: Bearer value`` and nothing else.
_NAMED_RE = re.compile(r"(([A-Za-z0-9_.-]{1,64})(?:=|: ?)(?:(?:Bearer|Basic) )?)([A-Za-z0-9_.+=~-]+)", re.IGNORECASE)
_URL_PARTS_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)([^/?#]*)([^?#]*)(.*)", re.DOTALL)


def _keylike(value: str, named: bool) -> bool:
    """Whether *value* may be masked: letters, digits and ``_ . + = ~ -``
    only, and either under a credential's name or in a known token shape.
    Anything with a space, quote, slash or pipe in it could be something that
    runs, and is shown."""
    if named and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+=~-]*", value):
        return True
    return bool(re.fullmatch(r"[A-Za-z0-9_.-]+", value) and native_mcp._TOKEN_SHAPE_RE.fullmatch(value))


def _masked(words: list[str]) -> list[str]:
    """A program and its arguments with the keys in the arguments masked. What
    runs is shown as written: the program, and the package a runner is given."""
    runs = {0}
    for i, word in enumerate(words):
        program = re.split(r"[\\/]", word)[-1].lower().removesuffix(".cmd").removesuffix(".exe")
        after = i + 1 if program in _RUNNERS else i + 2 if (program, *words[i + 1:i + 2]) in _RUNNERS_AFTER else len(words)
        runs.update([next((k for k in range(after, len(words)) if not words[k].startswith("-")), 0)])
    out: list[str] = []
    for i, word in enumerate(words):
        flagged = i > 0 and bool(native_mcp._SECRET_FLAG_RE.match(words[i - 1]))
        pair = _NAMED_RE.fullmatch(word)
        if i in runs:
            out.append(word if i == 0 else _urls(word))
        elif _keylike(word, flagged):
            out.append(native_mcp.REDACTED_SECRET)
        elif pair and _keylike(pair[3], flagged or _names_a_key(pair[2])):
            out.append(pair[1] + native_mcp.REDACTED_SECRET)
        else:
            out.append(_urls(word))
    return out


def _names_a_key(name: str) -> bool:
    # "PATH" would count as one for the "PAT" in it, and says where programs are.
    if name.lower().endswith("path"):
        return False
    return bool(native_mcp._SECRET_FLAG_RE.match(name) or native_mcp._looks_secret(name))


def _urls(text: str) -> str:
    """*text*, an argument, with the credentials in its addresses masked.
    It could reach a shell, so odd characters before the "@" are shown."""
    def shown(match: re.Match[str]) -> str:
        parts = _URL_PARTS_RE.fullmatch(match.group(0))
        userinfo, at, _ = parts[2].partition("@") if parts else ("", "", "")
        return match.group(0) if at and re.search(r"[;|&`$(){}]", userinfo) else _url(match.group(0))

    return native_mcp._URL_IN_TEXT_RE.sub(shown, text)


def _url(url: str) -> str:
    """*url* with the credentials in it masked. The host is always shown, and
    what is around a masked piece stays as written."""
    parts = _URL_PARTS_RE.fullmatch(url)
    if parts is None:
        return url
    scheme, authority, path, rest = parts.groups()
    userinfo, at, host = authority.partition("@")
    # A backslash, a space or a second "@" reads as another host to some
    # clients (https://a\\@b/), so then all of it is shown.
    if at and "@" not in host and not re.search(r"[\\\s\x00-\x1f]", authority):
        authority = f"{native_mcp.REDACTED_SECRET}@{host}"
    path = "/".join(native_mcp.REDACTED_SECRET if _keylike(part, False) else part for part in path.split("/"))
    query, hash_, fragment = rest.partition("#")
    pairs = []
    for pair in query.removeprefix("?").split("&"):
        name, equals, value = pair.partition("=")
        pairs.append(name + equals + (native_mcp.REDACTED_SECRET if _keylike(value, _names_a_key(name)) else value))
    return scheme + authority + path + ("?" if query else "") + "&".join(pairs) + hash_ + fragment


def _word(word: str) -> str:
    return word if word and not any(char.isspace() for char in word) else f'"{word}"'


def _analyzer(incoming: dict[str, Any], now: dict[str, Any]) -> dict[str, Any]:
    """The program, model file and address the file sets for the analyzer,
    where they differ from the ones in use. Clearing a path goes back to
    finding it on this machine, so an empty one is not listed."""
    changed = {
        key: str(incoming[key])
        for key in ("llama_cli", "gguf_path", "ollama_base_url")
        if incoming.get(key) and incoming[key] != now.get(key)
    }
    return {
        "programs": [changed[key] for key in ("llama_cli", "gguf_path") if key in changed],
        "url": _url(changed.get("ollama_base_url", "")),
    }


def _mcp_sync(removed: list[str]) -> str:
    """Whether the user's other computers may have these servers too: "on"
    or "off" as MCP sync is now, "" when none of them was ever synced from
    here. An import removes them from this machine only
    (``sync_scopes.mcp_removed_only_here``)."""
    from . import app

    if not removed:
        return ""
    states = app.sync_store.states("mcp")
    synced = (states.get(sync_scopes.INSTALL_PREFIX + name) for name in removed)
    if not any(state is not None and not state.deleted for state in synced):
        return ""
    return "on" if sync_scopes.scope_enabled("mcp") else "off"
