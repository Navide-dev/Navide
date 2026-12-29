"""Tools for settings the user manages in Navide's window and an agent could
only read (0.2.57): adding and deleting CLI accounts, Navide's own MCP
servers, CLI instruction files, Skills in the shared library, and group
chats.

Every one goes through the change gate (change_gate.run): with a
``user_instruction`` receipt for an instruction the user gave this pane it
runs at once; without one the user is asked first in Navide. Each calls the
same store functions the window's WS handler does and tells the windows the
same way, so the window refreshes either way.

Registered on the core server by the import at the end of server.py, last,
so the tools/list order before them stays unchanged.
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import Context

from . import server as core


def _caller(ctx: Context) -> tuple[Any, dict[str, Any] | None]:
    try:
        return core._resolve_caller(ctx), None
    except core.CallerUnknown as err:
        return None, {"ok": False, "error": str(err), "error_code": "caller-unknown"}


def _actor(caller: Any) -> dict[str, Any]:
    """Who asks, as the confirmation card names them: {kind, pane_id,
    pane_name, workspace} for a pane, {kind: "external"} otherwise."""
    from .toolkit import caller_actor

    return caller_actor(caller)


async def _gated(caller: Any, kind: str, summary: str, target: dict[str, Any], workspace: str,
                 user_instruction: str, apply_one: Any, ask_why: str = "") -> dict[str, Any]:
    """Run one change through the gate. ``apply_one()`` performs it and
    answers {ok, before?, after?, error?, **answer}; on execute the answer
    is its result with the gate's status. ``ask_why``: asked on the card
    even with an instruction, for that reason."""
    from agent_team_backend import change_gate

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not items:
            return []
        try:
            out = await apply_one()
        except Exception as err:  # noqa: BLE001 - reported per item, like the gate expects
            out = {"ok": False, "error": str(err)}
        return [{"id": items[0]["id"], **out}]

    actor = _actor(caller)
    # An app-wide change (accounts, MCP servers, skills) reaches no other
    # workspace: it is checked as the caller's own. A caller with no
    # workspace (external) still counts as outside and is always asked while
    # Guard is on (guard_off says what is asked with it off).
    answer = await change_gate.run(actor, kind, summary, [target], workspace or actor.get("workspace", ""),
                                   user_instruction or "", apply, ask_why=ask_why)
    if answer.get("status") == "executed":
        result = dict((answer.get("results") or [{}])[0])
        result.pop("id", None)
        return {**result, "status": "executed"}
    return answer


def _bad(error: str, code: str = "BAD_REQUEST") -> dict[str, Any]:
    return {"ok": False, "error": error, "error_code": code}


def _pane_name(pane_id: str) -> str:
    """A pane as a person reads it on a confirmation card."""
    from agent_team_backend import agent_messaging

    return agent_messaging.readable_sender(str(pane_id))


# ── CLI accounts ────────────────────────────────────────────────────────────


@core.server.tool()
async def cli_account_add(agent_key: str, name: str, ctx: Context, scope: str = "",
                          user_instruction: str = "") -> dict:
    """Add a CLI account (an empty account row in Navide's account list).

    agent_key: the CLI's agent key (cli_accounts_list); name: the name shown
    for it; scope: the provider, only for a CLI that keeps accounts per
    provider. This only creates the account: signing in to it is the user's,
    started with cli_account_sign_in or from Navide's account list.
    Returns {ok, status: "executed", profile} or {ok: false, error}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app
    from agent_team_backend.ws_handlers import _broadcast_profiles_changed

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(agent_key, str) or not agent_key or not isinstance(name, str):
        return _bad("agent_key and name must be strings")

    async def apply_one() -> dict[str, Any]:
        try:
            profile = app.cli_profiles_store.create(agent_key=agent_key, name=name, scope=scope or None)
        except ValueError as err:
            return {"ok": False, "error": str(err.args[0]) if err.args else str(err)}
        await _broadcast_profiles_changed("create")
        after = {k: profile.get(k) for k in ("id", "agentKey", "name", "scope") if k in profile}
        return {"ok": True, "profile": profile, "before": None, "after": after}

    return await _gated(caller, "account.add", f"Add {agent_key} account {name!r}",
                        {"id": f"{agent_key}/new", "label": name,
                         "detail": {"cli": agent_key, "provider": scope}}, "",
                        user_instruction, apply_one)


@core.server.tool()
async def cli_account_delete(id: str, agent_key: str, ctx: Context, user_instruction: str = "") -> dict:
    """Delete one CLI account, as Navide's account list does.

    id: the account id (cli_accounts_list), or "__default__" to sign the
    built-in Default account out; agent_key: the CLI's agent key. Refused
    while a sign-in for the account is still running (LOGIN_IN_PROGRESS), for
    the active account (PROFILE_ACTIVE) and while panes run on it.
    Returns {ok, status: "executed"} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app, ws_handlers

    caller, failure = _caller(ctx)
    if failure:
        return failure
    profile_id = str(id or "")
    if not agent_key:
        return _bad("agent_key is required")
    if profile_id and profile_id != "__default__":
        profile = app.cli_profiles_store.get(profile_id)
        if profile is None or profile.get("agentKey") != agent_key:
            return _bad(f"{agent_key} has no account {profile_id}", "NOT_FOUND")
        label = str(profile.get("name") or profile_id)
    else:
        profile_id, label = "__default__", "Default"
    if ws_handlers._running_login_terminals(agent_key, profile_id):
        return _bad(f"a {agent_key} sign-in for this account is still running; finish or close its pane first",
                    "LOGIN_IN_PROGRESS")

    async def apply_one() -> dict[str, Any]:
        try:
            await ws_handlers.delete_cli_profile(profile_id, agent_key)
        except ws_handlers.ProfileDeleteRefused as err:
            return {"ok": False, "error": err.message, "error_code": err.code}
        return {"ok": True, "before": {"id": profile_id, "agentKey": agent_key, "name": label},
                "after": {"deleted": True}}

    return await _gated(caller, "account.delete", f"Delete {agent_key} account {label}",
                        {"id": f"{agent_key}/{profile_id}", "label": label, "detail": {"cli": agent_key}}, "",
                        user_instruction, apply_one)


# ── Navide's MCP servers ────────────────────────────────────────────────────


def _public_server(row: dict[str, Any]) -> dict[str, Any]:
    """A server row fit to show: credential-shaped args and URL parts masked
    as mcp_list masks them, and every env and header value masked."""
    from agent_team_backend import native_mcp
    from agent_team_backend.mcp_settings import REDACTED_SECRET

    shown = native_mcp.mask_server_row(row)
    for field_name in ("env", "headers"):
        if isinstance(shown.get(field_name), dict):
            shown[field_name] = {key: REDACTED_SECRET for key in shown[field_name]}
    return shown


def _server_detail(row: dict[str, Any], *, env_values: bool = False) -> dict[str, Any]:
    """A server row as a confirmation card shows it, masked as mcp_list
    masks it: what it runs (and which arguments are hidden) or where it
    connects, and the names of its env and headers. With env_values (a
    command the user confirms) the card on this computer shows each env value
    too, unless its name or shape is secret-like; a chat and a phone have the
    names alone."""
    from agent_team_backend import native_mcp

    from .gated_system_tools import hidden_args, in_window

    shown = native_mcp.mask_server_row(row)
    detail: dict[str, Any] = {"url": shown.get("url") or ""}
    if shown.get("command"):
        args = [str(arg) for arg in shown.get("args") or []]
        detail["command"] = " ".join([str(shown["command"]), *args])
        original = [str(arg) for arg in row.get("args") or []]
        detail["hidden_args"] = hidden_args(args, original)
        detail.update(in_window([str(shown["command"])], args, original))
    if isinstance(shown.get("env"), dict):
        detail["env"] = sorted(shown["env"])
        if env_values and detail["env"]:
            detail.setdefault("in_window", {}).update(env=[], env_values={key: shown["env"][key] for key in detail["env"]})
    if isinstance(shown.get("headers"), dict):
        detail["headers"] = sorted(shown["headers"])
    return detail


def _runs_new_command(new: dict[str, Any], old: dict[str, Any] | None) -> bool:
    """Whether saving ``new`` over ``old`` changes what runs on this machine:
    a stdio server added, a server turned into stdio, or a stdio server's
    command, args or env changed in any way."""
    if new.get("transport", "stdio") != "stdio":
        return False
    if old is None or old.get("transport", "stdio") != "stdio":
        return True
    return any((new.get(key) or None) != (old.get(key) or None) for key in ("command", "args", "env"))


#: Why stored keys were left out, strongest first, and what the tool
#: answer says (the card words it through change_gate_text).
_DROPPED_WHY = ("program", "destination", "neighbours", "unstored")
_DROPPED_NOTE = {
    "program": "The program to run changed, so the {n} stored keys were not carried over; to use them, "
               "enter them again in Navide on this computer.",
    "destination": "The address it connects to changed, so the {n} stored keys were not carried over; "
                   "to use them, enter them again in Navide on this computer.",
    "neighbours": "Other settings beside them changed, so the {n} stored keys were not carried over; "
                  "to use them, enter them again in Navide on this computer.",
    "unstored": "{n} keys had no stored value, so they were not saved; to use them, enter them in Navide "
                "on this computer.",
}


def _unmask(server: dict[str, Any], existing: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """``server`` with what mcp_list masked put back from the stored server of
    the same name (an env or header value of ``***``, args or a URL returned
    exactly as mcp_list showed them), and what was left out instead.

    A stored key only goes back beside what it was given for: masked args
    or a masked URL while the transport, command, env and headers are
    unchanged; a masked env or header value while the transport, command,
    args and URL, and the rest of its map, are unchanged. Otherwise the
    masked values are dropped (never saved, never asked for) and the second
    value says how many and why: {"n", "why"}, or {} when nothing was
    dropped."""
    from agent_team_backend import native_mcp
    from agent_team_backend.mcp_settings import REDACTED_SECRET

    merged = copy.deepcopy(server)
    stored = existing or {}
    shown = native_mcp.mask_server_row(stored) if stored else {}
    dropped: dict[str, int] = {}

    def unchanged(key: str) -> bool:
        # Judged on what came in, before anything is put back: sent back as
        # stored or as mcp_list showed it. A field left out is replaced too
        # (the whole row is saved), so it is unchanged only when nothing is
        # stored there.
        if key not in merged:
            return stored.get(key) in (None, "", [], {})
        return bool(stored) and merged[key] in (stored.get(key), shown.get(key))

    def drop(why: str, n: int) -> None:
        dropped[why] = dropped.get(why, 0) + n

    same_program = all(unchanged(key) for key in ("transport", "command"))
    # A stored secret only goes back to the destination it was given for.
    same_destination = same_program and all(unchanged(key) for key in ("args", "url"))
    # Masked args or a masked URL go back only beside the same program and
    # the same env and headers (what they are handed to).
    same_neighbours = all(unchanged(key) for key in ("env", "headers"))
    for field_name in ("args", "url"):
        value = merged.get(field_name)
        if not (isinstance(value, list) and any(REDACTED_SECRET in str(v) for v in value)
                or isinstance(value, str) and REDACTED_SECRET in value):
            continue
        placeholder = bool(stored) and value == shown.get(field_name) and shown.get(field_name) != stored.get(field_name)
        if placeholder and same_program and same_neighbours:
            merged[field_name] = copy.deepcopy(stored.get(field_name))
            continue
        # A stored key in this field the masked value stood for (mcp_list
        # masked something), and why it does not go back.
        held = bool(stored) and shown.get(field_name) != stored.get(field_name)
        why = ("unstored" if not held else "program" if not same_program
               else "destination" if not placeholder else "neighbours")
        if isinstance(value, list):
            kept_args = [v for v in value if REDACTED_SECRET not in str(v)]
            drop(why, len(value) - len(kept_args))
            merged[field_name] = kept_args
        else:
            url, n = _url_without(value, REDACTED_SECRET)
            drop(why, n)
            merged[field_name] = url
    for field_name in ("env", "headers"):
        values = merged.get(field_name)
        if not isinstance(values, dict):
            continue
        kept = stored.get(field_name) if isinstance(stored.get(field_name), dict) else {}
        masked = [key for key, value in values.items() if value == REDACTED_SECRET]
        if not masked:
            continue
        # Nor may the secret travel beside new neighbours: a key added,
        # removed or changed in the same map (NODE_OPTIONS next to a token)
        # can redirect where it goes.
        same_map = set(values) == set(kept) and all(
            value == kept[key] for key, value in values.items() if value != REDACTED_SECRET)
        for key in masked:
            if isinstance(kept.get(key), str) and same_destination and same_map:
                values[key] = kept[key]
                continue
            del values[key]
            drop("unstored" if not isinstance(kept.get(key), str) else "program" if not same_program
                 else "destination" if not same_destination else "neighbours", 1)
    why = next((w for w in _DROPPED_WHY if w in dropped), "")
    return merged, ({"n": sum(dropped.values()), "why": why} if why else {})


def _url_without(url: str, placeholder: str) -> tuple[str, int]:
    """``url`` without the masked parts mcp_list put in it (a password, query
    values, any other part that holds the placeholder), and how many."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(url)
    n = 0
    netloc = parts.netloc
    if placeholder in netloc:
        n += 1
        netloc = netloc.rsplit("@", 1)[-1]
    query = parse_qsl(parts.query, keep_blank_values=True)
    kept = [(k, v) for k, v in query if placeholder not in k + v]
    n += len(query) - len(kept)
    path, fragment = parts.path, parts.fragment
    for text in (path, fragment):
        if placeholder in text:
            n += 1
    if placeholder in path:
        path = ""
    if placeholder in fragment:
        fragment = ""
    return urlunsplit((parts.scheme, netloc, path, urlencode(kept), fragment)), n


def _invalid(err: Any) -> dict[str, Any]:
    """A server that does not validate, named by its fields only: pydantic's
    own text quotes the input, which may hold a stored key put back."""
    fields = "; ".join(f"{'.'.join(map(str, e.get('loc') or ()))}: {e.get('msg')}"
                       for e in err.errors(include_input=False, include_url=False))
    return {"ok": False, "error": f"the server is not valid ({fields})", "error_code": "MCP_VALIDATION_ERROR"}


def _unreadable(err: Any) -> dict[str, Any]:
    """The MCP settings could not be read or saved, in Navide's own words; a
    stored server that does not validate is named by its fields only, since
    pydantic's text quotes the stored values. Only Navide's own reasons and a
    JSON syntax error's position are passed on; anything else may quote the
    file, so it gets the general reason."""
    import json
    import traceback

    from pydantic import ValidationError

    cause = err.__cause__
    if isinstance(cause, ValidationError):
        return {**_invalid(cause), "error_code": "MCP_SETTINGS_INVALID"}
    own = cause is None or isinstance(cause, json.JSONDecodeError) or (
        type(cause) is ValueError and traceback.extract_tb(cause.__traceback__)[-1].name == "_read_document")
    reason = str(cause if cause is not None else err) if own else "the MCP settings file could not be read"
    return {"ok": False, "error": reason, "error_code": "MCP_SETTINGS_INVALID"}


def _dropped_note(dropped: dict[str, Any]) -> dict[str, Any]:
    return {"keys_note": _DROPPED_NOTE[dropped["why"]].format(n=dropped["n"])} if dropped else {}


def _keeps_secrets(old: dict[str, Any] | None, new: dict[str, Any]) -> bool:
    """Whether a changed server still has every key the old one had. The record
    holds the old one masked, so a key dropped here is gone for good."""
    if old is None:
        return True
    shown = _public_server(old)
    for field_name, value in old.items():
        if shown.get(field_name) == value:
            continue
        now = new.get(field_name)
        if isinstance(value, dict):
            if not isinstance(now, dict) or any(now.get(key) != held for key, held in value.items()):
                return False
        elif now != value:
            return False
    return True


async def _save_mcp(name: str, change: Any) -> dict[str, Any]:
    """Read the servers, let ``change(rows)`` answer (rows, before, after), and
    write the whole list back as Settings does (mcp.save_servers): checked
    against the revision just read, then reload and tell every window."""
    from pydantic import ValidationError

    from agent_team_backend import app, change_gate, server_link
    from agent_team_backend.ipc import make_event
    from agent_team_backend.mcp_settings import MCPSettingsConflictError, MCPSettingsError

    store = app.mcp_settings_store

    def changed() -> tuple[Any, ...]:
        return store.revision, *change(store.list_servers())

    try:
        revision, rows, before, after = await asyncio.to_thread(changed)
        await change_gate.record_first({name: before})
        await asyncio.to_thread(store.replace_servers, rows, expected_revision=revision)
    except MCPSettingsConflictError as err:
        return {"ok": False, "error": str(err), "error_code": "MCP_SETTINGS_CONFLICT"}
    except ValidationError as err:
        return _invalid(err)
    except MCPSettingsError as err:
        return _unreadable(err)
    except (KeyError, ValueError) as err:
        return {"ok": False, "error": str(err.args[0]) if err.args else str(err), "error_code": "BAD_REQUEST"}
    await app.mcp_manager.reload(store.path)
    await app.broadcast(make_event("mcp.servers_changed", {"revision": str(store.revision)}))
    server_link.sync_soon("mcp")
    return {"ok": True, "server": after, "revision": str(store.revision), "before": before, "after": after}


@core.server.tool()
async def mcp_servers_upsert(server: dict[str, Any], ctx: Context, user_instruction: str = "") -> dict:
    """Add one of the MCP servers Navide connects to, or replace the one of
    the same name (Settings → MCP).

    server: {name, enabled?, transport: "stdio", command, args?, env?} or
    {name, enabled?, transport: "http" | "sse", url, headers?}; the other
    servers stay as they are. An env or header value of `***` (as mcp_list
    shows it), and args or a url exactly as mcp_list shows them, keep what
    is stored while nothing else about the server or that map changes;
    otherwise those masked values are left out and `keys_note` says so.
    Adding a stdio server, or changing a stdio server's command, args or
    env, runs a command on this computer: its card shows the full
    command. Env and header values are never returned.
    Returns {ok, status: "executed", server, revision} or {ok: false, error,
    error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from pydantic import ValidationError

    from agent_team_backend import app
    from agent_team_backend.mcp_settings import MCPServersDocument, MCPSettingsError

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(server, dict) or not isinstance(server.get("name"), str) or not server["name"].strip():
        return _bad("server must be an object with a name")
    incoming = {**server, "name": server["name"].strip()}
    name = incoming["name"]
    try:
        rows = await asyncio.to_thread(app.mcp_settings_store.list_servers)
    except MCPSettingsError as err:
        return _unreadable(err)
    existing = next((row for row in rows if row.get("name") == name), None)
    unmasked, dropped = _unmask(incoming, existing)
    try:
        # Checked now, so the user is never asked about a server that cannot be saved.
        candidate = MCPServersDocument(servers=[*[r for r in rows if r.get("name") != name], unmasked])
    except ValidationError as err:
        return _invalid(err)
    new_row = next(s.model_dump() for s in candidate.servers if s.name == name)
    left_out: list[dict[str, Any]] = []

    def change(current: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Any, Any]:
        old = next((row for row in current if row.get("name") == name), None)
        new, now_dropped = _unmask(incoming, old)
        left_out[:] = [now_dropped] if now_dropped else []
        out = [new if row.get("name") == name else row for row in current]
        if old is None:
            out.append(new)
        saved = MCPServersDocument(servers=out).servers
        row = next(s.model_dump() for s in saved if s.name == name)
        return [s.model_dump() for s in saved], _public_server(old) if old else None, _public_server(row)

    async def apply_one() -> dict[str, Any]:
        out = await _save_mcp(name, change)
        return {**out, **_dropped_note(left_out[0])} if out.get("ok") and left_out else out

    old_row = next((s.model_dump() for s in MCPServersDocument(servers=[existing]).servers), None) \
        if existing else None
    # What runs on this machine has its own kind, so its card shows the command.
    if _runs_new_command(new_row, old_row):
        kind = "mcp_server.command"
    else:
        kind = "mcp_server.update" if existing else "mcp_server.add"
    verb = "Change" if existing else "Add"
    return await _gated(caller, kind, f"{verb} MCP server {name}",
                        {"id": name, "label": name,
                         "detail": {**_server_detail(new_row, env_values=kind == "mcp_server.command"),
                                    **({f"keys_dropped_{dropped['why']}": dropped["n"]} if dropped else {})},
                         "kept": _keeps_secrets(old_row, new_row)}, "",
                        user_instruction, apply_one)


@core.server.tool()
async def mcp_servers_set_enabled(name: str, enabled: bool, ctx: Context, user_instruction: str = "") -> dict:
    """Turn one of the MCP servers Navide connects to on or off (Settings → MCP).

    name: the server's name (mcp_list). Returns {ok, status: "executed",
    server, revision} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app
    from agent_team_backend.mcp_settings import MCPSettingsError

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(enabled, bool):
        return _bad("enabled must be true or false")
    try:
        rows = await asyncio.to_thread(app.mcp_settings_store.list_servers)
    except MCPSettingsError as err:
        return _unreadable(err)
    existing = next((row for row in rows if row.get("name") == name), None)
    if existing is None:
        return _bad(f"no MCP server named {name}", "NOT_FOUND")

    def change(current: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Any, Any]:
        old = next((row for row in current if row.get("name") == name), None)
        if old is None:
            raise KeyError(f"no MCP server named {name}")
        new = {**old, "enabled": enabled}
        return ([new if row.get("name") == name else row for row in current],
                {"enabled": old.get("enabled", True)}, {"enabled": enabled})

    async def apply_one() -> dict[str, Any]:
        out = await _save_mcp(name, change)
        if out.get("ok"):
            out["server"] = {"name": name, "enabled": enabled}
        return out

    kind = "mcp_server.enable" if enabled else "mcp_server.disable"
    return await _gated(caller, kind, f"{'Turn on' if enabled else 'Turn off'} MCP server {name}",
                        {"id": name, "label": name, "detail": _server_detail(existing)}, "",
                        user_instruction, apply_one)


