"""Task routing: pick the CLI, model and account for a task category.

The user keeps a table of task categories ("analyse images", "write code"),
each with one to three ordered picks (CLI, model, optional effort and
account). A commander that opens a pane names the category; this module
answers which pick to use and why.

Three layers, each later one overriding the earlier:

  1. global  — the table in the app settings (ui_settings key
     ``taskRouting``);
  2. project — a workspace's own rows (``<ws>/.agent-team/navide.db`` kv
     ``task_routing``), replacing the global row of the same name;
  3. command — what the request itself names (agent / model / effort /
     account). A named agent is used as given, without consulting the table;
     a named model, effort or account without an agent overrides that field
     of every table pick.

Picks are tried in order; the first one that is signed in, has quota left
and — for an API key account — has "allow agents" switched on wins. Nothing
outside the table is ever substituted: when every pick fails the answer is a
refusal listing each pick and its reason.

The table is stored outside ``settings_registry``: the registry holds scalar
settings only (int / bool / enum / limit).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

GLOBAL_SETTING_KEY = "taskRouting"
PROJECT_KV_KEY = "task_routing"

MAX_CATEGORIES = 100
MAX_PICKS = 3
MAX_NAME_LEN = 64
MAX_HINT_LEN = 500
MAX_FIELD_LEN = 200

PICK_FIELDS = ("cli", "model", "effort", "account")
COMMAND_FIELDS = ("agent", "model", "effort", "account")

# Accounts named by keyword rather than profile id: the CLI's live account.
_LIVE_ACCOUNT_WORDS = ("", "active", "inherit")

# A probe answers None when a pick is usable, or the reason it is not.
Probe = Callable[[str, str], Awaitable[str | None]]


class RoutingTableError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# ── table shape ──────────────────────────────────────────────────────────


def _text(value: Any, limit: int) -> str | None:
    if value is None:
        return ""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if len(value) <= limit else None


def _pick(raw: Any, where: str) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise RoutingTableError("invalid-pick", f"{where}: a pick must be an object.")
    out: dict[str, str] = {}
    for field in PICK_FIELDS:
        value = _text(raw.get(field), MAX_FIELD_LEN)
        if value is None:
            raise RoutingTableError("invalid-pick", f"{where}: {field} must be text of at most {MAX_FIELD_LEN} characters.")
        if value:
            out[field] = value
    if not out.get("cli"):
        raise RoutingTableError("invalid-pick", f"{where}: choose a CLI.")
    return out


def normalize_table(raw: Any) -> dict[str, Any]:
    """Validate a table and return its canonical form.

    Raises ``RoutingTableError`` on the first problem. ``None`` is an empty
    table."""
    if raw is None:
        return {"categories": []}
    if not isinstance(raw, Mapping) or not isinstance(raw.get("categories", []), list):
        raise RoutingTableError("invalid-table", "The table must be an object with a categories list.")
    rows = raw.get("categories", [])
    if len(rows) > MAX_CATEGORIES:
        raise RoutingTableError("too-many-categories", f"At most {MAX_CATEGORIES} categories.")
    seen: set[str] = set()
    categories: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        where = f"category {index}"
        if not isinstance(row, Mapping):
            raise RoutingTableError("invalid-category", f"{where}: a category must be an object.")
        name = _text(row.get("name"), MAX_NAME_LEN)
        if not name:
            raise RoutingTableError("invalid-name", f"{where}: give the category a name of at most {MAX_NAME_LEN} characters.")
        if _key(name) in seen:
            raise RoutingTableError("duplicate-name", f"{where}: the name {name!r} is already used.")
        seen.add(_key(name))
        hint = _text(row.get("hint"), MAX_HINT_LEN)
        if hint is None:
            raise RoutingTableError("invalid-hint", f"{where}: the description must be text of at most {MAX_HINT_LEN} characters.")
        picks = row.get("picks")
        if not isinstance(picks, list) or not 1 <= len(picks) <= MAX_PICKS:
            raise RoutingTableError("invalid-picks", f"{where}: list 1 to {MAX_PICKS} picks.")
        categories.append({
            "name": name,
            "hint": hint,
            "picks": [_pick(p, f"{where}, pick {i}") for i, p in enumerate(picks, start=1)],
        })
    return {"categories": categories}


def _lenient(raw: Any) -> dict[str, Any]:
    """A stored table as read back: one that no longer validates reads as
    empty rather than half-applied."""
    try:
        return normalize_table(raw)
    except RoutingTableError:
        return {"categories": []}


def _key(name: str) -> str:
    return name.strip().casefold()


def categories(global_table: Any, project_table: Any = None) -> list[dict[str, Any]]:
    """The merged table a commander chooses from: every global category, each
    replaced by a project row of the same name, then the project's own new
    rows. Each row carries ``layer`` ("global" or "project")."""
    project_rows = {_key(c["name"]): c for c in _lenient(project_table)["categories"]}
    merged: list[dict[str, Any]] = []
    for row in _lenient(global_table)["categories"]:
        override = project_rows.pop(_key(row["name"]), None)
        merged.append({**(override or row), "layer": "project" if override else "global"})
    merged.extend({**row, "layer": "project"} for row in project_rows.values())
    return merged


# ── resolution ───────────────────────────────────────────────────────────


def _command(command: Mapping[str, Any] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for field in COMMAND_FIELDS:
        value = (command or {}).get(field)
        if isinstance(value, str) and value.strip():
            out[field] = value.strip()
    return out


def _as_open_args(pick: Mapping[str, str]) -> dict[str, str]:
    """A pick in cli_open_agent's parameter names."""
    return {
        "agent": pick.get("cli", ""),
        "model": pick.get("model", ""),
        "effort": pick.get("effort", ""),
        "account": pick.get("account", ""),
    }


