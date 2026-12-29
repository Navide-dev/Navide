"""cli_open_agent's `account`: which account the new pane runs on.

Plan mcp-pane-cli-usage_213031 P3. This adds no way of choosing an account.
It hands the request to the one that already exists: a spawn with an explicit
pin (``metadata.profile_id``), which the UI's 📌 pin, "switch only this pane"
and restores use. For claude, the backend's _account_dir_for_spawn runs such
a pane in that account's own folder (CLAUDE_CONFIG_DIR) once the account has
signed in there. Nothing here switches the live credential, writes
paneDefaults, or touches any other pane.

  - "" / "inherit" (the default): the account the calling pane runs on. Only a
    pane in an account's own folder runs on anything but the live login, so
    only then is a pin passed on; every other case opens the pane exactly as
    "active" does.
  - "active": no pin, the vendor's live login, as before this parameter.
  - an account id: that account's folder, refused when it cannot run there.

``resolve`` is blocking (the account store is a file, and the folder sign-in
check is a Keychain presence check on macOS): call it off the loop.
"""

from __future__ import annotations

from typing import Any

INHERIT = "inherit"
ACTIVE = "active"
#: The built-in Default row's id (cli_profiles' DEFAULT_SLOT_ID).
DEFAULT_ACCOUNT_ID = "__default__"
#: The only vendor with account folders (ws_handlers._account_dir_for_spawn).
FOLDER_AGENT = "claude"


class Resolved:
    """What to send and what to report: ``pin`` is the explicit profile id for
    the spawn ("" = none, the old payload), ``mode`` what was asked for."""

    def __init__(self, mode: str, pin: str = "", advisory: str = "", api_key: bool = False) -> None:
        self.mode = mode
        self.pin = pin
        self.advisory = advisory
        # The pin is an API key account: the pane runs on that key alone.
        self.api_key = api_key


def _refusal(error_code: str, error: str) -> dict[str, Any]:
    return {"ok": False, "error": f"{error}; no pane was opened", "error_code": error_code}


def _account_dir_of(pane_id: str) -> str:
    """The claude account ``pane_id``'s live terminal is fixed to, or "" when
    it follows the active account (pane_accounts reads both)."""
    from agent_team_backend.mcp_server.pane_accounts import _account_dir_profile

    account, fixed = _account_dir_profile(pane_id)
    return account if fixed else ""


def _signed_in(slot_id: str) -> bool:
    """Whether the account's one login can be used, wherever it lives (its
    own folder, or the real ~/.claude for the account that owns it)."""
    from agent_team_backend import app, claude_switch_dirs

    return claude_switch_dirs.signed_in(app.credential_vault, slot_id)


def resolve(agent_key: str, account: str, caller_pane_id: str, caller_agent_key: str,
            resume_id: str = "") -> Resolved | dict[str, Any]:
    """The pin for a cli_open_agent spawn, or a refusal dict for an account
    that cannot be used. ``caller_pane_id`` is "" for a caller with no pane."""
    resolved = _resolve(agent_key, account, caller_pane_id, caller_agent_key)
    if isinstance(resolved, dict):
        return resolved
    if agent_key == "codex" and resume_id and resolved.pin and not resolved.api_key:
        # Its own home or record can put it on the active account all the same.
        if resolved.pin == DEFAULT_ACCOUNT_ID and _codex_live() == DEFAULT_ACCOUNT_ID:
            return Resolved(resolved.mode)  # as "active": no key is live
        return _refusal("unsupported", (
            "a codex conversation that is gone on with cannot be put on a named login; leave account out"
        ))
    gated = _key_gate(agent_key, resolved, resume_id)
    if resolved.api_key and not isinstance(gated, dict):  # a key was named, and allowed
        return _active_key_refusal(agent_key, resolved.pin, resume_id) or gated
    return gated