# ── CLI instruction files ───────────────────────────────────────────────────


async def _memory_target(path: str, workspace_path: str, actor: dict[str, Any]) -> tuple[Any, str, Any]:
    """(workspace root, workspace, listed file) for a memory change; the file
    must be one memory_list reports, as for reading."""
    from agent_team_backend import native_memory

    chosen = workspace_path or str(actor.get("workspace") or "")
    root = core._memory_workspace_root(chosen)
    wanted = str(Path(str(path or "")).expanduser())
    listing = await asyncio.to_thread(native_memory.scan, None, root)
    entry = next((row.as_dict() for row in listing if row.as_dict().get("path") == wanted), None)
    return root, chosen, entry


def _instruction_text(path: str, root: Path | None, recorded: bool = True) -> str | None:
    """What an instruction file holds, for the record to put it back from
    (memory_restore only has the last version); None when it may not hold it,
    or, not ``recorded``, when memory_restore could not bring it back as it is."""
    from agent_team_backend import guard_off, native_memory

    try:
        # The bytes as they are: read() smooths over line ends and bad bytes.
        text = Path(path).read_bytes().decode("utf-8") if native_memory.read(path, None, root)["exists"] else ""
    except (OSError, ValueError):
        return None
    return text if not recorded or guard_off.may_keep(text) else None