async def resolve(
    category: str,
    *,
    global_table: Any,
    project_table: Any = None,
    command: Mapping[str, Any] | None = None,
    probe: Probe,
) -> dict[str, Any]:
    """Choose the pick for ``category``.

    Answers ``{ok: True, matched, category, layer, rank, pick, skipped,
    overridden}`` where ``pick`` uses cli_open_agent's names (agent, model,
    effort, account), ``layer`` is "command" / "project" / "global" / None,
    ``rank`` is the 1-based position of the pick in its row (None when the
    table was not used), ``skipped`` lists each pick passed over with its
    ``reason``, and ``overridden`` the fields the command replaced.

    No category, or one in neither table: ``matched`` False and ``pick`` is
    only what the command named, so the caller does what it does today.

    Every pick unusable: ``{ok: False, error_code: "no-usable-pick", error,
    category, layer, skipped}``."""
    cmd = _command(command)
    row = None
    if category and category.strip():
        wanted = _key(category)
        row = next((c for c in categories(global_table, project_table) if _key(c["name"]) == wanted), None)

    if row is None or "agent" in cmd:
        pick = {"agent": cmd.get("agent", ""), "model": "", "effort": "", "account": ""}
        if row is not None:
            # The command chose the CLI; a table pick for the same CLI still
            # supplies whatever the command left out.
            same = next((p for p in row["picks"] if p["cli"] == cmd["agent"]), None)
            if same is not None:
                pick = _as_open_args(same)
        pick.update({k: v for k, v in cmd.items() if k != "agent"})
        return {
            "ok": True,
            "matched": row is not None,
            "category": row["name"] if row else (category or "").strip(),
            "layer": "command" if cmd else None,
            "rank": None,
            "pick": pick,
            "skipped": [],
            "overridden": sorted(cmd),
        }

    overrides = {k: v for k, v in cmd.items() if k != "agent"}
    skipped: list[dict[str, Any]] = []
    for rank, raw_pick in enumerate(row["picks"], start=1):
        pick = {**_as_open_args(raw_pick), **overrides}
        reason = await probe(pick["agent"], pick["account"])
        if reason is None:
            return {
                "ok": True,
                "matched": True,
                "category": row["name"],
                "layer": row["layer"],
                "rank": rank,
                "pick": pick,
                "skipped": skipped,
                "overridden": sorted(overrides),
            }
        skipped.append({"rank": rank, **pick, "reason": reason})
    return {
        "ok": False,
        "error_code": "no-usable-pick",
        "error": f"No pick for {row['name']!r} is usable right now: "
        + "; ".join(f"{s['rank']}. {s['agent']} ({s['reason']})" for s in skipped),
        "category": row["name"],
        "layer": row["layer"],
        "skipped": skipped,
    }


