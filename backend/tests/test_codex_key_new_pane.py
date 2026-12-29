"""Which codex panes run on an API key: a new one on the key chosen for new
panes, one the key is named for, one the user moves onto it. No other way to
reopen a pane puts it on a key it did not run on.

The whole ``terminal.create`` with the real accounts file, credential vault and
pane folders in a temporary home, once with one shared login and once with a
folder per account (as installed). What counts is the login or key the pane's
own CODEX_HOME holds. Made-up logins and a made-up key; no CLI runs."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import account_home_migration as migration
from agent_team_backend import api_key_accounts as ak
from agent_team_backend import app, ws_handlers
from agent_team_backend.cli_vendors.codex import CodexHomeManager, api_key_auth_json
from agent_team_backend.credential_vault import LiveCredentials
from agent_team_backend.mcp_server import open_agent_account
from tests.test_account_homes import (  # noqa: F401 — layout is a fixture
    DEFAULT,
    _Attribution,
    _codex_accounts,
    _codex_auth,
    _Terminals,
    _Ws,
    layout,
)

SESSION = "0199aaaa-bbbb-7ccc-8ddd-eeeeffff0001"


class _Codex:
    def __init__(self, vault: Any, store: Any, home: Path, own_folders: bool, tmp_path: Path) -> None:
        self.vault, self.store, self.own_folders = vault, store, own_folders
        self.a, self.b = _codex_accounts(vault, store, home)
        if own_folders:
            migration.migrate(vault, store, "codex")
        self.key = str(ak.create("codex", "key", "sk-" + "proj-" + "fake" * 4)["id"])
        self.homes = CodexHomeManager(
            real_home=vault.real_account_home("codex"), panes_root=tmp_path / "panes",
            managed_skills_root=tmp_path / "skills")
        self.session: Any = None
        self.count = 0

    def id(self, name: str | None) -> str:
        return {"A": self.a, "B": self.b, "key": self.key, "": "", None: ""}[name]

    async def open(self, pin: str = "", *, resume: bool = False, home: str = "", pressed: bool = True, **metadata: Any) -> dict[str, Any]:
        if self.session is None:  # needs the running loop
            self.session = app.Session(_Ws())  # type: ignore[arg-type]
            self.session.terminals = _Terminals()  # type: ignore[assignment]
        self.count += 1
        pane = f"pane-{self.count}"
        await app.handle_message(self.session, {
            "id": pane, "type": "terminal.create",
            "payload": {
                "pane_id": pane, "agent_key": "codex", "cwd": "/ws", "pressed_by_user": pressed,
                "command": f"codex resume {SESSION}" if resume else "codex",
                "metadata": {"workspace_path": "/ws", "session_home_id": home or f"home-{self.count}",
                             "profile_id": self.id(pin), **metadata},
            },
        })
        made = self.session.terminals.created[-1]
        # The account the window puts on the pane: what it is told, else the one
        # its record is given (App.vue, _profile_pin_for_bookkeeping).
        told = [m["payload"] for m in self.session.websocket.sent
                if m.get("type") == "pane.account_resolved" and m["payload"]["pane_id"] == pane]
        made["shown"] = told[-1]["profile_id"] if told else (
            metadata.get("profile_id") or self.id(pin) or self.store.get_pane_default("codex") or "")
        return made

    async def reopen(self, pane: dict[str, Any], pin: str, ran_on: str | None, reason: str, *, resume: bool = True) -> dict[str, Any]:
        """The same pane again, its conversation in its own folder if ``resume``."""
        folder = Path(pane["env"]["CODEX_HOME"])
        if resume:
            day = folder / "sessions" / "2026" / "12" / "28"
            day.mkdir(parents=True, exist_ok=True)
            (day / f"rollout-2026-12-28T00-00-00-{SESSION}.jsonl").write_text("{}\n")
        return await self.open(pin, resume=resume, home=folder.name, reopened_from=self.id(ran_on), reopen_reason=reason)

    def runs_on(self, pane: dict[str, Any]) -> str:
        """What the CLI would read, and that Navide's own record and the pane's
        "API key" label say the same."""
        auth = Path(pane["env"]["CODEX_HOME"]) / "auth.json"
        data = json.loads(auth.read_text(encoding="utf-8"))
        on = "key" if data.get("OPENAI_API_KEY") else {"a": "A", "b": "B", "d": DEFAULT}[data["tokens"]["account_id"]]
        assert (pane["metadata"].get(ak.PANE_KEY_METADATA_KEY) == self.key) == (on == "key")
        assert ak.is_api_key(self.store.get(pane["shown"])) == (on == "key"), "the label is wrong"
        recorded = pane["metadata"]["profile_id"]
        if on == "key":
            assert recorded == self.key
        else:  # with one shared login the record keeps the login the window sent
            assert recorded != self.key
            if self.own_folders:
                assert recorded == (DEFAULT if on == DEFAULT else self.id(on))
        return on


@pytest.fixture(params=["one shared login", "a folder per account"])
def codex(layout, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest) -> _Codex:  # noqa: F811
    vault, store, home = layout
    made = _Codex(vault, store, home, request.param == "a folder per account", tmp_path)
    monkeypatch.setattr(app, "codex_home_manager", made.homes)
    monkeypatch.setattr(app, "attribution", _Attribution())
    monkeypatch.setattr(app, "_register_workspace_and_backfill", lambda _ws: None)
    monkeypatch.setattr(app, "_probe_agent_cli_for_spawn", lambda agent_key, _command=None: {
        "agent_key": agent_key, "binary_path": f"/test/bin/{agent_key}", "version": "1.0.0", "duration_ms": 1})
    return made


# ── 1. "Use for new panes" ───────────────────────────────────────────────────

async def test_a_new_pane_runs_on_the_key_chosen_for_new_panes(codex: _Codex) -> None:
    codex.store.set_pane_default("codex", codex.key)

    assert codex.runs_on(await codex.open()) == "key"


# ── 2. The key picked in the + menu, or named by an agent ────────────────────

async def test_a_new_pane_the_key_is_named_for_runs_on_it(codex: _Codex) -> None:
    pane = await codex.open("key")

    assert codex.runs_on(pane) == "key"


# ── 3. "Reopen" with the key, with a conversation to go on with ──────────────

@pytest.mark.parametrize("reason", ["account-pick", "agent-account"])
async def test_a_pane_moved_onto_the_key_goes_on_with_its_conversation_there(codex: _Codex, reason: str) -> None:
    pane = await codex.open()
    assert codex.runs_on(pane) == "A"

    moved = await codex.reopen(pane, "key", "A", reason)

    assert moved["env"]["CODEX_HOME"] == pane["env"]["CODEX_HOME"]
    assert codex.runs_on(moved) == "key"


# ── What must not change ─────────────────────────────────────────────────────

async def test_without_a_key_chosen_a_new_pane_runs_on_the_active_account(codex: _Codex) -> None:
    assert codex.runs_on(await codex.open()) == "A"


async def test_a_login_named_for_a_new_pane_is_not_swapped_for_the_key(codex: _Codex) -> None:
    codex.store.set_pane_default("codex", codex.key)

    assert codex.runs_on(await codex.open("A")) == "A"


async def test_every_pane_that_follows_runs_on_a_key_made_the_active_account(codex: _Codex) -> None:
    if not codex.own_folders:
        pytest.skip("with one shared login the switch itself swaps the login")
    codex.store.set_default("codex", codex.key)

    assert codex.runs_on(await codex.open()) == "key"


@pytest.mark.parametrize("resume", [True, False])
@pytest.mark.parametrize("reason", ["", "a way added later", *sorted(ak.REOPEN_REASONS)])
@pytest.mark.parametrize("sent", ["its account", "no account"])
async def test_no_way_to_reopen_a_pane_puts_it_on_the_key_for_new_panes(
    codex: _Codex, sent: str, reason: str, resume: bool,
) -> None:
    pane = await codex.open()
    codex.store.set_pane_default("codex", codex.key)

    again = await codex.reopen(pane, "A" if sent == "its account" else "", "A", reason, resume=resume)

    assert codex.runs_on(again) == "A"


@pytest.mark.parametrize("resume", [True, False])
@pytest.mark.parametrize("reason", ["restore", "user-rebuild", "account-switch", "backend-restart"])
async def test_a_pane_filed_under_the_key_that_ran_on_a_login_stays_on_the_login(
    codex: _Codex, reason: str, resume: bool,
) -> None:
    """0.2.59 filed a pane opened with no account under the key chosen for new panes,
    and ran it on the login. Its record alone must not start charging."""
    pane = await codex.open()
    codex.store.set_pane_default("codex", codex.key)

    again = await codex.reopen(pane, "key", "key", reason, resume=resume)

    assert codex.runs_on(again) == "A"


async def test_an_old_conversation_opened_from_the_history_runs_on_the_active_account(codex: _Codex) -> None:
    pane = await codex.open()
    codex.store.set_pane_default("codex", codex.key)

    assert codex.runs_on(await codex.reopen(pane, "", None, "history-resume")) == "A"


@pytest.mark.parametrize("resume", [True, False])
@pytest.mark.parametrize("reason", ["", *sorted(ak.REOPEN_REASONS)])
@pytest.mark.parametrize("sent", ["its account", "no account"])
@pytest.mark.parametrize("still_chosen", [True, False])
async def test_a_pane_that_ran_on_the_key_stays_on_it_however_it_is_reopened(
    codex: _Codex, still_chosen: bool, sent: str, reason: str, resume: bool,
) -> None:
    codex.store.set_pane_default("codex", codex.key)
    pane = await codex.open()
    if not still_chosen:
        codex.store.set_pane_default("codex", None)
    codex.store.set_default("codex", codex.b)  # nor does a switch of the active account move it

    for _ in range(2):
        pane = await codex.reopen(pane, "key" if sent == "its account" else "", "key", reason, resume=resume)
        assert codex.runs_on(pane) == "key"


async def test_a_pane_on_the_key_moved_back_to_a_login_leaves_no_key_behind(codex: _Codex) -> None:
    pane = await codex.open("key")
    assert codex.runs_on(pane) == "key"

    back = await codex.reopen(pane, "A", "key", "account-pick")
    assert codex.runs_on(back) == "A"
    # Its record named the key once: that does not bring it back.
    assert codex.runs_on(await codex.reopen(back, "key", "key", "restore")) == "A"


async def test_a_pane_that_followed_onto_a_key_leaves_it_with_the_active_account(codex: _Codex) -> None:
    if not codex.own_folders:
        pytest.skip("with one shared login the switch itself swaps the login")
    codex.store.set_default("codex", codex.key)
    pane = await codex.open()
    assert codex.runs_on(pane) == "key"

    codex.store.set_default("codex", codex.b)

    for sent in ("key", ""):
        assert codex.runs_on(await codex.reopen(pane, sent, "key", "account-switch")) == "B"


async def test_someone_with_only_a_key_can_open_restore_and_go_on(codex: _Codex) -> None:
    for slot in (codex.a, codex.b):
        codex.store.delete(slot)
    codex.store.set_default("codex", None)
    codex.store.set_pane_default("codex", codex.key)

    pane = await codex.open()
    assert codex.runs_on(pane) == "key"
    for sent, reason in (("key", "restore"), ("key", "user-rebuild"), ("", "history-resume")):
        pane = await codex.reopen(pane, sent, "key", reason)
        assert codex.runs_on(pane) == "key"


async def test_the_window_is_told_the_pane_runs_on_the_key(codex: _Codex) -> None:
    codex.store.set_pane_default("codex", codex.key)
    await codex.open()

    [told] = [m["payload"] for m in codex.session.websocket.sent if m.get("type") == "pane.account_resolved"]
    assert (told["profile_id"], told["requested_profile_id"], told["fixed"], told["on_key"]) == (codex.key, "", True, True)


# ── Agents: only a key the user let them use ─────────────────────────────────

@pytest.mark.parametrize("allowed", [True, False])
@pytest.mark.parametrize("active", ["A", "key"])
@pytest.mark.parametrize("chosen", [None, "key"])
@pytest.mark.parametrize("named", ["", "A", "B", "key"])
async def test_an_agent_is_refused_exactly_where_the_pane_would_run_on_a_closed_key(
    codex: _Codex, named: str, chosen: str | None, active: str, allowed: bool,
) -> None:
    if active == "key" and not codex.own_folders:
        pytest.skip("with one shared login the switch itself swaps the login")
    ak.update(codex.key, {"allowAgents": allowed})
    codex.store.set_pane_default("codex", codex.id(chosen) or None)
    codex.store.set_default("codex", codex.id(active))

    refused = open_agent_account.key_refusal("codex", codex.id(named))
    # What a pane that names no account is named, here and in App.vue.
    off_key = "" if named else open_agent_account.codex_pin_off_closed_key()
    on = codex.runs_on(await codex.open(named, profile_id=codex.id(named) or off_key))
    if not named and chosen == "key" and not allowed and active == "A":
        assert refused is None and on == "A", "as before the key was used for new panes"

    assert (refused is not None) == (on == "key" and not allowed)


@pytest.mark.parametrize("home", ["the pane's own", "~/.codex"])
async def test_an_agent_going_on_with_an_old_conversation_on_an_allowed_key(codex: _Codex, home: str) -> None:
    """A conversation kept in ~/.codex only runs on the active account."""
    ak.update(codex.key, {"allowAgents": True})
    pane = await codex.open()
    if home == "~/.codex":
        day = codex.homes.real_home / "sessions" / "2026" / "12" / "28"
        day.mkdir(parents=True)
        (day / f"rollout-2026-12-28T00-00-00-{SESSION}.jsonl").write_text("{}\n")
        moved = await codex.open("key", resume=True, reopened_from="", reopen_reason="agent-resume")
        assert "CODEX_HOME" not in moved["env"] and moved["metadata"]["profile_id"] == codex.a
        return
    assert codex.runs_on(await codex.reopen(pane, "key", None, "agent-resume")) == "key"


async def test_an_agent_going_on_with_a_conversation_is_not_held_up_by_the_key_for_new_panes(codex: _Codex) -> None:
    pane = await codex.open()
    codex.store.set_pane_default("codex", codex.key)  # closed to agents

    assert isinstance(open_agent_account.resolve("codex", "", "", "", SESSION), open_agent_account.Resolved)
    assert codex.runs_on(await codex.reopen(pane, "", None, "agent-resume")) == "A"
    new = open_agent_account.resolve("codex", "", "", "")
    assert isinstance(new, open_agent_account.Resolved) and new.pin == codex.a, "a new one is not refused either"


async def test_a_chat_is_asked_before_a_new_conversation_starts_on_the_key(codex: _Codex) -> None:
    assert ak.wake_verdict("codex", "") == ""
    codex.store.set_pane_default("codex", codex.key)
    assert ak.wake_verdict("codex", "") == "", "closed to agents: it opens on the login"

    ak.update(codex.key, {"allowAgents": True})
    assert ak.wake_verdict("codex", "") == "unclear"
    assert ak.wake_verdict("codex", codex.a) == ""  # it goes on where it was


@pytest.mark.parametrize("on_key", [True, False])
async def test_a_pane_that_names_no_account_is_filed_under_the_one_it_runs_on(
    codex: _Codex, monkeypatch: pytest.MonkeyPatch, on_key: bool,
) -> None:
    if on_key:
        codex.store.set_pane_default("codex", codex.key)
    pane = await codex.open()
    codex.store.set_pane_default("codex", codex.key)
    monkeypatch.setattr(app.pane_account_history, "current_profile", lambda _pane: pane["metadata"]["launch_profile_id"])

    filed = ws_handlers._profile_pin_for_bookkeeping("codex", "pane-1", "")

    assert filed == (codex.key if on_key else codex.a)


@pytest.mark.parametrize("reason", ["quota-switch", "account-switch", "account-pick", "agent-account"])
async def test_a_pane_moved_onto_a_key_that_is_the_active_account_follows_that_account(
    codex: _Codex, reason: str,
) -> None:
    """Automatic switching names the account it made active: the pane must not
    stay on the key, billed by use, once a login is active again."""
    def activate(name: str) -> None:
        codex.store.set_default("codex", codex.id(name))
        if not codex.own_folders:  # the switch swaps the one shared login
            secret = api_key_auth_json("sk-" + "proj-" + "fake" * 4) if name == "key" else _codex_auth(name.lower())
            codex.vault.write_live("codex", LiveCredentials(secret=secret))

    def reads(pane: dict[str, Any]) -> str:
        data = json.loads((Path(pane["env"]["CODEX_HOME"]) / "auth.json").read_text(encoding="utf-8"))
        return "key" if data.get("OPENAI_API_KEY") else str(data["tokens"]["account_id"]).upper()

    pane = await codex.open()
    assert reads(pane) == "A"

    activate("key")
    pane = await codex.reopen(pane, "key", "A", reason)
    assert reads(pane) == "key"
    assert pane["metadata"]["credential_source"] == "vault", "a switch of the active account moves it"

    activate("B")
    assert reads(await codex.reopen(pane, "key", "key", "account-switch")) == "B"


async def test_a_pane_on_its_own_key_keeps_it_when_that_key_was_the_active_account_meanwhile(codex: _Codex) -> None:
    pane = await codex.open("key")
    codex.store.set_default("codex", codex.key)
    pane = await codex.reopen(pane, "key", "key", "account-switch")
    codex.store.set_default("codex", codex.b)

    assert codex.runs_on(await codex.reopen(pane, "key", "key", "account-switch")) == "key"


@pytest.mark.parametrize("named", ["A", "B", DEFAULT, "signed out"])
async def test_an_agent_can_name_a_login_for_a_new_pane(codex: _Codex, named: str) -> None:
    codex.store.set_pane_default("codex", codex.key)  # closed to agents
    ids = {"A": codex.a, "B": codex.b, DEFAULT: DEFAULT,
           "signed out": str(codex.store.create(agent_key="codex", name="C")["id"])}

    choice = open_agent_account.resolve("codex", ids[named], "", "")

    if named == "signed out" or (named != "A" and not codex.own_folders):
        assert isinstance(choice, dict)
        assert choice["error_code"] == ("needs-user" if codex.own_folders else "unsupported")
        return
    assert isinstance(choice, open_agent_account.Resolved)
    pane = await codex.open(profile_id=choice.pin)
    assert codex.runs_on(pane) == named


async def test_an_agent_is_told_when_the_named_login_would_not_be_the_one_used(codex: _Codex) -> None:
    if not codex.own_folders:
        pytest.skip("only the live login can be named")
    await codex.open()
    codex.store.set_default("codex", codex.b)

    choice = open_agent_account.resolve("codex", codex.a, "", "")

    on = codex.runs_on(await codex.open("A"))
    assert isinstance(choice, dict) == (on != "A")


async def test_a_plugins_pane_nobody_pressed_for_stays_off_a_closed_key(codex: _Codex) -> None:
    codex.store.set_pane_default("codex", codex.key)

    assert codex.runs_on(await codex.open(pressed=False)) == "A"
    ak.update(codex.key, {"allowAgents": True})
    assert codex.runs_on(await codex.open(pressed=False)) == "key"


async def test_a_pane_fixed_to_a_login_can_be_moved_onto_the_active_accounts_key(codex: _Codex) -> None:
    if not codex.own_folders:
        pytest.skip("with one shared login no pane is fixed to another")
    pane = await codex.reopen(await codex.open(), "B", "A", "account-pick")
    assert codex.runs_on(pane) == "B"
    codex.store.set_default("codex", codex.key)
    assert codex.runs_on(await codex.reopen(pane, "B", "B", "restore")) == "B", "fixed there"

    moved = await codex.reopen(pane, "key", "B", "account-pick")
    assert codex.runs_on(moved) == "key"

    codex.store.set_default("codex", codex.a)
    assert codex.runs_on(await codex.reopen(moved, "key", "key", "account-switch")) == "A"


@pytest.mark.parametrize("kept", ["in ~/.codex", "by a pane that followed B"])
async def test_an_agent_cannot_name_a_login_for_a_conversation_that_would_open_on_a_closed_key(
    codex: _Codex, kept: str,
) -> None:
    if not codex.own_folders:
        pytest.skip("only the live login can be named")
    if kept == "in ~/.codex":
        day = codex.homes.real_home / "sessions" / "2026" / "12" / "28"
        day.mkdir(parents=True)
        (day / f"rollout-2026-12-28T00-00-00-{SESSION}.jsonl").write_text("{}\n")
    else:
        codex.store.set_default("codex", codex.b)
        await codex.reopen(await codex.open(), "", "B", "restore")
        codex.store.set_default("codex", codex.a)
    codex.store.set_default("codex", codex.key)  # closed to agents

    for login in (codex.a, codex.b, DEFAULT):
        choice = open_agent_account.resolve("codex", login, "", "", SESSION)
        assert isinstance(choice, dict) and choice["error_code"] == "unsupported"


async def test_an_agent_can_name_the_built_in_account_for_a_conversation_while_it_is_the_active_one(codex: _Codex) -> None:
    named = ("codex", DEFAULT, "", "", SESSION)
    assert isinstance(open_agent_account.resolve(*named), dict)
    codex.store.set_default("codex", None)
    codex.store.set_pane_default("codex", codex.key)  # closed to agents: no matter, it is no new pane

    choice = open_agent_account.resolve(*named)

    assert isinstance(choice, open_agent_account.Resolved) and choice.pin == ""


@pytest.mark.parametrize("named", ["", "A", "B", "key"])
async def test_with_one_shared_login_that_is_a_key_every_pane_is_labelled_with_it(codex: _Codex, named: str) -> None:
    if codex.own_folders:
        pytest.skip("a pane keeps its own account there")
    codex.store.set_default("codex", codex.key)
    # What the switch leaves in the one login every pane uses.
    (codex.homes.real_home / "auth.json").write_text(api_key_auth_json(ak.read_secret(codex.store.get(codex.key))))

    pane = await codex.open(named)

    auth = json.loads((Path(pane["env"]["CODEX_HOME"]) / "auth.json").read_text(encoding="utf-8"))
    assert auth.get("OPENAI_API_KEY"), "it runs on the key, whatever was named"
    assert pane["shown"] == codex.key or (named == "" and pane["shown"] == ""), "naming none files it under the active one"
    assert pane["metadata"]["profile_id"] in (codex.key, "")

    codex.store.set_default("codex", codex.a)
    (codex.homes.real_home / "auth.json").write_text(_codex_auth("a"))
    was = "key" if pane["shown"] else ""
    assert codex.runs_on(await codex.reopen(pane, was, was, "account-switch")) == "A"


# ── Chosen in a version where it did nothing: used from the update on ────────

def _choose_as_before(codex: _Codex, key: str) -> None:
    """The key is chosen for new panes, with no word on when."""
    codex.store.set_pane_default("codex", key)
    doc = codex.store._read()
    doc.pop("confirmedPaneDefaults")
    codex.store._write(doc)


async def test_a_key_chosen_before_the_update_is_used_without_asking(codex: _Codex) -> None:
    old = await codex.open()
    _choose_as_before(codex, codex.key)

    assert codex.store.list()["paneDefaultAsks"] == {}
    assert codex.store.list()["paneDefaults"] == {"codex": codex.key}
    pane = await codex.open()
    assert codex.runs_on(pane) == "key"
    assert pane["shown"] == codex.key, "and the pane is labelled with it"
    assert codex.runs_on(await codex.open("A")) == "A", "picked for this pane"
    assert codex.runs_on(await codex.reopen(old, "A", "A", "restore")) == "A", "it was open before"


async def test_a_key_chosen_before_the_update_can_be_taken_back(codex: _Codex) -> None:
    _choose_as_before(codex, codex.key)

    assert codex.store.set_pane_default("codex", None) == {}

    assert codex.store.list()["paneDefaultAsks"] == {}
    assert codex.runs_on(await codex.open()) == "A"


async def test_a_choice_for_another_cli_leaves_the_key_in_use(codex: _Codex) -> None:
    _choose_as_before(codex, codex.key)
    claude = str(codex.store.create(agent_key="claude", name="Work")["id"])

    assert codex.store.set_pane_default("claude", claude) == {"claude": claude, "codex": codex.key}

    assert codex.store.list()["paneDefaultAsks"] == {}
    assert codex.runs_on(await codex.open()) == "key"


async def test_a_key_chosen_before_the_update_is_used_while_another_key_is_the_active_account(codex: _Codex) -> None:
    if not codex.own_folders:
        pytest.skip("with one shared login the switch itself swaps the login")
    other = str(ak.create("codex", "other", "sk-" + "proj-" + "else" * 4)["id"])
    _choose_as_before(codex, codex.key)
    codex.store.set_default("codex", other)

    assert codex.store.list()["paneDefaultAsks"] == {}
    pane = await codex.open()
    assert codex.runs_on(pane) == "key", "the one for new panes, not the active account's"
    assert pane["shown"] == codex.key