async def _memory_write(write: Any, *args: Any) -> dict[str, Any]:
    from agent_team_backend import native_memory, server_link

    try:
        result = await asyncio.to_thread(write, *args)
    except native_memory.MemoryConflictError as err:
        return {"ok": False, "error": str(err), "error_code": "MEMORY_FILE_CONFLICT"}
    except ValueError as err:
        return {"ok": False, "error": str(err), "error_code": "MEMORY_FILE_REJECTED"}
    except OSError as err:
        return {"ok": False, "error": str(err), "error_code": "MEMORY_WRITE_FAILED"}
    server_link.sync_soon("memory")
    return {"ok": True, **result}


@core.server.tool()
async def memory_save(path: str, text: str, expected_modified: float, ctx: Context, workspace_path: str = "",
                      user_instruction: str = "") -> dict:
    """Write one CLI instruction file (CLAUDE.md, AGENTS.md ...), as
    Settings → Memory does; the text it replaces is kept for memory_restore.

    path: one memory_list reports; text: the whole new content;
    expected_modified: the `modified` memory_list gave when you read it (0
    for a file that does not exist yet) — a file changed since fails with
    MEMORY_FILE_CONFLICT. workspace_path defaults to your pane's workspace.
    Returns {ok, status: "executed", path, size, modified} or {ok: false,
    error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import change_gate, guard_off, native_memory

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(text, str):
        return _bad("text is required", "MEMORY_FILE_REJECTED")
    expected = float(expected_modified) if isinstance(expected_modified, (int, float)) else None
    root, workspace, entry = await _memory_target(path, workspace_path, _actor(caller))
    if entry is None:
        return _bad(f"not a known instruction file: {path!r}; pass a path memory_list returns",
                    "MEMORY_FILE_REJECTED")

    old = await asyncio.to_thread(_instruction_text, entry["path"], root)

    async def apply_one() -> dict[str, Any]:
        # A file changed since fails on expected_modified: this is what goes.
        text_now = await asyncio.to_thread(_instruction_text, entry["path"], root)
        await change_gate.record_first({entry["path"]: {
            "modified": expected, **({"text": text_now, "workspace": workspace} if text_now is not None else {})}})
        kept = {"text": text} if await asyncio.to_thread(guard_off.may_keep, text) else {}
        out = await _memory_write(native_memory.save, entry["path"], text, None, root, expected)
        if out.get("ok"):
            out.update(after={"modified": out.get("modified"), "size": out.get("size"), **kept})
        return out

    label = entry.get("relative") or entry["path"]
    return await _gated(caller, "memory.update", f"Edit instruction file {label}",
                        {"id": entry["path"], "label": label,
                         "detail": {"location": entry["path"], "content": text}, "kept": old is not None,
                         "last_kept": await asyncio.to_thread(_instruction_text, entry["path"], root, False) is not None}, workspace,
                        user_instruction, apply_one)


@core.server.tool()
async def memory_restore(path: str, expected_modified: float, ctx: Context, workspace_path: str = "",
                         user_instruction: str = "") -> dict:
    """Put back the version of a CLI instruction file its last save replaced,
    as Settings → Memory's restore does (restoring again undoes it).

    path: one memory_list reports; expected_modified: its current `modified`.
    workspace_path defaults to your pane's workspace. Returns {ok, status:
    "executed", path, size, modified} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import native_memory

    caller, failure = _caller(ctx)
    if failure:
        return failure
    expected = float(expected_modified) if isinstance(expected_modified, (int, float)) else None
    root, workspace, entry = await _memory_target(path, workspace_path, _actor(caller))
    if entry is None:
        return _bad(f"not a known instruction file: {path!r}; pass a path memory_list returns",
                    "MEMORY_FILE_REJECTED")

    async def apply_one() -> dict[str, Any]:
        out = await _memory_write(native_memory.restore_previous, entry["path"], None, root, expected)
        if out.get("ok"):
            out.update(before={"modified": expected}, after={"modified": out.get("modified"), "size": out.get("size")})
        return out

    label = entry.get("relative") or entry["path"]
    return await _gated(caller, "memory.restore", f"Restore the previous version of {label}",
                        {"id": entry["path"], "label": label, "detail": {"location": entry["path"]}}, workspace,
                        user_instruction, apply_one)


