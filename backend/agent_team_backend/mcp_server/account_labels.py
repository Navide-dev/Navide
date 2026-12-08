"""Who each CLI account is, for cli_usage and cli_accounts_list.

Display identity only. The name comes from Navide's account store; the email,
for claude, from the ``oauthAccount`` record Claude Code keeps in the
account's ``.claude.json``, which holds no secret. Other vendors keep the
email only inside the login token itself, so nothing here reads one for them;
an account added after this change is named after its email once it signs in
(profiles_store.adopt_email_name), which covers them going forward.
"""

from __future__ import annotations

from typing import Any

#: The built-in Default row's id (cli_profiles' DEFAULT_SLOT_ID).
DEFAULT_ACCOUNT_ID = "__default__"


def account_email(vault: Any, doc: dict[str, Any], agent_key: str, slot_id: str) -> str | None:
    """The email an account is signed in with, when it can be read without a
    credential: claude only. Blocking (reads files): call it off the loop."""
    if agent_key != "claude":
        return None
    try:
        if vault.claude_single_login():
            account = vault.claude_login_identity(slot_id)
        elif slot_id == str((doc.get("defaults") or {}).get("claude") or DEFAULT_ACCOUNT_ID):
            account = vault.live_account("claude")
        else:
            return None
    except Exception:  # noqa: BLE001 — a label is display-only, never fatal
        return None
    email = account.get("emailAddress") if isinstance(account, dict) else None
    return email.strip() if isinstance(email, str) and email.strip() else None


def account_label(doc: dict[str, Any], agent_key: str, slot_id: str, email: str | None) -> str:
    """What to call an account: the name the user gave it, else its email,
    else its stored name ("Account N", "Default")."""
    if slot_id == DEFAULT_ACCOUNT_ID:
        alias = str((doc.get("defaultNames") or {}).get(agent_key) or "")
        return alias or email or "Default"
    for profile in doc.get("profiles") or []:
        if profile.get("id") == slot_id:
            name = str(profile.get("name") or slot_id)
            return name if profile.get("nameIsCustom") else (email or name)
    return email or slot_id


def labels(vault: Any, doc: dict[str, Any], slots: dict[str, list[str]]) -> dict[str, dict[str, dict[str, str]]]:
    """``{agentKey: {slotId: {"name", "email"?}}}`` for the given slots of each
    vendor. Blocking: call it off the loop."""
    out: dict[str, dict[str, dict[str, str]]] = {}
    for agent_key, slot_ids in slots.items():
        for slot_id in slot_ids:
            email = account_email(vault, doc, agent_key, slot_id)
            entry = {"name": account_label(doc, agent_key, slot_id, email)}
            if email:
                entry["email"] = email
            out.setdefault(agent_key, {})[slot_id] = entry
    return out