# ── availability ─────────────────────────────────────────────────────────


def make_probe(
    *,
    profiles: Callable[[], Mapping[str, Any]],
    login_state: Callable[[str, str, Mapping[str, Any] | None], str],
    snapshot: Callable[[str, str, bool], Mapping[str, Any] | None],
    supported_agents: tuple[str, ...] | frozenset[str],
    now: Callable[[], float] = time.time,
) -> Probe:
    """A probe over injected readers.

    ``profiles()`` is ``cli_profiles_store.list()``; ``login_state(agent,
    slot, profile)`` returns "ok" or a reason and may block (it runs in a
    thread); ``snapshot(agent, slot, is_live)`` returns that account's usage
    snapshot or None. CLIs without account slots are judged on quota only."""
    from .profiles_store import DEFAULT_SLOT_ID
    from .quota_failover import snapshot_exhausted

    async def probe(agent: str, account: str) -> str | None:
        if not agent:
            return "no-cli"
        doc = profiles()
        live = str((doc.get("defaults") or {}).get(agent) or DEFAULT_SLOT_ID)
        slot = live if account in _LIVE_ACCOUNT_WORDS else account
        profile = None
        if slot != DEFAULT_SLOT_ID:
            profile = next((p for p in doc.get("profiles") or [] if p.get("id") == slot), None)
            if profile is None:
                return "unknown-account"
            if profile.get("agentKey") != agent:
                return "account-of-another-cli"
        from .api_key_accounts import agents_may_use, is_api_key

        if is_api_key(profile) and not agents_may_use(profile):
            return "agents-not-allowed"
        if account in _LIVE_ACCOUNT_WORDS and agent != "codex":
            # A pane opened without an account starts on the key the user
            # chose for new panes, when there is one. A codex pane does not
            # when the key is closed to agents: it opens on the live account.
            chosen = str((doc.get("paneDefaults") or {}).get(agent) or "")
            pane_default = next((p for p in doc.get("profiles") or [] if p.get("id") == chosen), None)
            if is_api_key(pane_default) and not agents_may_use(pane_default):
                return "agents-not-allowed"
        if agent in supported_agents or is_api_key(profile):
            state = await asyncio.to_thread(login_state, agent, slot, profile)
            if state != "ok":
                return state
        if snapshot_exhausted(snapshot(agent, slot, slot == live), now()):
            return "no-quota"
        return None

    return probe


def _app_login_state(agent: str, slot: str, profile: Mapping[str, Any] | None) -> str:
    from .api_key_accounts import is_api_key
    from .quota_failover import QuotaFailoverService

    if is_api_key(profile):
        # Failover's "auto switch" opt-in is a different switch from "allow
        # agents"; only the key's presence matters here. Only codex keeps its
        # key in the account's credential slot; every other CLI's key is an
        # app secret, which the slot read would call signed out.
        from .api_key_accounts import key_present

        return "ok" if key_present(profile) else "signed-out"
    return QuotaFailoverService._login_state(agent, slot)


def _app_snapshot(agent: str, slot: str, is_live: bool) -> Mapping[str, Any] | None:
    from .usage_service import service

    snap = service.account_snapshots.get(agent, {}).get(slot)
    if snap is None and is_live:
        snap = service.snapshots.get(agent)
    return snap


