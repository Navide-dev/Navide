"""Tools for changes the user can already make in Navide's window and an agent
could not (0.2.58, plan mcp-agent_fb0090 P3): extending a share link,
revoking every share link, renaming and ranking CLI accounts, naming a
workspace, and one setting of an installed plugin.

Every one goes through the change gate (change_gate.run): with a
``user_instruction`` receipt for an instruction the user gave this pane it
runs at once; without one the user is asked first in Navide.

Registered on the core server by the import at the end of server.py, last,
so the tools/list order before them stays unchanged.
"""

from __future__ import annotations

import asyncio
import os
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
                 user_instruction: str, apply_one: Any) -> dict[str, Any]:
    """Run one change through the gate. ``apply_one()`` performs it and
    answers {ok, before?, after?, error?, **answer}; on execute the answer
    is its result with the gate's status."""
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
    # An app-wide change (share links, accounts, plugin settings) reaches no
    # other workspace: it is checked as the caller's own. A caller with no
    # workspace (external) still counts as outside and is always asked.
    answer = await change_gate.run(actor, kind, summary, [target], workspace or actor.get("workspace", ""),
                                   user_instruction or "", apply)
    if answer.get("status") == "executed":
        result = dict((answer.get("results") or [{}])[0])
        result.pop("id", None)
        return {**result, "status": "executed"}
    return answer


# ── share links ─────────────────────────────────────────────────────────────


def _link_item(link_id: str, title: Any) -> dict[str, Any]:
    """A share link on the card: its title, or Navide's name for an untitled one."""
    title = str(title or "").strip()
    return {"id": link_id, "label": title} if title else {"id": link_id, "label": "", "label_key": "untitled_link"}


def _link_id(row: dict[str, Any]) -> str:
    return str(row.get("linkId") or row.get("link_id") or "")


def _link_created(row: dict[str, Any]) -> str:
    """When a link was made, as the Share list's Created column shows it."""
    import datetime

    raw = row.get("createdAt")
    try:
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
            at = datetime.datetime.fromtimestamp(raw / 1000 if raw > 1e11 else raw)
        elif isinstance(raw, str) and raw.strip():
            at = datetime.datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            at = at.astimezone() if at.tzinfo else at
        else:
            return ""
    except (OverflowError, OSError, ValueError):
        return ""
    return at.strftime("%Y-%m-%d %H:%M")


