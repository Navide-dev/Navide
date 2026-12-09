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


def resolve(agent_key: str, account: str, caller_pane_id: str, caller_agent_key: str) -> Resolved | dict[str, Any]:
    """The pin for a cli_open_agent spawn, or a refusal dict for an account
    that cannot be used. ``caller_pane_id`` is "" for a caller with no pane."""
    resolved = _resolve(agent_key, account, caller_pane_id, caller_agent_key)
    if isinstance(resolved, dict):
        return resolved
    return _key_gate(agent_key, resolved)


def _key_gate(agent_key: str, resolved: Resolved) -> Resolved | dict[str, Any]:
    """Refuse a pane an agent opens on an API key the user has not allowed
    agents to use: the key it is pinned to, or, with no pin, what the spawn
    falls back to: the account the user chose for new panes (paneDefaults),
    else the live login, which a slot-key CLI (codex) can hold a key in."""
    from agent_team_backend import api_key_accounts, app

    doc = app.cli_profiles_store.list()
    slot = (
        resolved.pin
        or str((doc.get("paneDefaults") or {}).get(agent_key) or "")
        or str((doc.get("defaults") or {}).get(agent_key) or "")
    )
    if not slot:
        return resolved
    profile = next((p for p in doc.get("profiles") or [] if p.get("id") == slot), None)
    if api_key_accounts.is_api_key(profile) and not api_key_accounts.agents_may_use(profile):
        return _refusal("agents-not-allowed", api_key_not_allowed(slot))
    if (
        not resolved.pin
        and agent_key not in ("claude", "codex")
        and slot == str((doc.get("paneDefaults") or {}).get(agent_key) or "")
        and api_key_accounts.is_api_key(profile)
        and getattr(api_key_accounts.delivery(agent_key), "per_pane", False)
    ):
        # The backend puts the key chosen for new panes on a pane only when
        # it is named (claude and codex resolve theirs there): name the
        # allowed key, or the pane would run on the login instead.
        return Resolved(resolved.mode, pin=slot, advisory=resolved.advisory, api_key=True)
    return resolved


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
    if agent_key != FOLDER_AGENT:
        return _refusal("unsupported", (
            f"{agent_key} panes all run on its live login; only claude can run one pane on another "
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
    'ask the user to turn on "Allow agents to open panes with this key" for it in '
    "Settings → Accounts"
)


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