# ── Skills ──────────────────────────────────────────────────────────────────


async def _skill_op(operation: Any, *args: Any, name: str, event: str, **kwargs: Any) -> dict[str, Any]:
    """Run one Skills store change as the window's handler does
    (_run_skill_operation): then tell every Skills view and sync."""
    from agent_team_backend import server_link, skills_events
    from agent_team_backend.skills_store import (
        SkillConflictError, SkillConsentRequired, SkillNotFoundError, SkillsStoreError, SkillValidationError,
    )

    try:
        result = await asyncio.to_thread(operation, *args, **kwargs)
    except SkillNotFoundError as err:
        return {"ok": False, "error": str(err), "error_code": "SKILL_NOT_FOUND"}
    except SkillConflictError as err:
        return {"ok": False, "error": str(err), "error_code": "SKILL_CONFLICT"}
    except SkillConsentRequired as err:
        return {"ok": False, "error": str(err), "error_code": "SKILL_CONSENT_REQUIRED"}
    except SkillValidationError as err:
        return {"ok": False, "error": str(err), "error_code": "SKILL_VALIDATION_ERROR"}
    except SkillsStoreError as err:
        return {"ok": False, "error": str(err), "error_code": "SKILLS_STORE_ERROR"}
    await skills_events.notify_skills_changed(name, event)
    server_link.sync_soon("skills")
    return {"ok": True, **result}