def _link_items(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every listed link on the card; two with the same title (or both
    untitled) also show when each was made."""
    titles = [str(row.get("title") or "").strip() for row in rows]
    items = []
    for row, title in zip(rows, titles):
        item = _link_item(_link_id(row), title)
        if titles.count(title) > 1 and _link_created(row):
            item["hint"] = _link_created(row)
        items.append(item)
    return items


@core.server.tool()
async def share_extend(link_id: str, ctx: Context, ttl_days: int = 7, user_instruction: str = "") -> dict:
    """Extend one share link of this account, from now (requires Navide Cloud).

    ttl_days: how long the link keeps opening from now, 1 to 30 (7 is what
    Navide's own Extend button gives). Returns {ok, status: "executed",
    expiresAt?, ...} or {ok: false, error}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import share_links

    if not core._share_cloud_ready():
        return {"ok": False, "error": core._SHARE_NEEDS_CLOUD}
    caller, failure = _caller(ctx)
    if failure:
        return failure
    if isinstance(ttl_days, bool) or not isinstance(ttl_days, int) or not 1 <= ttl_days <= 30:
        return {"ok": False, "error": "ttl_days must be a whole number of days from 1 to 30", "error_code": "BAD_REQUEST"}

    async def apply_one() -> dict[str, Any]:
        async def call(client: Any) -> dict:
            return await share_links.extend(client, link_id, ttl_days * 86400)

        out = await core._share_run(call)
        return {**out, "after": {"ttl_days": ttl_days}} if out.get("ok") else out

    async def listing(client: Any) -> dict:
        return {"links": await share_links.list_links(client)}

    # The card names the link by its title; a failed lookup leaves it untitled.
    try:
        listed = await core._share_run(listing)
    except Exception:  # noqa: BLE001 - the name is only for the card
        listed = {}
    rows = [row for row in listed.get("links") or [] if isinstance(row, dict)]
    item = next((i for i in _link_items(rows) if i["id"] == link_id), _link_item(link_id, ""))
    return await _gated(caller, "share.extend", f"Extend share link {link_id} by {ttl_days} days",
                        {**item, "detail": {"days": ttl_days}}, "", user_instruction, apply_one)


@core.server.tool()
async def share_revoke_all(ctx: Context, user_instruction: str = "") -> dict:
    """Revoke every share link of this account at once (requires Navide Cloud).

    All of them stop opening and their stored copies are deleted.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import change_gate, share_links

    if not core._share_cloud_ready():
        return {"ok": False, "error": core._SHARE_NEEDS_CLOUD}
    caller, failure = _caller(ctx)
    if failure:
        return failure

    async def listing(client: Any) -> dict:
        return {"links": await share_links.list_links(client)}

    listed = await core._share_run(listing)
    if not listed.get("ok", True) or "links" not in listed:
        return listed
    # One item per link, so the gate counts each toward the instruction's
    # deletion allowance and the user can untick any of them.
    targets = _link_items([row for row in listed["links"] if isinstance(row, dict)])
    targets = [t for t in targets if t["id"]]
    if not targets:
        return {"ok": True, "status": "executed", "revoked": 0}

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        results = []
        for item in items:
            async def call(client: Any, link_id: str = item["id"]) -> dict:
                return await share_links.revoke(client, link_id)

            try:
                out = await core._share_run(call)
            except Exception as err:  # noqa: BLE001 - reported per item, like the gate expects
                out = {"ok": False, "error": str(err)}
            results.append({"id": item["id"], "ok": bool(out.get("ok", True)) and not out.get("error"),
                            **({"error": out["error"]} if out.get("error") else {})})
        return results

    actor = _actor(caller)
    answer = await change_gate.run(actor, "share.purge", f"Revoke {len(targets)} share links", targets,
                                   actor.get("workspace", ""), user_instruction or "", apply)
    if answer.get("status") == "executed":
        results = answer.get("results") or []
        return {"ok": all(r.get("ok") for r in results), "status": "executed",
                "revoked": sum(1 for r in results if r.get("ok")), "results": results}
    return answer


# ── CLI accounts ────────────────────────────────────────────────────────────


@core.server.tool()
async def cli_account_rename(agent: str, profile_id: str, name: str, ctx: Context,
                             user_instruction: str = "") -> dict:
    """Rename one CLI account (the name shown for it in Navide).

    agent: the CLI's agent key (cli_accounts_list); profile_id: the account
    id, "__default__" for the built-in Default account. An empty name clears
    the name. Returns {ok, status: "executed", name} or {ok: false, error}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app
    from agent_team_backend.profiles_store import DEFAULT_SLOT_ID
    from agent_team_backend.ws_handlers import _broadcast_profiles_changed

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(name, str):
        return {"ok": False, "error": "name must be a string", "error_code": "BAD_REQUEST"}
    store = app.cli_profiles_store

    def current() -> str | None:
        doc = store.list()
        if profile_id == DEFAULT_SLOT_ID:
            return str((doc.get("defaultNames") or {}).get(agent) or "")
        for p in doc.get("profiles") or []:
            if p.get("id") == profile_id and p.get("agentKey") == agent:
                return str(p.get("name") or "")
        return None

    before = current()
    if before is None:
        return {"ok": False, "error": f"{agent} has no account {profile_id}", "error_code": "NOT_FOUND"}

    async def apply_one() -> dict[str, Any]:
        try:
            if profile_id == DEFAULT_SLOT_ID:
                store.set_default_name(agent, name)
            else:
                store.rename(profile_id, name)
        except (KeyError, ValueError) as err:
            return {"ok": False, "error": str(err.args[0]) if err.args else str(err)}
        await _broadcast_profiles_changed("rename")
        return {"ok": True, "name": name, "before": {"name": before}, "after": {"name": name}}

    label = before or profile_id
    return await _gated(caller, "account.rename", f"Rename {agent} account {label} to {name!r}",
                        {**_account_item(f"{agent}/{profile_id}", profile_id, before),
                         **_account_hint(store.list(), agent, profile_id, before),
                         **_hinted((await _same_cli_hints(store.list(), agent, [profile_id])).get(profile_id)),
                         "detail": {"new_name": name}}, "",
                        user_instruction, apply_one)


#: The CLI names Navide's account list shows (src/shared/aiCliProfiles.ts).
_CLI_LABELS = {
    "claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity CLI", "grok": "Grok CLI",
    "kimi": "Kimi Code", "opencode": "OpenCode", "qwen": "Qwen Code", "kilo": "Kilo Code", "pi": "Pi",
    "copilot": "Copilot CLI", "cursor": "Cursor CLI", "aider": "Aider", "muse": "Muse Code", "droid": "Droid",
}


def _account_shown(doc: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Every account as (CLI, account id, the name it is shown under:
    its name, or "" for an unnamed Default or account)."""
    from agent_team_backend.profiles_store import DEFAULT_SLOT_ID

    out = [(str(p.get("agentKey") or ""), str(p.get("id") or ""), str(p.get("name") or ""))
           for p in doc.get("profiles") or [] if isinstance(p, dict)]
    out += [(str(agent), DEFAULT_SLOT_ID, str(name or "")) for agent, name in (doc.get("defaultNames") or {}).items()]
    return out


def _shown_as(profile_id: str, shown: str) -> str:
    """What an account reads as on a card: its name, or which unnamed kind it is."""
    from agent_team_backend.profiles_store import DEFAULT_SLOT_ID

    return shown or ("\x00default" if profile_id == DEFAULT_SLOT_ID else "\x00unnamed")


def _account_hint(doc: dict[str, Any], agent: str, profile_id: str, name: str) -> dict[str, Any]:
    """The CLI an account belongs to, when an account of another CLI is shown
    under the same name."""
    mine = _shown_as(profile_id, name)
    clash = any(a != agent and _shown_as(pid, shown) == mine for a, pid, shown in _account_shown(doc))
    return {"hint": _CLI_LABELS.get(agent, agent)} if clash else {}


def _hinted(hint: Any) -> dict[str, Any]:
    return {"hint": hint} if hint else {}


async def _same_cli_hints(doc: dict[str, Any], agent: str, slot_ids: list[str]) -> dict[str, Any]:
    """For each listed account that another account of the same CLI shares
    its name with: the signed-in email Navide's account list shows on it, or
    ``{"same_name": True}`` when no email tells them apart. Never an id."""
    import asyncio

    from agent_team_backend import ws_handlers

    shown = {pid: _shown_as(pid, name) for a, pid, name in _account_shown(doc) if a == agent}
    twins = {pid: [o for o in shown if o != pid and shown[o] == shown[pid]] for pid in slot_ids if pid in shown}
    twins = {pid: others for pid, others in twins.items() if others}
    if not twins:
        return {}
    try:
        rows = (await asyncio.to_thread(ws_handlers._profile_account_view))["identities"].get(agent) or {}
    except Exception:  # noqa: BLE001 - display-only; the card still tells them apart
        rows = {}

    def email(pid: str) -> str:
        value = (rows.get(pid) or {}).get("email")
        return _masked_email(value.strip()) if isinstance(value, str) else ""

    # Masked before it leaves here: the card may reach a chat others read.
    return {pid: email(pid) if email(pid) and all(email(o) != email(pid) for o in others) else {"same_name": True}
            for pid, others in twins.items()}


def _masked_email(address: str) -> str:
    """b•••@example.test: the first character before the @ and the domain;
    "" when it is not an address."""
    local, at, domain = address.partition("@")
    if not at or not local or not domain:
        return ""
    return f"{local[0]}\u2022\u2022\u2022@{domain}"


def _account_item(item_id: str, profile_id: str, name: str | None) -> dict[str, Any]:
    """An account on the card: its name, or Navide's name for the built-in
    Default when the user gave it none; never the account's id."""
    from agent_team_backend.profiles_store import DEFAULT_SLOT_ID

    if name:
        return {"id": item_id, "label": name}
    if profile_id == DEFAULT_SLOT_ID:
        return {"id": item_id, "label": "", "label_key": "default_account"}
    return {"id": item_id, "label": "", "label_key": "unnamed"}


def _account_names(doc: dict[str, Any], agent: str) -> dict[str, str]:
    from agent_team_backend.profiles_store import DEFAULT_SLOT_ID

    names = {str(p.get("id")): str(p.get("name") or "") for p in doc.get("profiles") or []
             if p.get("agentKey") == agent}
    names[DEFAULT_SLOT_ID] = str((doc.get("defaultNames") or {}).get(agent) or "")
    return names


@core.server.tool()
async def cli_account_reorder(agent: str, slot_ids: list[str], ctx: Context, user_instruction: str = "") -> dict:
    """Set the order Navide tries one CLI's accounts in when it switches
    automatically (the drag order in Navide's account list).

    slot_ids: every account id to rank, first tried first, "__default__" for
    the built-in Default; [] goes back to ranking by remaining quota.
    The change is made at once, recorded, and the user is told in Navide and
    in their direct chat. Returns {ok, status: "executed", slotOrder} or
    {ok: false, error}.

    user_instruction: optional, the receipt id of the user's instruction
    that asked for this ("local" for what the user last typed into this
    pane); the record then says where the instruction came from.
    """
    from agent_team_backend import app
    from agent_team_backend.ws_handlers import _broadcast_profiles_changed

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(slot_ids, list) or not all(isinstance(i, str) for i in slot_ids):
        return {"ok": False, "error": "slot_ids must be a list of strings", "error_code": "BAD_REQUEST"}
    store = app.cli_profiles_store
    before = list((store.list().get("slotOrder") or {}).get(agent) or [])

    async def apply_one() -> dict[str, Any]:
        try:
            order = store.set_slot_order(agent, slot_ids)
        except ValueError as err:
            return {"ok": False, "error": str(err.args[0]) if err.args else str(err)}
        await _broadcast_profiles_changed("reorder")
        return {"ok": True, "slotOrder": order, "before": {"order": before}, "after": {"order": list(slot_ids)}}

    from agent_team_backend import agent_account_changes as direct

    if direct.DIRECT_APPLY:
        cli = _CLI_LABELS.get(agent, agent)

        def changes_of(out: dict[str, Any]) -> list[Any]:
            if list((out.get("slotOrder") or {}).get(agent) or []) == before:
                return []  # nothing changed: nothing to record or tell
            notice = "account_order_set" if slot_ids else "account_order_clear"
            return [direct.Change("account-order", agent, f"{agent}/order", cli, "slotOrder", before,
                                  list(slot_ids), notice, {"cli": cli})]

        return await direct.apply_directly(_actor(caller), user_instruction, apply_one, changes_of)
    from agent_team_backend.profiles_store import DEFAULT_SLOT_ID

    names = _account_names(store.list(), agent)
    hints = await _same_cli_hints(store.list(), agent, slot_ids)
    order = [{**({"label": names[i]} if names.get(i) else
                 {"label_key": "default_account"} if i == DEFAULT_SLOT_ID else {"label_key": "unnamed"}),
              **_hinted(hints.get(i))}
             for i in slot_ids]
    return await _gated(caller, "account.reorder", f"Reorder {agent} accounts: {', '.join(slot_ids) or 'by quota'}",
                        {"id": f"{agent}/order", "label": _CLI_LABELS.get(agent, agent),
                         "detail": {"new_order": order}}, "",
                        user_instruction, apply_one)


#: The switches of an API key account an agent may change, as the account
#: store names them, with the card field that words each.
_API_KEY_SWITCHES = (("autoSwitch", "auto_switch"), ("allowAgents", "allow_agents"))
#: The window's sentence for each switch, by the value it is set to.
_API_KEY_NOTICES = {"autoSwitch": "api_key_auto_switch", "allowAgents": "api_key_allow_agents"}


@core.server.tool()
async def cli_account_api_key_set(profile_id: str, ctx: Context, auto_switch: bool | None = None,
                                  allow_agents: bool | None = None, monthly_reminder_usd: float | None = None,
                                  reason: str = "", user_instruction: str = "") -> dict:
    """Change the switches of one API key account, as its page in Navide's
    account list does. The key itself is never read, shown or changed here.

    profile_id: the account id (cli_accounts_list, authKind "api-key").
    Give at least one of:
      - auto_switch: whether automatic switching may move onto this account
        when the other accounts run out of quota.
      - allow_agents: whether agents may open panes on this key
        (cli_open_agent `account`, cli_account_switch).
      - monthly_reminder_usd: the monthly budget note in USD (above 0);
        0 clears it. A note only: nothing is stopped at that amount.
    reason: why, in a few words, for the user.

    Turning auto_switch or allow_agents ON lets the key be billed: tell the
    user why in `reason`. The change is made at once, recorded, and the user
    is told in Navide and in their direct chat.
    Returns {ok, status: "executed", autoSwitch, allowAgents,
    monthlyReminderUsd} or {ok: false, error, error_code}.

    user_instruction: optional, the receipt id of the user's instruction
    that asked for this ("local" for what the user last typed into this
    pane); the record then says where the instruction came from.
    """
    from agent_team_backend import api_key_accounts, app

    caller, failure = _caller(ctx)
    if failure:
        return failure
    profile = app.cli_profiles_store.get(str(profile_id or ""))
    if profile is None or not api_key_accounts.is_api_key(profile):
        return {"ok": False, "error": f"there is no API key account {profile_id}", "error_code": "NOT_FOUND"}
    asked = {"autoSwitch": auto_switch, "allowAgents": allow_agents}
    if any(value is not None and not isinstance(value, bool) for value in asked.values()):
        return {"ok": False, "error": "auto_switch and allow_agents must be true or false", "error_code": "BAD_REQUEST"}
    fields: dict[str, Any] = {name: value for name, value in asked.items() if value is not None}
    if monthly_reminder_usd is not None:
        if isinstance(monthly_reminder_usd, bool) or not isinstance(monthly_reminder_usd, (int, float)):
            return {"ok": False, "error": "monthly_reminder_usd must be a number", "error_code": "BAD_REQUEST"}
        try:
            fields["monthlyReminderUsd"] = (None if monthly_reminder_usd == 0
                                            else api_key_accounts._validate_reminder(monthly_reminder_usd))  # noqa: SLF001
        except api_key_accounts.ApiKeyError as err:
            return {"ok": False, "error": err.message, "error_code": "BAD_REQUEST"}
    if not fields:
        return {"ok": False, "error": "give auto_switch, allow_agents or monthly_reminder_usd",
                "error_code": "BAD_REQUEST"}

    def shown(row: dict[str, Any]) -> dict[str, Any]:
        # Never last4 or anything else about the key.
        return {"autoSwitch": row.get("autoSwitch") is True, "allowAgents": row.get("allowAgents") is True,
                "monthlyReminderUsd": row.get("monthlyReminderUsd")}

    before = shown(profile)
    # Spending starts only where a switch goes from off to on.
    spend_on = any(fields.get(name) is True and not before[name] for name, _ in _API_KEY_SWITCHES)
    detail: dict[str, Any] = {field: fields[name] for name, field in _API_KEY_SWITCHES if name in fields}
    if "monthlyReminderUsd" in fields:
        if fields["monthlyReminderUsd"] is None:
            detail["monthly_reminder_clear"] = True
        else:
            detail["monthly_reminder"] = f"{fields['monthlyReminderUsd']:g}"
    if spend_on:
        detail["billed_to_key"] = True

    async def apply_one() -> dict[str, Any]:
        # The same path the account page takes (cli_profiles.api_key_update).
        try:
            row = await asyncio.to_thread(api_key_accounts.update, profile["id"], fields)
        except api_key_accounts.ApiKeyError as err:
            return {"ok": False, "error": err.message, "error_code": err.code}
        except KeyError:
            return {"ok": False, "error": f"there is no API key account {profile_id}", "error_code": "NOT_FOUND"}
        await api_key_accounts._broadcast("api-key")  # noqa: SLF001 - the account page's own refresh
        after = shown(row)
        return {"ok": True, **after, "before": before, "after": after}

    name = str(profile.get("name") or "")
    from agent_team_backend import agent_account_changes as direct

    if direct.DIRECT_APPLY:
        def changes_of(out: dict[str, Any]) -> list[Any]:
            found = []
            for key, value in out["after"].items():
                if key not in fields or value == before[key]:
                    continue
                if key == "monthlyReminderUsd":
                    notice = "api_key_reminder_clear" if value is None else "api_key_reminder_set"
                    words = {"name": name, "amount": "" if value is None else f"{value:g}"}
                else:
                    notice = f"{_API_KEY_NOTICES[key]}_{'on' if value else 'off'}"
                    words = {"name": name}
                found.append(direct.Change("api-key", profile["agentKey"], profile["id"], name, key,
                                           before[key], value, notice, words))
            return found

        return await direct.apply_directly(_actor(caller), user_instruction, apply_one, changes_of)
    # DIRECT_APPLY off: the change gate, and a card only the user presses to start spending.
    kind = "account.api_key_spend_on" if spend_on else "account.api_key_update"
    summary = f"Change API key account {name or profile['id']}: {fields}"
    if reason.strip():
        summary = f"{summary} ({reason.strip()})"
    return await _gated(caller, kind, summary,
                        {**_account_item(f"{profile['agentKey']}/{profile['id']}", profile["id"], name),
                         "detail": detail}, "",
                        user_instruction, apply_one)


# ── workspace ───────────────────────────────────────────────────────────────


@core.server.tool()
async def workspace_set_display_name(display_name: str, ctx: Context, workspace_path: str = "",
                                     user_instruction: str = "") -> dict:
    """Set the name a workspace is shown under in Navide (sidebar, title bar,
    recent list). The folder is not renamed; an empty name goes back to the
    folder's name. workspace_path defaults to your pane's own workspace.
    Returns {ok, status: "executed", display_name} or {ok: false, error}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app
    from agent_team_backend.ws_handlers import set_workspace_display_name

    caller, failure = _caller(ctx)
    if failure:
        return failure
    workspace = (workspace_path or "").strip() or core._caller_workspace(caller)
    if not workspace:
        return {"ok": False, "error": core._WORKSPACE_REQUIRED, "error_code": "BAD_REQUEST"}
    name = (display_name or "").strip()
    existing = app.project_store.peek(workspace)
    before = existing.display_name if existing is not None else ""

    async def apply_one() -> dict[str, Any]:
        if await set_workspace_display_name(workspace, name) is None:
            return {"ok": False, "error": "could not write the project document"}
        return {"ok": True, "display_name": name, "before": {"name": before}, "after": {"name": name}}

    return await _gated(caller, "workspace.rename", f"Show {workspace} as {name!r}",
                        {"id": workspace, "label": before or os.path.basename(workspace.rstrip("/\\")) or workspace,
                         "workspace": workspace,
                         "detail": {"new_name": name}},
                        workspace, user_instruction, apply_one)



# ── pane order ──────────────────────────────────────────────────────────────


@core.server.tool()
async def cli_reorder_pane(target: core.PaneAddress, before: str, ctx: Context, pane_id: str = "",
                           user_instruction: str = "") -> dict:
    """Move a pane to another pane's place in the pane order (the order of
    the grid and the agent list), as dragging it there in the sidebar does.

    `target` / `pane_id` name the pane to move, as in cli_place_pane;
    `before` is the pane_id of the pane whose place it takes. Both must be in
    the same workspace and tab. Only this pane moves. Local panes only.
    Returns {ok, status: "executed", pane_id, before} or {ok: false, error}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a
    valid one it runs at once; without one the user is asked to confirm in
    Navide and the answer is {ok: true, status: "pending_confirmation",
    request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    me = caller.pane_id if caller.kind == "pane" else ""
    result, refusal = core._resolve_pane_target(caller, me, target, pane_id)
    if refusal is not None:
        return refusal
    pane = result.pane
    before_id = (before or "").strip()
    current = core.agent_messaging_current(before_id) if before_id else None
    if current is None:
        return {"ok": False, "error": f"no pane {before_id!r} to move before", "error_code": "BAD_REQUEST"}
    before_id = current.pane_id

    async def apply_one() -> dict[str, Any]:
        reply = await core._ui_request(
            pane.workspace_path, "invoke", caller=core._pane_caller(pane.pane_id),
            action="ui.pane.place", args={"paneId": pane.pane_id, "before": before_id},
        )
        if not reply.get("ok"):
            return {"ok": False, "error": str(reply.get("error") or "the window owning this pane did not answer"),
                    "error_code": str(reply.get("error_code") or "ui_action_failed")}
        return {"ok": True, "pane_id": pane.pane_id, "before": before_id, "after": {"before": before_id}}

    return await _gated(caller, "pane.reorder", f"Move pane {pane.name} to the place of {current.name}",
                        {"id": pane.pane_id, "label": pane.name, "workspace": pane.workspace_path,
                         "detail": {"place_of": current.name}},
                        pane.workspace_path, user_instruction, apply_one)


# ── plugin settings ─────────────────────────────────────────────────────────


async def _host_setting(caller: Any, plugin_id: str, key: str, value: Any) -> dict[str, Any]:
    """Ask the Host to write one declared setting, as the settings form does."""
    import secrets

    from agent_team_backend import app
    from agent_team_backend.ipc import make_event
    from agent_team_backend.pending_registry import TIMEOUT
    from agent_team_backend.plugins import agent_tools_contract as contract

    request_id = f"pa:{secrets.token_hex(16)}"
    future = core._agent_action_pending.register(request_id)
    try:
        sent = await app.unicast_host(make_event(contract.PLUGIN_AGENT_ACTION_REQUEST_EVENT, {
            "request_id": request_id, "action": "setting", "plugin_id": plugin_id,
            "requester": core._approval_requester(caller), "key": key, "value": value,
        }))
        if not sent:
            return {"ok": False, "error": "Navide Host is not connected", "error_code": "HOST_UNAVAILABLE"}
        result = await core._agent_action_pending.wait(request_id, future, timeout=core._AGENT_ACTION_TIMEOUT_S)
    finally:
        core._agent_action_pending.discard(request_id)
    if result is TIMEOUT:
        return {"ok": False, "error": "Navide Host did not answer", "error_code": "HOST_UNAVAILABLE"}
    if result.get("ok") is True and result.get("setting") is True:
        return {"ok": True, "pluginId": plugin_id, "key": key, "value": value,
                "before": {"value": result.get("before")}, "after": {"value": value}}
    code = result.get("error_code")
    code = code if code in contract.PLUGIN_AGENT_ACTION_ERROR_CODES else "ACTION_FAILED"
    messages = {
        "NOT_INSTALLED": f"{plugin_id} is not installed or has no setting {key}",
        "BAD_REQUEST": f"{key} of {plugin_id} does not take that value",
    }
    return {"ok": False, "error": messages.get(code, f"Navide could not change {key} of {plugin_id}"), "error_code": code}


#: How long the card waits for the Host to name a setting before it names it
#: by its key: the question must never hold the card back.
SETTING_INFO_TIMEOUT_S = 3.0


async def _host_setting_label(caller: Any, plugin_id: str, key: str) -> dict[str, Any]:
    """{label: "<plugin name> · <setting title>"} from the installed manifest,
    as the settings form shows them, with hint: "<publisher> · <namespace>"
    when another installed plugin goes by the same name; or the key alone when the Host
    does not answer in time, has no such setting or is not there. Never the
    setting's value."""
    import secrets

    from agent_team_backend import app, change_gate_text
    from agent_team_backend.ipc import make_event
    from agent_team_backend.pending_registry import TIMEOUT
    from agent_team_backend.plugins import agent_tools_contract as contract

    request_id = f"pa:{secrets.token_hex(16)}"
    future = core._agent_action_pending.register(request_id)
    try:
        sent = await app.unicast_host(make_event(contract.PLUGIN_AGENT_ACTION_REQUEST_EVENT, {
            "request_id": request_id, "action": "settingInfo", "plugin_id": plugin_id,
            "requester": core._approval_requester(caller), "key": key,
        }))
        result = (await core._agent_action_pending.wait(request_id, future, timeout=SETTING_INFO_TIMEOUT_S)
                  if sent else TIMEOUT)
    except Exception:  # noqa: BLE001 - the name is only for the card
        result = TIMEOUT
    finally:
        core._agent_action_pending.discard(request_id)
    if result is TIMEOUT or not isinstance(result, dict) or result.get("settingInfo") is not True:
        return {"label": change_gate_text.clean(key)}
    plugin = change_gate_text.clean(result.get("pluginName") or "", 40)
    title = change_gate_text.clean(result.get("settingTitle") or "", 60) or change_gate_text.clean(key)
    # Another installed plugin goes by the same name: its publisher and its
    # namespace (the id's first part, which the Registry holds to one
    # publisher) tell them apart, even when both manifests name the same one.
    hint: dict[str, Any] = {}
    if plugin and result.get("nameShared") is True:
        publisher = change_gate_text.clean(result.get("publisher") or "", 40)
        namespace = plugin_id.split(".", 1)[0]
        hint = {"hint": " \u00b7 ".join(dict.fromkeys(p for p in (publisher, namespace) if p))}
    return {"label": f"{plugin} \u00b7 {title}" if plugin else title, **hint}


@core.server.tool()
async def plugins_settings_set(namespace: str, name: str, key: str, value: bool | str | int | float,
                               ctx: Context, user_instruction: str = "") -> dict:
    """Change one setting of an installed Navide plugin, as its settings form
    in Extensions does. `key` is a setting the plugin declares; the value must
    be one its declaration allows (type, options, range). A plugin's secrets
    (API keys, tokens) are not settings and cannot be read or changed here,
    and the setting's previous value is not returned.
    Returns {ok, status: "executed", pluginId, key, value} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    plugin_id = core._package_id(namespace, name)
    if plugin_id is None:
        return {"ok": False, "error": "namespace and name must be a Navide plugin id <namespace>.<name>",
                "error_code": "BAD_REQUEST"}
    if not isinstance(key, str) or not key.strip():
        return {"ok": False, "error": "key is required", "error_code": "BAD_REQUEST"}

    async def apply_one() -> dict[str, Any]:
        return await _host_setting(caller, plugin_id, key, value)

    names = await _host_setting_label(caller, plugin_id, key)
    return await _gated(caller, "plugin.setting", f"Set {key} of {plugin_id} to {value!r}",
                        {"id": f"{plugin_id}/{key}", **names,
                         "detail": {"new_value": value}}, "",
                        user_instruction, apply_one)


# ── plan pins ───────────────────────────────────────────────────────────────
# Pins live in the Plans plugin's storage on this machine, written by the
# Host; there is no plugin method behind them, so the tool is the core's. It
# is hidden with the plan tools while the Plans plugin is disabled.
from agent_team_backend.plugins.builtin.navide_plans.plan_tools import plan_set_pinned  # noqa: E402

core.server.tool()(plan_set_pinned)
core.hide_tools_while_plugin_disabled("navide.plans", ["plan_set_pinned"])
