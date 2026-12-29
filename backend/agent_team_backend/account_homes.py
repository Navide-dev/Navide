"""Which account a codex / kimi pane runs on, once each account has its own
config home (``account_home_migration``).

A switch moves no credential any more: a pane runs on the home of one
account, and changing its account is a restart with ``resume`` on another
home. Two kinds of pane, as for claude (plan fb667e, scheme A):

* following — on the active account; an account switch restarts it onto
  the new one;
* fixed — put on another account on purpose (opened on it, or moved there
  by itself); an account switch leaves it where it is.

The window sends every codex / kimi pane's account as its pin, a following
pane's included, so the pin alone cannot say which kind a pane is. The
backend remembers it per pane (the codex pane home, the kimi session) in
``<profiles>/<agent>/.pane-accounts.json``: a pin that names the account the
pane already ran on changes nothing — a following pane goes to the active
account, a fixed one stays — and a pin naming another account moves the pane
there. A pane with no record yet and the pin of the account that was active
before the latest switch is taken as following (it is that switch's restart).

A switch also repoints the real home's login link to the new active account
(``point_real_home``, through the vault), so codex / kimi run outside Navide
follow it. Nothing here copies a login. Blocking (small files).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .credential_vault import DEFAULT_SLOT_ID, _read_text, _write_live_file

log = logging.getLogger("agent_team_backend.account_homes")

_STATE_FILE = ".pane-accounts.json"
#: Panes remembered per agent; the oldest go first.
_MAX_PANES = 500


def config_dir_switch(vault: Any, agent_key: str) -> bool:
    """Whether codex / kimi accounts have their own config homes yet, so a
    switch moves no credential (claude: ``quota_failover.config_dir_switch``)."""
    single = getattr(vault, "account_home_single_login", None)
    return bool(callable(single) and single(agent_key))


def signed_in(vault: Any, agent_key: str, slot_id: str | None) -> bool:
    """Whether the account's own login can be started on. Unreadable is not."""
    if agent_key == "claude":
        from . import claude_switch_dirs

        return claude_switch_dirs.signed_in(vault, slot_id)
    try:
        return bool(vault.account_home_signed_in(agent_key, slot_id))
    except Exception:  # noqa: BLE001
        return False


def _state_path(vault: Any, agent_key: str) -> Path:
    return vault.slot_dir(agent_key, _STATE_FILE)


def _load(vault: Any, agent_key: str) -> dict[str, Any]:
    raw = _read_text(_state_path(vault, agent_key))
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    panes = data.get("panes")
    data["panes"] = panes if isinstance(panes, dict) else {}
    return data


def _save(vault: Any, agent_key: str, state: dict[str, Any]) -> None:
    panes = state["panes"]
    while len(panes) > _MAX_PANES:
        panes.pop(next(iter(panes)))
    path = _state_path(vault, agent_key)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_live_file(path, json.dumps(state, indent=1))
    except OSError as err:
        log.warning("cannot record the %s pane accounts: %s", agent_key, err)


def spawn_slot(
    vault: Any, store: Any, agent_key: str, pin: object, pane_key: str, *, record_it: bool = True,
) -> tuple[str, bool]:
    """``(slot, fixed)`` for a regular pane about to spawn. ``pin`` is the
    account the window sent, ``pane_key`` what identifies the pane across
    restarts ("" when nothing does yet). An API key account is never a pin
    here (the pane's key goes in by itself); the active account may be one,
    and is then the answer for a following pane. ``record_it`` False only looks."""
    from .api_key_accounts import is_api_key

    doc = store.list()
    default = str((doc.get("defaults") or {}).get(agent_key) or DEFAULT_SLOT_ID)
    profiles = {
        str(p["id"]): p for p in doc["profiles"]
        if p.get("agentKey") == agent_key and p.get("id")
    }

    def login_account(slot: object) -> bool:
        return slot == DEFAULT_SLOT_ID or (slot in profiles and not is_api_key(profiles[slot]))

    state = _load(vault, agent_key)
    if state.get("default") != default:
        if state.get("default"):
            state["previous"] = state["default"]
        state["default"] = default
    record = state["panes"].get(pane_key) if pane_key else None
    if not isinstance(record, dict) or not login_account(record.get("slot")):
        record = None
    chosen = str(pin or "")
    if chosen and not login_account(chosen):
        chosen = ""
    if chosen:
        if record is not None and chosen == record["slot"]:
            slot = chosen if record.get("fixed") else default
        elif record is None and chosen == state.get("previous") and chosen != default:
            slot = default
        else:
            slot = chosen
    else:
        slot = record["slot"] if record is not None and record.get("fixed") else default
    if slot != default and not signed_in(vault, agent_key, slot):
        slot = default
    fixed = slot != default
    if not record_it:
        return slot, fixed
    if pane_key:
        state["panes"].pop(pane_key, None)
        state["panes"][pane_key] = {"slot": slot, "fixed": fixed}
    _save(vault, agent_key, state)
    return slot, fixed



def follows_onto(vault: Any, agent_key: str, pane_key: str, slot: str) -> bool:
    """Whether the pane last ran on ``slot`` because that was the active account.
    Read before ``spawn_slot``, which writes down where it goes now. Blocking."""
    record = _load(vault, agent_key)["panes"].get(pane_key) if pane_key else None
    return isinstance(record, dict) and record.get("slot") == slot and not record.get("fixed")


def unfix(vault: Any, agent_key: str, pane_key: str) -> None:
    """The pane follows the active account from its next start on. Blocking."""
    state = _load(vault, agent_key)
    if pane_key and state["panes"].pop(pane_key, None) is not None:
        _save(vault, agent_key, state)


def record_own_key(vault: Any, agent_key: str, pane_key: str, slot: str) -> None:
    """The pane runs on the API key account ``slot`` by itself. Blocking."""
    if pane_key:
        state = _load(vault, agent_key)
        state["panes"].pop(pane_key, None)
        state["panes"][pane_key] = {"slot": slot, "fixed": True}
        _save(vault, agent_key, state)


def point_real_home(vault: Any, store: Any, agent_key: str, to_slot: str, from_slot: str) -> None:
    """A switch from ``from_slot`` to ``to_slot`` once every account has its
    own home: the real login entry (what codex / kimi outside Navide read)
    becomes the link to ``to_slot``'s login. If something replaced the link
    since the last switch, the login it left is the outgoing account's and is
    adopted into its home first — or, for an outgoing API key account, it is
    that key's copy and goes to the Trash. No-op before the migration.
    Blocking; call inside ``switch_lock(agent_key)``."""
    import os

    from . import osplat
    from .api_key_accounts import is_api_key

    if not vault.account_home_single_login(agent_key):
        return
    from_slot = from_slot or DEFAULT_SLOT_ID
    to_slot = to_slot or DEFAULT_SLOT_ID
    if from_slot != DEFAULT_SLOT_ID and is_api_key(store.get(from_slot)):
        entry = vault.real_login_entry(agent_key)
        if os.path.lexists(entry) and not vault.real_entry_is_navide_link(agent_key):
            osplat.move_to_trash(os.fspath(entry))
    else:
        vault.adopt_real_login(agent_key, from_slot)
    to_key = to_slot != DEFAULT_SLOT_ID and is_api_key(store.get(to_slot))
    vault.point_real_login(agent_key, to_slot, api_key=to_key)