def _key_gate(agent_key: str, resolved: Resolved, resume_id: str = "") -> Resolved | dict[str, Any]:
    """Refuse a pane an agent opens on an API key the user has not allowed
    agents to use: the key it is pinned to, or, with no pin, what the spawn
    falls back to: the key the user chose for new panes (paneDefaults), else
    the active account. A login chosen for new panes is no answer: the spawn
    goes by the active account. For a named codex or claude login, only the
    account the pane runs on: one signed out by now runs on another. A codex
    conversation that is gone on with is no new pane: no key is chosen for it.
    Nor is a closed one for a new codex pane: that one is named the active account."""
    from agent_team_backend import api_key_accounts, app, ws_handlers

    doc = app.cli_profiles_store.list()
    chosen, active = (str((doc.get(kind) or {}).get(agent_key) or "") for kind in ("paneDefaults", "defaults"))

    def key(account: str) -> dict[str, Any] | None:
        found = next((p for p in doc.get("profiles") or [] if account and p.get("id") == account), None)
        return found if api_key_accounts.is_api_key(found) else None

    if agent_key == "codex":
        named = resolved.pin or ("" if resume_id else chosen)
        if not resolved.pin and key(named) and not api_key_accounts.agents_may_use(key(named)):
            resolved = Resolved(resolved.mode, pin=active or DEFAULT_ACCOUNT_ID, advisory=resolved.advisory)
            named = resolved.pin
        slot = named if key(named) else _codex_runs_on(resolved.pin, active)
    elif agent_key == "claude" and resolved.pin and not key(resolved.pin):
        slot = ws_handlers._claude_spawn_slot(resolved.pin)[0]
    else:
        slot = resolved.pin or (chosen if key(chosen) else active)
    if not slot:
        return resolved
    profile = key(slot)
    if profile is not None and not api_key_accounts.agents_may_use(profile):
        return {**_refusal("agents-not-allowed", api_key_not_allowed(slot)), "account": str(profile.get("name") or slot)}
    if (
        not resolved.pin
        and agent_key not in ("claude", "codex")
        and slot == chosen
        and api_key_accounts.is_api_key(profile)
        and getattr(api_key_accounts.delivery(agent_key), "per_pane", False)
    ):
        # The backend puts the key chosen for new panes on a pane only when
        # it is named (claude and codex resolve theirs there): name the
        # allowed key, or the pane would run on the login instead.
        return Resolved(resolved.mode, pin=slot, advisory=resolved.advisory, api_key=True)
    return resolved


def _codex_runs_on(pin: str, active: str) -> str:
    """The account a new codex pane runs on that is not given a key by itself:
    the active one, or the login it is pinned to once every account has its
    own home and that login can be started on."""
    from agent_team_backend import account_homes, app

    try:
        if pin and account_homes.config_dir_switch(app.credential_vault, "codex"):
            return account_homes.spawn_slot(
                app.credential_vault, app.cli_profiles_store, "codex", pin, "", record_it=False)[0]
    except Exception:  # noqa: BLE001 - not known: the active one, as before
        app.log.warning("codex: the account of a new pane could not be read", exc_info=True)
    return active


def codex_pin_off_closed_key() -> str:
    """The account to name for a new codex pane nobody pressed for, so that it does
    not start on the key chosen for new panes when agents may not use that one; ""
    when nothing has to be named. Blocking."""
    gated = _key_gate("codex", Resolved(INHERIT))
    return gated.pin if isinstance(gated, Resolved) else ""


def _codex_live() -> str:
    from agent_team_backend import app

    return str((app.cli_profiles_store.list().get("defaults") or {}).get("codex") or DEFAULT_ACCOUNT_ID)


def _codex_login(asked: str, live: str) -> Resolved | dict[str, Any]:
    """A codex login named for a new pane: the active one, or once every account
    has its own folder any other that is signed in there. Always sent as the pin,
    or the pane would start on the key chosen for new panes."""
    from agent_team_backend import account_homes, app

    if asked == live:
        return Resolved(asked, pin=asked)
    if not account_homes.config_dir_switch(app.credential_vault, "codex"):
        return _refusal("unsupported", (
            "codex panes all run on its live login here. Use account \"active\", or cli_account_switch "
            "to change the live login"
        ))
    if not account_homes.signed_in(app.credential_vault, "codex", asked):
        return _refusal("needs-user", (
            f'account "{asked}" is not signed in; sign it in with cli_account_sign_in (the user '
            "completes it), then open the pane"
        ))
    if _codex_runs_on(asked, live) != asked:
        # spawn_slot takes the account that was active until the last switch for a
        # pane that followed it, and moves it along.
        return _refusal("unsupported", (
            f'account "{asked}" was the live login until the last switch, so the pane would open on the '
            "one that is live now; name another account, or change the live login with cli_account_switch"
        ))
    return Resolved(asked, pin=asked)