def app_probe() -> Probe:
    """The probe over the running app's accounts, sign-in state and usage."""
    from . import app
    from .profiles_store import SUPPORTED_AGENT_KEYS

    return make_probe(
        profiles=app.cli_profiles_store.list,
        login_state=_app_login_state,
        snapshot=_app_snapshot,
        supported_agents=tuple(SUPPORTED_AGENT_KEYS),
    )


# ── guidance for commanders ──────────────────────────────────────────────

GUIDANCE = (
    "Before opening a pane for a task, decide which of these categories it belongs to and pass it as "
    "cli_open_agent's `category`: Navide opens the pane on that category's first usable pick. When the "
    "kind of work changes partway, open a new pane with the new category the same way, hand it that "
    "part, and have it report back to the pane that asked. A CLI, model or account named in the request "
    "itself overrides the table: pass it along with the category."
)


def guidance(workspace_path: str) -> dict[str, Any] | None:
    """The task routing table as a commander reads it — ``{rule, categories:
    [{name, hint, layer, picks}]}`` — or None when no table is set, so an
    answer that carries it reads exactly as before for a user without one.
    Blocking (database reads)."""
    rows = categories(read_global(), read_project(workspace_path))
    return {"rule": GUIDANCE, "categories": rows} if rows else None


def guidance_text(workspace_path: str) -> str:
    """``guidance`` as kickoff lines; empty when no table is set."""
    doc = guidance(workspace_path)
    if doc is None:
        return ""
    lines = ["Task routing:", doc["rule"]]
    for row in doc["categories"]:
        picks = " → ".join(
            " ".join(filter(None, (p["cli"], p.get("model", ""), f"account {p['account']}" if p.get("account") else "")))
            for p in row["picks"]
        )
        lines.append(f"- {row['name']}" + (f" ({row['hint']})" if row["hint"] else "") + f": {picks}")
    return "\n".join(lines)


# ── storage ──────────────────────────────────────────────────────────────


def read_global() -> dict[str, Any]:
    from . import app

    return _lenient(app.ui_settings_store.get().get(GLOBAL_SETTING_KEY))


def save_global(raw: Any) -> dict[str, Any]:
    """Validate and store the global table; an empty table removes the key."""
    from . import app

    table = normalize_table(raw)
    app.ui_settings_store.set({GLOBAL_SETTING_KEY: table if table["categories"] else None})
    return table


def read_project(workspace_path: str) -> dict[str, Any]:
    from . import app

    db = app.workspace_databases.peek(workspace_path) if workspace_path else None
    return _lenient(db.kv_get(PROJECT_KV_KEY) if db is not None else None)


def save_project(workspace_path: str, raw: Any) -> dict[str, Any]:
    """Validate and store a workspace's own rows."""
    from . import app

    table = normalize_table(raw)
    db = app.workspace_databases.get(workspace_path) if workspace_path else None
    if db is None:
        raise RoutingTableError("no-workspace", "This project has no Navide data folder.")
    db.kv_set(PROJECT_KV_KEY, table, now=int(time.time()))
    return table


async def resolve_for_workspace(
    category: str, workspace_path: str = "", command: Mapping[str, Any] | None = None,
    *, inherited: Callable[[str], Awaitable[str | Mapping[str, Any]]] | None = None,
) -> dict[str, Any]:
    """``resolve`` over the stored tables and the running app's state.

    ``inherited(agent)`` names the account a pick with no account of its own
    will actually open on (the caller's, for cli_open_agent; "" = the live
    one), so that is the account checked; a refusal (``{error_code, ...}``)
    in its place makes that pick unusable for that reason."""
    probe = app_probe()
    if inherited is not None:
        live_probe = probe

        async def probe(agent: str, account: str) -> str | None:
            if account in ("", "inherit"):
                chosen = await inherited(agent)
                if isinstance(chosen, Mapping):
                    return str(chosen.get("error_code") or "refused")
                account = chosen
            return await live_probe(agent, account)

    global_table = await asyncio.to_thread(read_global)
    project_table = await asyncio.to_thread(read_project, workspace_path)
    return await resolve(
        category,
        global_table=global_table,
        project_table=project_table,
        command=command,
        probe=probe,
    )