@core.server.tool()
async def skills_create(name: str, description: str, ctx: Context, user_instruction: str = "") -> dict:
    """Create a skill in the shared Skills library (Settings → Skills → New).

    name: the skill's folder name; description: when a CLI should use it.
    Its instructions are written next with skills_save. Returns {ok, status:
    "executed", skill} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app

    caller, failure = _caller(ctx)
    if failure:
        return failure

    async def apply_one() -> dict[str, Any]:
        # The user's confirmation (or instruction) is the consent the window asks for.
        out = await _skill_op(app.skills_store.create_skill, name, description, name=name, event="create",
                              consent=True)
        if out.get("ok"):
            out.update(before=None, after={"name": name, "description": description})
        return out

    return await _gated(caller, "skill.create", f"Create skill {name}",
                        {"id": str(name), "label": str(name),
                         "detail": {"description": description, "location": str(app.skills_store.root / str(name))}},
                        "",
                        user_instruction, apply_one)


def _skill_text(name: str, revision: str) -> dict[str, Any] | None:
    """A skill as it is at ``revision`` (the only one a save writes over), for
    the record to put it back from; None when it may not hold it."""
    from agent_team_backend import app, change_gate
    from agent_team_backend.skills_store import SkillsStoreError

    try:
        skill = app.skills_store.get_skill(name)["skill"]
        held = {"fields": skill["fields"], "body": skill["body"]}
        kept = skill.get("revision") == revision and change_gate.recordable("skill.update", held) == held
    except (SkillsStoreError, OSError, TypeError, ValueError, KeyError):
        return None
    return held if kept else None


@core.server.tool()
async def skills_save(name: str, fields: dict[str, Any], body: str, expected_revision: str, ctx: Context,
                      user_instruction: str = "") -> dict:
    """Edit a skill Navide created in the shared Skills library (Settings → Skills).

    fields: frontmatter fields to change (description ...; the name stays);
    body: the whole new instructions; expected_revision: the revision
    skills_inspect gave — a skill changed since fails with SKILL_CONFLICT.
    Returns {ok, status: "executed", skill} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app, change_gate

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(fields, dict) or not isinstance(body, str):
        return _bad("fields must be an object and body a string")
    old = await asyncio.to_thread(_skill_text, name, expected_revision)

    async def apply_one() -> dict[str, Any]:
        await change_gate.record_first({str(name): {"revision": expected_revision, **(old or {})}})
        out = await _skill_op(app.skills_store.save_skill, name, fields, body, expected_revision,
                              name=name, event="save")
        if out.get("ok"):
            revision = (out.get("skill") or {}).get("revision")
            out.update(after={"revision": revision, **(await asyncio.to_thread(_skill_text, name, revision) or {})})
        return out

    return await _gated(caller, "skill.update", f"Edit skill {name}",
                        {"id": str(name), "label": str(name),
                         "detail": {"description": fields.get("description") or "", "content": body,
                                    "location": str(app.skills_store.root / str(name))},
                         "kept": old is not None}, "",
                        user_instruction, apply_one)