def _active_key_refusal(agent_key: str, named: str = "", resume_id: str = "") -> dict[str, Any] | None:
    """The refusal for a pane that names an API key account but would run on
    the active one: spawn_slot takes no key as a pin, and a resumed codex pane
    only the key that the home its conversation is in already holds."""
    from agent_team_backend import account_homes, api_key_accounts, app

    active = app.cli_profiles_store.get_default_profile(agent_key)
    if not api_key_accounts.is_api_key(active) or api_key_accounts.agents_may_use(active):
        return None
    if not account_homes.config_dir_switch(app.credential_vault, agent_key):
        homes = app.codex_home_manager  # a sub-agent's id opens the conversation it came from
        if agent_key != "codex" or not resume_id or api_key_accounts.pane_key_for_spawn(agent_key, named, (
                homes.find_session_home(homes.resolve_user_thread_id(resume_id))), resuming=True):
            return None
    return _refusal("agents-not-allowed", ACTIVE_KEY_NOT_ALLOWED)


def key_refusal(agent_key: str, account: str = "") -> dict[str, Any] | None:
    """The refusal of cli_open_agent for a pane an agent opens on ``account``
    ("" = as a new pane) when that is a key agents may not use, else None."""
    from agent_team_backend import api_key_accounts, app

    agent_key, account = agent_key.strip(), account.strip()
    gated = _key_gate(agent_key, Resolved(INHERIT, pin=account))
    if isinstance(gated, dict):
        return gated
    return _active_key_refusal(agent_key) if api_key_accounts.is_api_key(app.cli_profiles_store.get(account)) else None


def run_key_refusal(workspace_path: str, pipeline_id: str = "") -> dict[str, Any] | None:
    """:func:`key_refusal` for the panes of a pipeline run an agent starts or
    moves on, every stage and sub-pipeline of it: a run stopped at a later
    stage would have spent the earlier ones for nothing. ``pipeline_id`` ""
    is the run recorded for the workspace. A step that names a task category
    is left to the routing, which has the same check. Blocking."""
    from agent_team_backend import app, pipeline_graph

    store = app.stages_store
    todo = [pipeline_id]
    if not pipeline_id:
        project = app.project_store.peek(workspace_path)
        stack = getattr(project, "run_stack", None) or []
        todo = [getattr(project, "pipeline_id", ""), *((f.get("run") or {}).get("pipeline_id") for f in stack)]
        todo = [p for p in todo if p] or [store.get_active_pipeline_id()]
    seen: set[str] = set()
    agents: set[str] = set()
    while todo:
        current = str(todo.pop())
        if current in seen:
            continue
        seen.add(current)
        try:
            record = store.pipeline_record(current)
        except KeyError:
            continue  # not there: the window says so itself
        graph = record.get("graph")
        if not isinstance(graph, dict):
            graph = pipeline_graph.derive_graph_from_stages(record.get("stages") or [])
        for node in graph.get("nodes") or []:
            slot, child = node.get("slot") or {}, (node.get("subpipeline") or {}).get("pipelineId")
            if node.get("kind") == "slot" and not slot.get("category"):
                agents.add(str(slot.get("agentKey") or ""))
            elif node.get("kind") == "subpipeline" and child:
                todo.append(child)
    return next((refused for agent in sorted(agents) if (refused := key_refusal(agent))), None)