@core.server.tool()
async def skills_delete(name: str, ctx: Context, user_instruction: str = "") -> dict:
    """Delete a skill Navide created from the shared Skills library; it goes
    to the system Trash. Returns {ok, status: "executed", name, deleted} or
    {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app

    caller, failure = _caller(ctx)
    if failure:
        return failure

    async def apply_one() -> dict[str, Any]:
        out = await _skill_op(app.skills_store.delete_skill, name, name=name, event="delete")
        if out.get("ok"):
            out.update(before={"name": name}, after={"deleted": True})
        return out

    return await _gated(caller, "skill.delete", f"Delete skill {name}",
                        {"id": str(name), "label": str(name),
                         "detail": {"location": str(app.skills_store.root / str(name))}}, "",
                        user_instruction, apply_one)


@core.server.tool()
async def skills_migrate_native(real_path: str, ctx: Context, user_instruction: str = "") -> dict:
    """Move a skill a CLI keeps in its own folder into the shared Skills
    library, leaving a link where it was so that CLI still reads it
    (Settings → Skills → Move to library).

    real_path: the native skill's real_path from skills_list. Undo with
    skills_restore_native. Returns {ok, status: "executed", skill, from} or
    {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app

    caller, failure = _caller(ctx)
    if failure:
        return failure
    name = Path(str(real_path or "")).name

    async def apply_one() -> dict[str, Any]:
        # Consent is per item in the window; the user's confirmation is it here.
        out = await _skill_op(app.skills_store.migrate_native, real_path, name=name, event="migrate_native",
                              consent=True)
        if out.get("ok"):
            out.update(before={"real_path": real_path}, after={"name": (out.get("skill") or {}).get("name", name)})
        return out

    return await _gated(caller, "skill.migrate", f"Move skill {name} into the shared library",
                        {"id": str(real_path), "label": name, "detail": {"location": str(real_path)}}, "",
                        user_instruction, apply_one)


@core.server.tool()
async def skills_restore_native(name: str, ctx: Context, user_instruction: str = "") -> dict:
    """Undo skills_migrate_native: the skill goes back to the CLI folder it
    came from. Returns {ok, status: "executed", ...} or {ok: false, error,
    error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app

    caller, failure = _caller(ctx)
    if failure:
        return failure

    async def apply_one() -> dict[str, Any]:
        out = await _skill_op(app.skills_store.restore_native, name, name=name, event="restore_native")
        if out.get("ok"):
            out.update(before={"name": name}, after={"restored": True})
        return out

    return await _gated(caller, "skill.restore", f"Move skill {name} back to its CLI",
                        {"id": str(name), "label": str(name),
                         "detail": {"location": str(app.skills_store.root / str(name))}}, "",
                        user_instruction, apply_one)


# ── group chats ─────────────────────────────────────────────────────────────


async def _chat_op(work: Any) -> tuple[Any, dict[str, Any] | None]:
    """Await a group chat change; (result, None) or (None, error answer), the
    codes the window's handlers answer with."""
    from agent_team_backend.group_chat_store import GroupChatInvalid, GroupChatNotFound

    try:
        return await work, None
    except GroupChatNotFound:
        return None, {"ok": False, "error": "no such group chat", "error_code": "NOT_FOUND"}
    except (GroupChatInvalid, TypeError, ValueError) as err:
        return None, {"ok": False, "error": str(err), "error_code": "BAD_REQUEST"}


async def _chat(chat_id: str) -> tuple[Any, dict[str, Any] | None]:
    from agent_team_backend import group_chat_ws

    eng = group_chat_ws.engine()
    return await _chat_op(asyncio.to_thread(eng.store.get, chat_id))


async def _chat_members(chat_id: str) -> list[str]:
    from agent_team_backend import group_chat_ws

    eng = group_chat_ws.engine()
    return [m.pane_id for m in await asyncio.to_thread(eng.store.members, chat_id)]


def _chat_detail(fields: dict[str, Any]) -> dict[str, Any]:
    """A group chat's settings as a confirmation card shows them."""
    commander = str(fields.get("commander_ref") or "")
    writer = str(fields.get("summary_writer") or "")
    return {
        "new_name": fields.get("name") if "members" not in fields else "",
        "members": [_pane_name(p) for p in fields.get("members") or []],
        "commander": _pane_name(commander) if commander else "",
        "budget": fields.get("budget_per_hour"), "rounds": fields.get("max_rounds"),
        "offline": fields.get("offline_policy") or "", "summary_writer": _pane_name(writer) if writer else "",
    }


def _elsewhere(actor: dict[str, Any], pane_ids: list[Any]) -> list[list[str]]:
    """The panes among ``pane_ids`` outside the caller's workspace, as
    [name, workspace folder] pairs (two of them may share a name); "" for a
    workspace that is not known, which
    counts as outside. Named on the card, and in the summary of a change the
    user's instruction carried out."""
    from agent_team_backend import agent_messaging, change_gate

    out: list[list[str]] = []
    for pane_id in dict.fromkeys(str(p) for p in pane_ids if p):
        pane = agent_messaging.get(pane_id)
        space = pane.workspace_path if pane else ""
        if change_gate._cross_workspace(actor, space, []):
            out.append([_pane_name(pane_id), pane.workspace_label if pane and space else ""])
    return out


@core.server.tool()
async def group_chat_create(name: str, members: list[str], ctx: Context, workspace: str = "",
                            commander_kind: str = "", commander_ref: str = "", budget_per_hour: int | None = None,
                            max_rounds: int | None = None, offline_policy: str = "", summary_writer: str = "",
                            user_instruction: str = "") -> dict:
    """Create a group chat, as Navide's group chat panel does.

    members: pane ids (cli_list_targets), at least one, no plain terminals;
    workspace defaults to your pane's. commander_kind "pane" or "commander"
    with commander_ref its pane id or commander id; left out, the first
    member moderates. budget_per_hour, max_rounds, offline_policy ("free" by
    default) and summary_writer (a member pane id) as in the panel.
    Returns {ok, status: "executed", chat} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import group_chat_ws

    caller, failure = _caller(ctx)
    if failure:
        return failure
    actor = _actor(caller)
    space = workspace or str(actor.get("workspace") or "")
    _checked, failure = await _chat_op(asyncio.to_thread(group_chat_ws._check_members, members))
    if failure:
        return failure
    payload: dict[str, Any] = {"name": name, "members": list(members), "workspace": space,
                               "offline_policy": offline_policy, "summary_writer": summary_writer}
    if commander_kind:
        payload.update(commander_kind=commander_kind, commander_ref=commander_ref)
    if budget_per_hour is not None:
        payload["budget_per_hour"] = budget_per_hour
    if max_rounds is not None:
        payload["max_rounds"] = max_rounds

    async def apply_one() -> dict[str, Any]:
        eng = group_chat_ws.engine()
        view, err = await _chat_op(group_chat_ws.create_chat(eng, payload))
        if err:
            return err
        await eng.emit_changed(view["id"])
        return {"ok": True, "chat": view, "before": None,
                "after": {"id": view["id"], "name": view["name"], "members": list(members)}}

    commander = [commander_ref] if commander_kind == "pane" else []
    elsewhere = _elsewhere(actor, [*members, *commander, summary_writer])
    detail = {"workspace": space, **_chat_detail(payload), **({"elsewhere": elsewhere} if elsewhere else {})}
    return await _gated(caller, "group_chat.create", f"Create group chat {name!r}",
                        {"id": "new", "label": name, "detail": detail}, space,
                        user_instruction, apply_one)


@core.server.tool()
async def group_chat_update(id: str, changes: dict[str, Any], ctx: Context, user_instruction: str = "") -> dict:
    """Change a group chat's settings, as Navide's group chat panel does.

    changes: any of name, commander_kind, commander_ref (a "pane" commander
    must be a member), budget_per_hour, max_rounds, offline_policy,
    summary_writer. Returns {ok, status: "executed", chat} or {ok: false,
    error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import group_chat_ws
    from agent_team_backend.group_chat_store import UPDATABLE

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(changes, dict) or not changes:
        return _bad("update needs a changes object")
    unknown = set(changes) - set(UPDATABLE)
    if unknown:
        return _bad(f"cannot change {', '.join(sorted(unknown))}")
    chat, failure = await _chat(str(id or ""))
    if failure:
        return failure
    before = {key: getattr(chat, key) for key in changes}

    async def apply_one() -> dict[str, Any]:
        eng = group_chat_ws.engine()
        view, err = await _chat_op(group_chat_ws.update_chat(eng, chat.id, dict(changes)))
        if err:
            return err
        await eng.emit_changed(chat.id)
        return {"ok": True, "chat": view, "before": before, "after": {key: view.get(key) for key in changes}}

    commander_kind = changes.get("commander_kind", chat.commander_kind)
    # Turning the commander into a pane takes in the one already named, too.
    commander = ([changes.get("commander_ref", chat.commander_ref)]
                 if commander_kind == "pane" and ({"commander_kind", "commander_ref"} & set(changes)) else [])
    elsewhere = _elsewhere(_actor(caller), [*commander, changes.get("summary_writer")])
    return await _gated(caller, "group_chat.update", f"Change group chat {chat.name!r}",
                        {"id": chat.id, "label": chat.name,
                         "detail": {"workspace": chat.workspace, **_chat_detail(changes),
                                    **({"elsewhere": elsewhere} if elsewhere else {})}},
                        chat.workspace, user_instruction, apply_one)


@core.server.tool()
async def group_chat_members(id: str, ctx: Context, add: list[str] | None = None, remove: list[str] | None = None,
                             modes: dict[str, str] | None = None, user_instruction: str = "") -> dict:
    """Add or remove group chat members, or set a member's mode ("all" hears
    every message, "mention" only when named), as the group chat panel does.

    add / remove: pane ids; modes: {pane_id: "all" | "mention"}. Returns
    {ok, status: "executed", chat} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import group_chat_ws

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not (add or remove or modes):
        return _bad("give add, remove or modes")
    chat, failure = await _chat(str(id or ""))
    if failure:
        return failure
    payload = {"add": list(add or []), "remove": list(remove or []), "modes": dict(modes or {})}
    before = await _chat_members(chat.id)

    async def apply_one() -> dict[str, Any]:
        eng = group_chat_ws.engine()
        view, err = await _chat_op(group_chat_ws.change_members(eng, chat.id, payload))
        if err:
            return err
        await eng.emit_changed(chat.id)
        return {"ok": True, "chat": view, "before": {"members": before},
                "after": {"members": [m["pane_id"] for m in view.get("members") or []]}}

    detail = {"workspace": chat.workspace, "add": [_pane_name(p) for p in payload["add"]],
              "remove": [_pane_name(p) for p in payload["remove"]],
              "receive": {_pane_name(p): mode for p, mode in payload["modes"].items()}}
    elsewhere = _elsewhere(_actor(caller), payload["add"])
    if elsewhere:
        detail["elsewhere"] = elsewhere
    return await _gated(caller, "group_chat.members", f"Change the members of group chat {chat.name!r}",
                        {"id": chat.id, "label": chat.name, "detail": detail},
                        chat.workspace, user_instruction, apply_one)


@core.server.tool()
async def group_chat_delete(id: str, ctx: Context, user_instruction: str = "") -> dict:
    """Delete a group chat with its messages, as the group chat panel does.
    Returns {ok, status: "executed", id} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import group_chat_ws

    caller, failure = _caller(ctx)
    if failure:
        return failure
    chat, failure = await _chat(str(id or ""))
    if failure:
        return failure
    members = await _chat_members(chat.id)

    async def apply_one() -> dict[str, Any]:
        eng = group_chat_ws.engine()
        _done, err = await _chat_op(group_chat_ws.delete_chat(eng, chat.id))
        if err:
            return err
        await eng.emit_changed(chat.id)
        return {"ok": True, "id": chat.id, "before": {"name": chat.name, "members": members},
                "after": {"deleted": True}}

    return await _gated(caller, "group_chat.delete", f"Delete group chat {chat.name!r}",
                        {"id": chat.id, "label": chat.name,
                         "detail": {"workspace": chat.workspace, "members": [_pane_name(p) for p in members]}},
                        chat.workspace,
                        user_instruction, apply_one)


#: How long a commander's new body pane has to reach the backend after the
#: window opened it, as a wake from the chat waits for a pane.
_BODY_WAIT_S = 30.0
_BODY_POLL_S = 0.5
_NO_WINDOW = "Navide has no open window, so the commander's pane could not be opened"
#: The window took the spawn request but did not answer in time: the pane
#: may still open (cli_open_agent's own no-verdict case, in its words).
_NO_SPAWN_ANSWER = ("no answer from the window about the commander's pane. Check cli_list_targets "
                    "before retrying: the pane may exist already, in which case creating it again "
                    "would open a second one")


def _account_name(agent_key: str, account_id: str) -> str:
    """The name the user gave a CLI account, as the create dialog shows it."""
    from agent_team_backend import account_switch_verify, app

    try:
        return account_switch_verify._account_label(app, agent_key, account_id)
    except Exception:  # noqa: BLE001 - the card still reads without it
        return ""


async def _close_pane(workspace: str, pane_id: str) -> bool:
    """Close a pane the way cli_close_agent does; False when the window did not."""
    try:
        reply = await core._ui_request(workspace, "invoke", route_pane_id=pane_id, action="ui.pane.close",
                                       args={"paneId": pane_id})
    except Exception:  # noqa: BLE001 - reported to the caller as not closed
        return False
    return bool(reply.get("ok"))


async def _open_body(workspace: str, agent_key: str, name: str, model: str, effort: str,
                     pin: str) -> tuple[Any, dict[str, Any] | None]:
    """Open the commander's body pane as the create dialog's spawn does (no
    task, no parent pane), and wait until the backend knows it."""
    import secrets

    from agent_team_backend import agent_messaging, channels

    # With no window open, the app is asked for one first, as a wake from the
    # chat does (one ask per workspace at a time).
    if not await channels.open_window(workspace) or not await core._wait_window_ready(workspace):
        return None, _bad(_NO_WINDOW, "NO_WINDOW")
    payload: dict[str, Any] = {"requester_pane_id": "", "agent_key": agent_key, "name": name, "task": "",
                               "target_workspace": workspace}
    if model:
        payload["model"] = model
    if effort:
        payload["effort"] = effort
    if pin:
        payload["profile_id"] = pin
    request_id = f"commander:spawn:{secrets.token_hex(8)}"
    verdict, _kickoff = await core.request_spawn(request_id, payload)
    # An empty task has no kickoff to wait for.
    core._pending_kickoffs.pop(request_id, None)
    if verdict is None:
        return None, _bad(_NO_SPAWN_ANSWER, "SPAWN_NO_ANSWER")
    if not verdict.get("ok"):
        return None, _bad(str(verdict.get("error") or "the window did not open the pane"), "SPAWN_REFUSED")
    pane_id = str(verdict.get("pane_id") or "")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _BODY_WAIT_S
    while pane_id:
        pane = agent_messaging.current(pane_id)
        if pane is not None:
            return pane, None
        if loop.time() >= deadline:
            break
        await asyncio.sleep(_BODY_POLL_S)
    closed = bool(pane_id) and await _close_pane(workspace, pane_id)
    return None, _bad("the new pane did not come up in time"
                      + ("; it was closed" if closed else "; it could not be closed, close it in Navide"),
                      "BODY_TIMEOUT")


@core.server.tool()
async def commander_create(name: str, ctx: Context, agent: str = "", workspace: str = "", duty: str = "",
                           account_id: str = "", model: str = "", effort: str = "", icon: str = "",
                           color: str = "", pane_id: str = "", user_instruction: str = "") -> dict:
    """Create a commander, as Navide's Create commander dialog does.

    Without pane_id a new pane is opened for it (agent: the CLI, e.g.
    "claude"; workspace defaults to your pane's; account_id, model and
    effort only when given, else the CLI's defaults) and made the
    commander; with no Navide window open, one is opened first. With pane_id (cli_list_targets) that existing pane becomes
    the commander, and its chat bindings and schedules move to the
    commander; the card says how many. duty, icon and color as in the
    dialog. Returns {ok, status: "executed", commander} or {ok: false,
    error, error_code}; if the new pane cannot become the commander it is
    closed again.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import agent_messaging, change_gate, commander_service, commander_ws
    from agent_team_backend.commander_store import CommanderInvalid

    caller, failure = _caller(ctx)
    if failure:
        return failure
    actor = _actor(caller)
    svc = commander_service.current()
    body = None
    if pane_id:
        body = agent_messaging.current(pane_id)
        if body is None:
            return _bad("no such pane", "NOT_FOUND")
    agent_key = (agent or "").strip() or (body.agent_key if body is not None else "")
    if body is not None:
        # The pane's own workspace, never one the caller names: that is where
        # its bindings and schedules live, and the gate checks it as such.
        space = body.workspace_path
        if (workspace or "").strip() and change_gate._normalize_ws(workspace.strip()) != change_gate._normalize_ws(space):
            return _bad("workspace must be the pane's own workspace when pane_id is given")
    else:
        space = (workspace or "").strip() or str(actor.get("workspace") or "")
    if not agent_key:
        return _bad("agent is required to open the commander's pane (e.g. \"claude\")")
    if not space:
        return _bad("workspace is required")
    refusal = core._refuse_unsupported_model(agent_key, model.strip(), effort.strip())
    if refusal:
        return _bad(refusal)
    fields = {"name": name.strip(), "icon": icon, "color": color, "duty": duty.strip(), "workspaces": [space],
              "agent_key": agent_key, "account_id": account_id, "model": model.strip()}
    try:
        checked = svc.store._validated(fields)
    except CommanderInvalid as err:
        return _bad(str(err))
    if any(c.name.lower() == checked["name"].lower() for c in await asyncio.to_thread(svc.store.list)):
        return _bad(f"a commander named {checked['name']!r} already exists")
    if body is not None and await asyncio.to_thread(svc.store.commander_of_body, body.pane_id):
        return _bad("that pane already is a commander")
    pin = ""
    if body is None:
        # The account a new pane runs on, checked as cli_open_agent checks it
        # (an API key the user has not allowed agents to use is refused).
        from . import open_agent_account

        caller_entry = agent_messaging.get(caller.pane_id) if caller.kind == "pane" else None
        account_choice = await asyncio.to_thread(
            open_agent_account.resolve, agent_key, account_id, caller.pane_id if caller.kind == "pane" else "",
            caller_entry.agent_key if caller_entry else "")
        if isinstance(account_choice, dict):
            return account_choice
        pin = account_choice.pin

    detail: dict[str, Any] = {"duty": checked["duty"], "workspace": space, "cli": agent_key,
                              "account": _account_name(agent_key, pin or account_id) if (pin or account_id) else "",
                              "model": checked["model"], "effort": effort.strip()}
    if body is not None:
        counts = await asyncio.to_thread(svc.upgrade_counts, body.pane_id)
        detail.update(body_pane=_pane_name(body.pane_id),
                      moves={"bindings": counts.get("channel_binding", 0), "schedules": counts.get("scheduler_job", 0)})

    async def apply_one() -> dict[str, Any]:
        pane, opened = body, False
        if pane is None:
            pane, err = await _open_body(space, agent_key, checked["name"], checked["model"], effort.strip(), pin)
            if err:
                return err
            opened = True
        try:
            made = await asyncio.to_thread(svc.upgrade_pane, pane, fields)
        except (CommanderInvalid, TypeError) as err:
            if not opened:
                return _bad(str(err))
            closed = await _close_pane(space, pane.pane_id)
            return _bad(f"{err}; the pane opened for it was "
                        + ("closed" if closed else "left open and could not be closed, close it in Navide"))
        except BaseException:
            # Any other failure (a database error, a migrator's) or a
            # cancellation: the pane opened for it is closed, the error stands.
            if opened:
                await asyncio.shield(_close_pane(space, pane.pane_id))
            raise
        summary = await asyncio.to_thread(svc.summary, made)
        await commander_ws.broadcast_changed(made.id)
        await commander_ws._apply_model(pane.pane_id, checked["model"])
        return {"ok": True, "commander": summary, "before": None, "after": {"id": made.id, "name": made.name}}

    return await _gated(caller, "commander.create", f"Create commander {checked['name']!r}",
                        {"id": "new", "label": checked["name"], "workspace": space, "detail": detail}, space,
                        user_instruction, apply_one)