def _resolve(agent_key: str, account: str, caller_pane_id: str, caller_agent_key: str) -> Resolved | dict[str, Any]:
    from agent_team_backend import api_key_accounts, app

    asked = (account or "").strip()
    if asked in ("", INHERIT):
        if not caller_pane_id or caller_agent_key != agent_key or agent_key != FOLDER_AGENT:
            return Resolved(INHERIT)
        parent = _account_dir_of(caller_pane_id)
        if not parent:
            return Resolved(INHERIT)
        if not _signed_in(parent):
            return Resolved(INHERIT, advisory=(
                f"inherit-account-dir-signed-out: the account you run on ({parent}) is no longer "
                "signed in inside its own folder, so the new pane runs on the live login instead"
            ))
        return Resolved(INHERIT, pin=parent)
    if asked == ACTIVE:
        return Resolved(ACTIVE)

    doc = app.cli_profiles_store.list()
    live = str((doc.get("defaults") or {}).get(agent_key) or DEFAULT_ACCOUNT_ID)
    if asked == DEFAULT_ACCOUNT_ID and agent_key == "codex":
        return _codex_login(asked, live)
    if asked == DEFAULT_ACCOUNT_ID:
        if live == DEFAULT_ACCOUNT_ID:
            return Resolved(asked)
        if agent_key == FOLDER_AGENT and _signed_in(asked):
            # Plan fb667e, scheme A: the Default account has a folder of its own.
            return Resolved(asked, pin=asked)
        return _refusal("unsupported", (
            "the built-in Default account has no signed-in folder of its own, so a pane can only run "
            "on it while it is the live login; switch to it with cli_account_switch, or pass another account"
        ))
    row = next((r for r in doc.get("profiles") or [] if r.get("id") == asked), None)
    if row is None:
        return _refusal("unknown-profile", f'no account "{asked}"; cli_accounts_list lists them')
    if row.get("agentKey") != agent_key:
        return _refusal("vendor-mismatch", f'account "{asked}" belongs to {row.get("agentKey")}, not {agent_key}')
    if api_key_accounts.is_api_key(row):
        return _api_key_pin(agent_key, asked, row)
    if agent_key == "codex":
        return _codex_login(asked, live)
    if agent_key != FOLDER_AGENT:
        return _refusal("unsupported", (
            f"{agent_key} panes all run on its live login; only claude and codex can run one pane on another "
            "account. Use account \"active\", or cli_account_switch to change the live login"
        ))
    if asked == live:
        # The live login already is that account: a pin would only stop the
        # pane following a later switch, which nobody asked for.
        return Resolved(asked)
    if not _signed_in(asked):
        return _refusal("needs-user", (
            f'account "{asked}" has not signed in inside its own folder yet; sign it in with '
            'cli_account_sign_in(mode="folder") (the user completes it), then open the pane'
        ))
    return Resolved(asked, pin=asked)


#: Where an agent is told the user can allow a key (the key's own page).
ALLOW_AGENTS_HINT = (
    'ask the user to turn on "Let agents open panes with this key" for it in '
    "Settings → Accounts"
)

#: The same, for the active account when the pane named another key.
ACTIVE_KEY_NOT_ALLOWED = (
    "the pane would run on the active account, an API key the user has not allowed agents to use; "
    + ALLOW_AGENTS_HINT)


def api_key_not_allowed(profile_id: str) -> str:
    """The refusal text for a key whose allowAgents is off."""
    return f'account "{profile_id}" is an API key account agents may not use; {ALLOW_AGENTS_HINT}'


def _api_key_pin(agent_key: str, asked: str, row: dict[str, Any]) -> Resolved | dict[str, Any]:
    """An API key account: a key spends money, so only one the user allowed
    (allowAgents). It is pinned to the new pane alone where the key can reach
    one pane: claude's own folder (helper), the pane's own config dir or its
    environment."""
    from agent_team_backend import api_key_accounts
    from agent_team_backend.cli_vendors.base import API_KEY_HELPER

    if not api_key_accounts.agents_may_use(row):
        return _refusal("unsupported", api_key_not_allowed(asked))
    spec = api_key_accounts.delivery(agent_key)
    if getattr(spec, "method", "") == API_KEY_HELPER or getattr(spec, "per_pane", False):
        return Resolved(asked, pin=asked, api_key=True)
    return _refusal("unsupported", (
        f"a {agent_key} API key cannot run in one pane only; make it {agent_key}'s live login with "
        f'cli_account_switch, then open the pane with account "active"'
    ))


def report(resolved: Resolved, new_pane_id: str, agent_key: str) -> dict[str, Any]:
    """cli_open_agent's `account` answer, read back from the pane that opened:
    {mode, profile_id, runs_on, fixed}. `fixed` is the renderer's own rule for
    a pane spawned with a pin it can run in: it no longer follows a switch."""
    from agent_team_backend import app

    if resolved.api_key:
        return {"mode": resolved.mode, "profile_id": resolved.pin, "runs_on": "api-key", "fixed": True}
    in_dir = _account_dir_of(new_pane_id) if new_pane_id else ""
    if in_dir:
        return {"mode": resolved.mode, "profile_id": in_dir, "runs_on": "account-dir", "fixed": True}
    active = app.cli_profiles_store.get_default_profile(agent_key)
    return {
        "mode": resolved.mode,
        "profile_id": str(active["id"]) if active else DEFAULT_ACCOUNT_ID,
        "runs_on": "live",
        "fixed": False,
    }
