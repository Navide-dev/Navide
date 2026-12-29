"""Every state an account can be in, against each of the four ways automatic
switching gets to an API key that charges:

- ``take_over``: claude ran out and the panes would go to the key;
- ``key_must_wait``: codex, whose key is switched to like a login;
- ``place_left_behind``: panes still on the spent claude account after the user
  made the key the active one;
- ``new_pane``: a claude pane that starts (``slot_in_place_of_login``).

``ROWS`` is the table (rows are numbered as in the design's table). Where the
ways differ each has its own expected result, and one that cannot happen says
why. Below it: what a sign-in to an account changes, from its pane opening to
the reading after it.

The real failover service, accounts file and vault in a temporary home, with
made-up logins and made-up keys. No CLI runs."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_team_backend import api_key_accounts as ak
from agent_team_backend import app, quota_failover, usage_service, ws_handlers
from agent_team_backend.credential_vault import DEFAULT_SLOT_ID, LiveCredentials
from tests.test_automatic_switch_and_api_keys import (  # noqa: F401
    _Accounts,
    _Codex,
    _left_on_a_after_the_user_took_the_key,
    _open_on_a,
    _open_to_automatic_switching,
    _switch_is_over,
    accounts,
    key_used_past_0259,
)

SESSION = "You've hit your session limit · resets 3pm (Asia/Taipei)"
CANNOT_LOCK = os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0)


class World:
    """An account that just ran out (``me``), another one (``other``, out too
    unless a row says otherwise) and a key open to automatic switching."""

    def __init__(self, accounts: _Accounts, agent: str, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
        self.accounts, self.h, self.agent, self.patch = accounts, accounts.h, agent, monkeypatch
        self.service = accounts.h.service
        self.codex = _Codex(accounts) if agent == "codex" else None
        self.me = DEFAULT_SLOT_ID if self.codex else accounts.a
        self.other = self.codex.b if self.codex else accounts.b
        self.key = self.codex.key if self.codex else accounts.key
        self.h.exhausted_reading(agent, self.other)
        self.terminals: dict[str, SimpleNamespace] = {}
        self.locked: Path | None = None
        self.says: dict | None = None  # how ``me`` ran out, when not by its reading
        self.before_run: list[Callable[[object], None]] = []
        self.asked: list[str] = []
        self.refreshed: list[tuple] = []
        monkeypatch.setattr(quota_failover, "SLOT_REREAD_S", 0.0)
        monkeypatch.setattr(app, "_TERMINALS", self.terminals)
        monkeypatch.setattr(ws_handlers, "_send_profiles_changed", self._quiet)
        monkeypatch.setattr(self.h.usage, "request_refresh", lambda *a, **k: self.refreshed.append(a))
        # New readings are asked for once before a run gives up; none comes here.
        monkeypatch.setattr(self.service, "_reread_first", lambda *_a: False)

    @staticmethod
    async def _quiet(*_a: object) -> None:
        """No window is open to be told."""

    # -- readings --
    def no_reading(self, slot: str) -> None:
        self.h.usage.account_snapshots[self.agent].pop(slot, None)

    def reads(self, slot: str, quota: bool) -> None:
        self.h.clock.advance(1)
        (self.h.headroom_reading if quota else self.h.exhausted_reading)(self.agent, slot)
        self.h.usage.unread.pop((self.agent, slot), None)

    # -- sign-ins --
    def signs_in(self, term: str = "login", **meta: object) -> None:
        self.terminals[term] = SimpleNamespace(closed=False)
        self.service.note_sign_in(term, self.agent, meta)

    async def sign_in_pane_closes(self, term: str = "login") -> None:
        self.terminals.pop(term)
        self.h.clock.advance(1)
        self.service.settle_sign_ins()
        await self.settled()

    async def settled(self) -> None:
        for _ in range(200):
            await asyncio.sleep(0.005)
            if not self.service._ending:
                return
        raise AssertionError("the sign-in was never settled")

    # -- the four ways --
    def _spy(self, name: str) -> None:
        real = getattr(ak, name)

        def spied(*args: object, **kwargs: object) -> object:
            if name != "key_must_wait" or args[2] == self.key:
                self.asked.append(name)
            return real(*args, **kwargs)

        self.patch.setattr(ak, name, spied)

    async def _runs_out(self) -> str:
        """The account reports running out; where automatic switching goes."""
        try_automatic = self.service._try_automatic

        async def prepared(incident: object) -> None:
            for step in self.before_run:
                step(incident)
            await try_automatic(incident)

        self.service._try_automatic = prepared  # type: ignore[method-assign]
        try:
            if self.says is None:
                payload = self.h.report_payload(self.agent, "", workspace_path="")
            else:
                payload = self.h.report_payload(
                    self.agent, "p1", source="cli-text", text=SESSION, idempotency_key="p1", **self.says)
            self.accounts.incident, _ = await self.h.service.report(payload, _slot_id=self.me)
        finally:
            self.service._try_automatic = try_automatic  # type: ignore[method-assign]
        return self.went_to()

    def went_to(self) -> str:
        active = self.accounts.store.list()["defaults"].get(self.agent) or DEFAULT_SLOT_ID
        paid = self.accounts.store.get_pane_default("claude") == self.key
        return "key" if active == self.key or paid else "login" if active == self.other else "held"

    async def take_over(self) -> str:
        self._spy("take_over")
        await _open_to_automatic_switching(self.accounts)
        return await self._runs_out()

    async def key_must_wait(self) -> str:
        self._spy("key_must_wait")
        await self.service.set_policy("auto")
        return await self._runs_out()

    async def _already_ran_out(self) -> None:
        """The run is there, and switched nothing: the policy only notifies."""
        await self.service.set_policy("notify")
        await self._runs_out()
        for step in self.before_run:
            step(self.accounts.incident)
        await _open_to_automatic_switching(self.accounts)

    async def place_left_behind(self) -> str:
        self._spy("place_left_behind")
        had_quota = self.service._slot_tier(self.agent, self.other) == "fresh-headroom"
        await self._already_ran_out()
        if self.went_to() == "login" and had_quota:
            # Turned on, automatic switching went to the other login at once,
            # and the reading of it counts as fresh again only once a new one
            # comes: here it comes, as it had.
            self.reads(self.other, True)
        self.accounts.store.set_default("claude", self.key)
        try:
            return self._named(await ak.place_left_behind(self.service, self.me))
        except ak.AccountsUnclear:
            return "held"

    async def new_pane(self) -> str:
        self._spy("slot_in_place_of_login")
        await self._already_ran_out()
        self.accounts.store.set_pane_default("claude", self.key, automatic=True)
        # "": the pane starts on the active account, which a run may have changed.
        return self._named(await ak.slot_in_place_of_login(self.service) or self._active())

    def _active(self) -> str:
        return self.accounts.store.list()["defaults"].get(self.agent) or DEFAULT_SLOT_ID

    def _named(self, slot: str) -> str:
        return {"": "held", self.me: "held", self.key: "key", self.other: "login"}[slot]


EXITS = {
    "take_over": "take_over", "key_must_wait": "key_must_wait", "place_left_behind": "place_left_behind",
    "new_pane": "slot_in_place_of_login",
}


def _confirmed(w: World, slot: str, resets_in: float | None) -> None:
    """The account's CLI said it ran out and its own log says so too."""
    at, reset = w.h.clock.now(), None if resets_in is None else w.h.clock.now() + resets_in
    w.service._note_ran_out(w.agent, slot, at, reset, None)
    w.service._said_sure[(w.agent, slot)] = (at, reset, None)


def _me_says(w: World, *, logged: bool, reset_known: bool) -> None:
    w.no_reading(w.me)
    w.says = {"window_kind": None, **({} if reset_known else {"resets_at": None})}
    if logged:
        app._record_pane_activity("p1", "turn_complete", SESSION, detail="api_error", source="log",
                                  event_wall=w.h.clock.now())


def row1(w: World) -> None:
    w.h.headroom_reading(w.agent, w.other)


def row2(w: World) -> None:
    """Signed in and out until a reset ahead: how the world starts."""


def row3(w: World) -> None:
    w.h.exhausted_reading(w.agent, w.other, resets_in=5)
    w.h.clock.advance(6)


def row4(w: World) -> None:
    w.h.headroom_reading(w.agent, w.other, fetched_at=w.h.clock.now() - 60)
    _confirmed(w, w.other, 3600)


def row5(w: World) -> None:
    w.no_reading(w.other)
    _confirmed(w, w.other, None)


def row6(w: World) -> None:
    w.no_reading(w.other)
    w.service._note_ran_out(w.agent, w.other, w.h.clock.now(), w.h.clock.now() + 3600, None)


def row7(w: World) -> None:
    w.no_reading(w.other)


def row8(w: World) -> None:
    w.no_reading(w.other)
    w.before_run.append(lambda incident: incident.tried.add(w.other))


def row10(w: World) -> None:
    w.no_reading(w.other)
    w.before_run.append(lambda incident: incident.failed.add(w.other))


def row11(w: World) -> None:
    w.before_run.append(lambda incident: incident.failed.add(w.other))


def _unreadable(w: World) -> None:
    if w.codex:
        w.accounts.vault._slot_secret_path("codex", w.other).write_bytes(b"\xff\xfe")
        return
    if CANNOT_LOCK:
        pytest.skip("needs a folder the test itself cannot read")
    w.locked = w.accounts.vault.account_dir_path(w.other)
    w.locked.chmod(0)


def row12(w: World) -> None:
    w.no_reading(w.other)
    _unreadable(w)


def row13(w: World) -> None:
    _unreadable(w)


def _signed_out(w: World) -> None:
    if w.codex:
        w.accounts.vault.write_slot("codex", w.other, LiveCredentials(secret=None))
    else:
        (w.accounts.vault.account_dir_path(w.other) / ".credentials.json").unlink()


def row14(w: World) -> None:
    w.h.headroom_reading(w.agent, w.other)
    _signed_out(w)


def row15(w: World) -> None:
    _signed_out(w)


def row16(w: World) -> None:
    w.no_reading(w.other)
    _signed_out(w)


def row17(w: World) -> None:
    """Nobody ever signed in to the built-in account: how the world starts."""


def row18(w: World) -> None:
    folder = w.accounts.vault.slot_dir("claude", DEFAULT_SLOT_ID)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "left-over").write_text("x", encoding="utf-8")


def row19(w: World) -> None:
    """A second key the user did not open to automatic switching."""
    fake = {"claude": "sk-ant-" + "api03-", "codex": "sk-" + "proj-"}[w.agent] + "otherfake" + "3B4C"
    ak.create(w.agent, "closed key", fake)


def row20(w: World) -> None:
    real = w.service._login_state
    w.patch.setattr(w.service, "_login_state",
                    lambda agent_key, slot: "something new" if slot == w.other else real(agent_key, slot))


def row22(w: World) -> None:
    _me_says(w, logged=True, reset_known=True)


def row23(w: World) -> None:
    _me_says(w, logged=True, reset_known=False)


def row24(w: World) -> None:
    _me_says(w, logged=False, reset_known=True)


def row25(w: World) -> None:
    w.before_run.append(lambda _incident: w.reads(w.me, True))


def row26(w: World) -> None:
    w.before_run.append(lambda _incident: w.no_reading(w.me))


def row27(w: World) -> None:
    w.no_reading(w.other)
    w.patch.setattr(w.service, "_same_account_slots",
                    lambda agent_key, slots, current: {w.other} if current == w.me else set())


def row28(w: World) -> None:
    w.signs_in(login_profile_id=w.other)


def row29(w: World) -> None:
    w.signs_in(login_profile_id=DEFAULT_SLOT_ID)


def row30(w: World) -> None:
    w.signs_in(login_profile_id=w.me)


def row31(w: World) -> None:
    row27(w)
    w.signs_in(login_profile_id=w.other)


def row32_badge(w: World) -> None:
    w.signs_in(account_dir_login=True, profile_id=w.other)


def row32_unnamed(w: World) -> None:
    w.signs_in(login_pane=True)


HELD, KEY = dict.fromkeys(EXITS, "held"), dict.fromkeys(EXITS, "key")
# A new pane starts on the active account: the login the run went to once
# automatic switching was turned on.
FIRST_TRIED = {"take_over": "login", "key_must_wait": "login", "place_left_behind": "held", "new_pane": "login"}
CLAUDE_ONLY = "codex's built-in account is the one that ran out"
NO_WORDS = "codex declares no such message, so only a reading counts"

#: row -> (what it sets up, the result of each way or why it cannot happen).
ROWS: dict[str, tuple[Callable[[World], None], dict[str, str]]] = {
    "row1": (row1, dict.fromkeys(EXITS, "login")),
    "row2": (row2, KEY),
    "row3": (row3, FIRST_TRIED),
    "row4": (row4, KEY),
    "row5": (row5, HELD),
    "row6": (row6, HELD),
    "row7": (row7, FIRST_TRIED),
    "row8": (row8, HELD),
    "row10": (row10, HELD),
    # It could not be switched to, and it is out for sure: a pane left behind goes by the second.
    "row11": (row11, {**HELD, "place_left_behind": "key"}),
    "row12": (row12, HELD),
    "row13": (row13, KEY),
    "row14": (row14, HELD),
    "row15": (row15, KEY),
    "row16": (row16, HELD),
    "row17": (row17, {**KEY, "key_must_wait": f"n/a: {CLAUDE_ONLY}"}),
    "row18": (row18, {**HELD, "key_must_wait": f"n/a: {CLAUDE_ONLY}"}),
    "row19": (row19, KEY),
    "row20": (row20, HELD),
    "row22": (row22, {**KEY, "key_must_wait": f"n/a: {NO_WORDS}"}),
    "row23": (row23, {**KEY, "key_must_wait": f"n/a: {NO_WORDS}"}),
    "row24": (row24, {**HELD, "key_must_wait": f"n/a: {NO_WORDS}"}),
    "row25": (row25, HELD),
    "row26": (row26, HELD),
    # The key is active there, and "the same login" is the one the active account holds.
    "row27": (row27, {**KEY, "place_left_behind": "held"}),
    "row28": (row28, HELD),
    "row29": (row29, {**HELD, "key_must_wait": f"n/a: {CLAUDE_ONLY}"}),
    "row30": (row30, HELD),
    "row31": (row31, HELD),
    "row32-badge": (row32_badge, HELD),
    "row32-unnamed": (row32_unnamed, {
        **HELD, "place_left_behind": "n/a: it signs in to the active account, which is the key there"}),
}
#: Where the run ends before a key is thought of: it goes to a login, or stops
#: on an account that could not be switched to.
NOT_ASKED = {("row1", "take_over"), ("row1", "key_must_wait"), ("row3", "take_over"), ("row3", "key_must_wait"),
             ("row7", "take_over"), ("row7", "key_must_wait"), ("row10", "take_over"), ("row11", "take_over")}


@pytest.mark.parametrize("row,way", [
    pytest.param(row, way, id=f"{row}-{way}")
    for row, (_, results) in ROWS.items() for way in EXITS if not results[way].startswith("n/a")
])
async def test_the_table(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, row: str, way: str,  # noqa: F811
) -> None:
    world = World(accounts, "codex" if way == "key_must_wait" else "claude", monkeypatch)
    set_up, results = ROWS[row]
    set_up(world)
    try:
        went = await getattr(world, way)()
    finally:
        if world.locked is not None:
            world.locked.chmod(0o700)

    assert (EXITS[way] in world.asked) is ((row, way) not in NOT_ASKED), "whether that way was asked at all"
    assert went == results[way]


@pytest.mark.parametrize("way", ["take_over", "key_must_wait"])
async def test_row9_an_account_that_was_tried_and_then_reads_quota_is_switched_to_at_once(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, way: str,  # noqa: F811
) -> None:
    """The two other ways forget what a run tried before they ask: row 1."""
    w = World(accounts, "codex" if way == "key_must_wait" else "claude", monkeypatch)
    row8(w)
    assert await getattr(w, way)() == "held"

    w.reads(w.other, True)
    w.service.observe_usage(w.agent, w.other, w.h.usage.account_snapshots[w.agent][w.other])
    for _ in range(100):
        await asyncio.sleep(0.01)
        if w.went_to() != "held":
            break

    assert w.went_to() == "login"


# ── Once the sign-in pane is gone ────────────────────────────────────────────


@pytest.mark.parametrize("way", EXITS)
@pytest.mark.parametrize("whose", ["other", "me"])
@pytest.mark.parametrize("then", ["nothing new", "out again", "quota"])
async def test_rows33_to_37_what_was_known_before_the_sign_in_counts_no_more(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, way: str, whose: str, then: str,  # noqa: F811
) -> None:
    """Row 33 to 35 claude, 36 and 37 codex. Signed in or not: the pane may
    have signed in to another account."""
    w = World(accounts, "codex" if way == "key_must_wait" else "claude", monkeypatch)
    slot = getattr(w, whose)

    def after() -> None:
        if then != "nothing new":
            w.reads(slot, then == "quota")

    if whose == "other":
        w.signs_in(login_profile_id=slot)
        await w.sign_in_pane_closes()
        after()
        went = await getattr(w, way)()
        expected = {"nothing new": FIRST_TRIED[way], "out again": "key", "quota": "login"}[then]
    else:  # signed in to again after it ran out
        expected = "key" if then == "out again" else "held"
        w.signs_in(login_profile_id=slot)
        assert await getattr(w, way)() == "held"
        await w.sign_in_pane_closes()
        after()
        if way in ("take_over", "key_must_wait"):
            await accounts.look_again()
            went = w.went_to()
        elif way == "place_left_behind":
            try:
                went = w._named(await ak.place_left_behind(w.service, w.me))
            except ak.AccountsUnclear:
                went = "held"
        else:
            went = w._named(await ak.slot_in_place_of_login(w.service))

    assert went == expected


@pytest.mark.parametrize("evidence", ["reading", "report", "ledger", "tried"])
async def test_row36_each_thing_known_of_a_codex_account_is_dropped(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, evidence: str,  # noqa: F811
) -> None:
    """Any one of them left alone would keep the run from trying the account
    again, with no way out: only the active codex account is read."""
    w = World(accounts, "codex", monkeypatch)
    w.no_reading(w.other)
    if evidence == "reading":
        w.h.exhausted_reading("codex", w.other)
    elif evidence == "report":
        _confirmed(w, w.other, 3600)
    elif evidence == "ledger":
        w.h.headroom_reading("codex", w.other, used=90, fetched_at=w.h.clock.now() - 60)
        w.h.ledger.observe("codex", w.other, w.h.usage.account_snapshots["codex"][w.other],
                           now=w.h.clock.now() - 60)
        w.h.ledger.mark_exhausted("codex", w.other, w.h.clock.now(), w.h.clock.now() + 3600,
                                  window_kind="session", reset_precision="exact")
        w.no_reading(w.other)
        assert w.service._ledger_vetoes("codex", [w.other], {}) == {w.other}, "it does count before the sign-in"
    else:
        row8(w)
    w.signs_in(login_profile_id=w.other)
    assert await w.key_must_wait() == "held"
    look = f"look:{accounts.incident.id}"
    w.service._disarm_timer(look)

    await w.sign_in_pane_closes()
    assert look in w.service._timers, "the run looks again"
    w.h.clock.advance(quota_failover.LOOK_AGAIN_S)
    w.service._disarm_timer(look)
    await w.service.tick(look)

    assert w.went_to() == "login"


@pytest.mark.parametrize("started", ["before the sign-in was over", "since", "not known"])
async def test_a_pane_from_before_the_sign_in_does_not_say_that_the_new_login_ran_out(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, started: str,  # noqa: F811
) -> None:
    """Its CLI may still run on the login from before."""
    w = World(accounts, "claude", monkeypatch)
    w.signs_in(login_profile_id=w.other)
    await w.sign_in_pane_closes()
    w.h.clock.advance(400)  # well past the time in which a pane that starts repeats old text
    term = w.h.pane(w.h.session(), "t2", "claude", "p2", pin=w.other)
    term.metadata.update(profile_id=w.other, requested_profile_id=w.other)
    if started != "not known":
        term.started_monotonic = time.monotonic() - (600 if started.startswith("before") else 300)
    app._record_pane_activity("p2", "turn_complete", SESSION, detail="api_error", source="log",
                              event_wall=w.h.clock.now())
    await w.service.set_policy("notify")
    marked: list = []
    mark = w.h.ledger.mark_exhausted
    monkeypatch.setattr(w.h.ledger, "mark_exhausted", lambda *a, **k: marked.append(a) or mark(*a, **k))

    await w.service.report(w.h.report_payload(
        "claude", "p2", source="cli-text", text=SESSION, reset_precision="exact"), _slot_id=w.other)

    assert w.service.known_spent("claude", w.other) is (started == "since")
    assert bool(marked) is (started == "since")


# ── When it is over ──────────────────────────────────────────────────────────


async def test_the_login_the_pane_left_is_taken_over_before_the_account_counts_again(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "codex", monkeypatch)
    seen: list = []

    async def collect(agent_key: str, slot: str) -> None:
        w.h.clock.advance(5)
        seen.append((agent_key, slot, w.service.signing_in(agent_key, slot)))

    monkeypatch.setattr(usage_service, "collect_sign_in", collect)
    epoch = w.h.usage._agent_epochs.get("codex", 0)
    w.signs_in(login_profile_id=w.other)
    await w.sign_in_pane_closes()

    assert seen == [("codex", w.other, True)], "still being signed in to meanwhile"
    assert not w.service.signing_in("codex", w.other)
    assert w.service._known_since("codex", w.other) == w.h.clock.now(), "not from when the pane closed"
    assert w.h.usage._agent_epochs["codex"] == epoch + 1, "a reading under way is dropped"
    assert w.refreshed == [("codex", w.other)]


async def test_a_codex_login_nobody_watched_any_more_is_taken_over_when_its_pane_closes(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """The watch gives up after ten minutes, and with quota display off nothing
    else looks."""
    w = World(accounts, "codex", monkeypatch)
    home = accounts.vault.login_home_path("codex", w.other)
    home.mkdir(parents=True)
    w.signs_in(login_profile_id=w.other)
    secret = _Codex._login("new")
    (home / "auth.json").write_text(secret, encoding="utf-8")
    later = time.time() + 60
    os.utime(home / "auth.json", (later, later))
    await w.sign_in_pane_closes()

    assert accounts.vault.read_slot("codex", w.other).secret == secret
    assert w.h.usage.unread[("codex", w.other)], "its reading is of the login before"
    assert not home.exists() and not w.service.signing_in("codex", w.other)


async def test_an_empty_login_folder_does_not_hold_the_key_back_for_good(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """The user closed the sign-in pane without signing in."""
    w = World(accounts, "codex", monkeypatch)
    accounts.vault.login_home_path("codex", w.other).mkdir(parents=True)
    w.signs_in(login_profile_id=w.other)
    await w.sign_in_pane_closes()
    w.reads(w.other, False)

    assert await w.key_must_wait() == "key"


async def test_a_login_that_cannot_be_taken_over_is_tried_again_and_told_about_once(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    tries, broken = [], [True]

    async def collect(agent_key: str, slot: str) -> None:
        tries.append(slot)
        if broken:
            raise OSError("locked")

    monkeypatch.setattr(usage_service, "collect_sign_in", collect)
    w.signs_in(login_profile_id=w.other)
    assert await w.take_over() == "held"
    await asyncio.sleep(0.01)
    told = len(w.h.events_of("quota_failover.stuck"))
    await w.sign_in_pane_closes()

    for _ in range(10):
        assert w.service.signing_in("claude", w.other)
        assert [key for key in w.service._timers if key == "sign-ins"] == ["sign-ins"], "one timer, not one a try"
        await accounts.look_again()
        await w.settled()
        w.service._disarm_timer("sign-ins")
        await w.service.tick("sign-ins")
        await w.settled()

    assert len(tries) > 10 and w.went_to() == "held"
    assert told == 1 == len(w.h.events_of("quota_failover.stuck")), "told once, not at every try"

    broken.clear()
    await w.service.tick("sign-ins")
    await w.settled()
    assert not w.service.signing_in("claude", w.other)


async def test_two_sign_in_panes_of_one_account_are_both_waited_for(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    w.signs_in("first", login_profile_id=w.other)
    w.signs_in("second", account_dir_login=True, profile_id=w.other)

    await w.sign_in_pane_closes("first")
    assert w.service.signing_in("claude", w.other)
    await w.sign_in_pane_closes("second")
    assert not w.service.signing_in("claude", w.other)


async def test_a_window_that_reloads_does_not_end_the_sign_in(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """No window owns the terminal meanwhile, but it is still there."""
    w = World(accounts, "claude", monkeypatch)
    w.signs_in(login_profile_id=w.other)
    assert w.h.owners == {}

    assert await w.take_over() == "held"
    assert w.service.signing_in("claude", w.other)


# ── What was known before Navide started ─────────────────────────────────────


def _restarts(w: World, *, waits: bool = False) -> None:
    """Navide closed and started again: the accounts show what they last read,
    and nothing else of before is left. The active account reads out at once.
    ``waits``: new readings are waited for as in the app."""
    w.h.clock.advance(60)
    w.h.usage.unread.update(
        ((agent, slot), False) for agent, slots in w.h.usage.account_snapshots.items() for slot in slots)
    w.service = w.h.service = quota_failover.QuotaFailoverService(w.h.db, now=w.h.clock.now)
    w.patch.setattr(app, "quota_failover", w.service)
    if not waits:
        w.patch.setattr(w.service, "_reread_first", lambda *_a: False)
    w.reads(w.me, False)


@pytest.mark.parametrize("way", EXITS)
@pytest.mark.parametrize("then", ["nothing new", "out again"])
async def test_an_account_that_was_out_before_the_start_is_not_known_to_be_out(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, way: str, then: str,  # noqa: F811
) -> None:
    """It may have been signed in to with another login since, also by an
    older version. Tried before the key where a run switches accounts."""
    w = World(accounts, "codex" if way == "key_must_wait" else "claude", monkeypatch)
    _restarts(w)
    if then == "out again":
        w.reads(w.other, False)

    assert await getattr(w, way)() == ("key" if then == "out again" else FIRST_TRIED[way])


@pytest.mark.parametrize("way", ["take_over", "key_must_wait"])
async def test_it_is_tried_once_a_start(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, way: str,  # noqa: F811
) -> None:
    w = World(accounts, "codex" if way == "key_must_wait" else "claude", monkeypatch)
    _restarts(w)
    w.service._gone_to.add((w.agent, w.other))

    assert await getattr(w, way)() == "held"
    await asyncio.sleep(0.01)
    assert _held(w) == [("", [w.other])], "and the user is told"


async def test_a_codex_account_tried_last_that_is_out_too_stops_the_run_without_the_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "codex", monkeypatch)
    _restarts(w)
    assert await w.key_must_wait() == "login"
    assert ("codex", w.other) in w.service._gone_to, "counted by the switch itself"

    w.reads(w.other, False)
    w.h.clock.advance(quota_failover.AUTO_MIN_GAP_S + 1)
    await w.service.report(w.h.report_payload("codex", "", idempotency_key="again"), _slot_id=w.other)
    await asyncio.sleep(0.01)

    assert w.went_to() == "login"
    assert w.h.events_of("quota_failover.stuck"), "and the user is told"


async def test_without_a_key_open_to_it_the_ranking_is_what_it_was(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    _restarts(w)
    await w.service.set_policy("auto")
    after = await w.service.candidates("claude")
    w.h.usage.unread.clear()

    assert after == await w.service.candidates("claude")
    assert next(row for row in after if row["slotId"] == w.other)["excluded"] == "exhausted"

    w.h.usage.unread[("claude", w.other)] = False
    await _open_to_automatic_switching(accounts)
    offered = next(row for row in await w.service.candidates("claude") if row["slotId"] == w.other)
    assert offered["excluded"] is None and offered["lastTry"]


async def test_an_account_with_quota_goes_before_the_one_tried_last(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    _restarts(w)
    await _open_to_automatic_switching(accounts)
    w.h.headroom_reading("claude", DEFAULT_SLOT_ID)
    real = w.service._login_state
    monkeypatch.setattr(w.service, "_login_state",
                        lambda agent_key, slot: "ok" if slot == DEFAULT_SLOT_ID else real(agent_key, slot))

    rows = {row["slotId"]: row["excluded"] for row in await w.service.candidates("claude")}

    assert rows[DEFAULT_SLOT_ID] is None and rows[w.other] == "exhausted"


async def test_a_reading_is_waited_for_before_the_user_is_told_and_not_for_ever(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    _restarts(w, waits=True)
    row8(w)  # switched to before, and not read since
    assert await w.take_over() == "held"
    await asyncio.sleep(0.01)
    assert _held(w) == [], "being read: nothing to tell yet"

    wait = f"reread:{accounts.incident.id}"
    assert wait in w.service._timers
    w.h.clock.advance(quota_failover.REREAD_BEFORE_KEY_S + 1)  # the read hangs
    w.service._disarm_timer(wait)
    await w.service.tick(wait)
    await asyncio.sleep(0.01)

    assert w.went_to() == "held" and _held(w) == [("", [w.other])]


async def test_an_account_tried_last_is_read_first(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    _restarts(w, waits=True)
    assert await w.take_over() == "held"
    assert ("claude", w.other) in w.refreshed or w.service.incidents[accounts.incident.id].rereading

    w.reads(w.other, False)
    wait = f"reread:{accounts.incident.id}"
    w.service._disarm_timer(wait)
    await w.service.tick(wait)

    assert w.went_to() == "key", "read as out: it need not be tried"


@pytest.mark.parametrize("since", ["the start", "the sign-in"])
@pytest.mark.parametrize("minutes", [4, 9])
@pytest.mark.parametrize("written", ["before", "after"])
async def test_an_old_error_a_resumed_pane_prints_again_is_no_word_of_the_cli(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, since: str, minutes: int, written: str,  # noqa: F811
) -> None:
    """Past the three minutes in which a pane that starts is not believed, and
    within the ten in which its log may be about the same message."""
    w = World(accounts, "claude", monkeypatch)
    old = w.h.clock.now()
    if since == "the start":
        _restarts(w)
        old = w.service._started_at - 1
    else:
        w.signs_in(login_profile_id=w.other)
        await w.sign_in_pane_closes()
    w.h.clock.advance(minutes * 60)
    term = w.h.pane(w.h.session(), "t2", "claude", "p2", pin=w.other)
    term.metadata.update(profile_id=w.other, requested_profile_id=w.other)
    term.started_monotonic = time.monotonic() - (minutes * 60 - 0.5)
    app._record_pane_activity("p2", "turn_complete", SESSION, detail="api_error", source="log",
                              event_wall=old if written == "before" else w.h.clock.now())
    assert w.h.clock.now() - old < quota_failover.STRUCTURED_MATCH_WINDOW_S, "not refused for its age"
    await w.service.set_policy("notify")

    await w.service.report(
        w.h.report_payload("claude", "p2", source="cli-text", text=SESSION), _slot_id=w.other)

    assert w.service.known_spent("claude", w.other) is (written == "after")


async def test_a_reading_stamped_ahead_by_a_clock_that_was_fast_stays_from_before(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    now = w.h.clock.now()
    w.h.clock.advance(1800)
    w.h.exhausted_reading("claude", w.other, resets_in=86400)
    w.h.clock.advance(now - w.h.clock.now())
    _restarts(w)
    w.h.clock.advance(3600)

    assert w.service._slot_tier("claude", w.other) == "exhausted"
    assert not w.service.known_spent("claude", w.other)


async def test_with_quota_reading_off_the_built_in_account_holds_the_key_back(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """Nobody can tell then whether it was ever signed in to. The notice says
    what to turn on, not to sign in to an account the user never had."""
    w = World(accounts, "claude", monkeypatch)
    accounts.store.delete(w.other)
    _restarts(w)
    monkeypatch.setattr(w.h.usage, "enabled", False)
    row22(w)

    assert await w.take_over() == "held"
    await asyncio.sleep(0.01)
    assert _held(w) == [("reads-off", [DEFAULT_SLOT_ID])]


@pytest.mark.parametrize("way", ["take_over", "key_must_wait"])
@pytest.mark.parametrize("row,why", [("row15", "signed-out"), ("row13", "")])
async def test_one_nobody_can_read_after_the_start_is_named(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, row: str, why: str, way: str,  # noqa: F811
) -> None:
    w = World(accounts, "codex" if way == "key_must_wait" else "claude", monkeypatch)
    ROWS[row][0](w)
    _restarts(w)
    try:
        assert await getattr(w, way)() == "held"
        await asyncio.sleep(0.01)
    finally:
        if w.locked is not None:
            w.locked.chmod(0o700)

    assert _held(w) == [(why, [w.other])]


def test_a_login_not_taken_over_yet_holds_the_key_back_for_the_account_in_use_too(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """Left from before a restart, when no sign-in pane is known any more."""
    w = World(accounts, "claude", monkeypatch)
    row = {"slotId": w.me, "excluded": "current", "loginState": "login-pending", "tier": "unknown"}

    assert ak._not_known_out(w.service, "claude", [row], (w.me,)) == [w.me]
    assert ak._not_known_out(w.service, "claude", [{**row, "loginState": "ok"}], (w.me,)) == []


async def test_a_finished_sign_in_lets_only_the_same_cli_use_its_key_again(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "codex", monkeypatch)
    w.signs_in(login_profile_id=w.other)
    assert await w.key_must_wait() == "held"
    run = accounts.incident
    assert run.login_only and run.looked

    w.service.look_soon("claude")
    assert run.login_only and run.looked
    w.service.look_soon()  # not known whose sign-in it was
    assert run.login_only and run.looked
    w.service.look_soon("codex")
    assert not run.login_only and not run.looked


async def test_readings_under_way_are_dropped_and_a_new_one_is_asked_for(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    before = w.h.usage._switch_epoch

    w.h.usage.drop_reads("claude", w.other)

    assert w.h.usage._switch_epoch == before + 1
    assert w.refreshed == [("claude", w.other)]


# ── What the notice says ─────────────────────────────────────────────────────


def _held(w: World) -> list[tuple[str, list[str]]]:
    return [(e["payload"]["heldWhy"], e["payload"]["heldSlotIds"]) for e in w.h.events_of("quota_failover.stuck")]


@pytest.mark.parametrize("who", ["other", "me", "built-in"])
async def test_the_notice_names_the_account_being_signed_in_to(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, who: str,  # noqa: F811
) -> None:
    """Also one left open after the sign-in failed."""
    w = World(accounts, "claude", monkeypatch)
    slot = DEFAULT_SLOT_ID if who == "built-in" else getattr(w, who)
    w.signs_in(login_profile_id=slot)

    assert await w.take_over() == "held"
    await asyncio.sleep(0.01)

    assert _held(w) == [("signing-in", [slot])]


async def test_a_sign_in_that_began_after_the_stop_is_named_in_the_next_notice(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    row16(w)
    assert await w.take_over() == "held"
    w.signs_in(login_profile_id=w.me)

    w.service._notify_stuck(accounts.incident, "no-candidate", w.h.clock.now(), final=False)
    await asyncio.sleep(0.01)

    assert _held(w) == [("signed-out", [w.other]), ("signing-in", [w.me])]


@pytest.mark.parametrize("row,why", [("row14", "signed-out"), ("row16", "signed-out"), ("row12", "")])
async def test_the_notice_tells_signed_out_from_unreadable(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, row: str, why: str,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    ROWS[row][0](w)
    try:
        assert await w.take_over() == "held"
        await asyncio.sleep(0.01)
    finally:
        if w.locked is not None:
            w.locked.chmod(0o700)

    assert _held(w) == [(why, [w.other])]


@pytest.mark.parametrize("row,why", [
    ("row8", "reads-off"), ("row12", "reads-off"), ("row16", "signed-out"), ("row28", "signing-in")])
async def test_with_quota_reading_off_the_notice_says_so_unless_a_sign_in_is_what_is_missing(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, row: str, why: str,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    ROWS[row][0](w)
    monkeypatch.setattr(w.h.usage, "enabled", False)
    try:
        assert await w.take_over() == "held"
        await asyncio.sleep(0.01)
    finally:
        if w.locked is not None:
            w.locked.chmod(0o700)

    # The built-in account holds the key back too (row 17 needs reading on).
    said, named = _held(w)[-1]
    assert said == why
    assert set(named) == ({DEFAULT_SLOT_ID, w.other} if why == "reads-off" else {w.other})


async def test_with_quota_reading_off_and_nothing_holding_the_key_back_nothing_is_said_of_it(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    monkeypatch.setattr(w.h.usage, "enabled", False)
    await w.service.set_policy("auto")
    await w._runs_out()
    await asyncio.sleep(0.01)

    assert w.went_to() == "held" and [why for why, _ in _held(w)] == [""]


async def test_nothing_is_said_of_a_sign_in_when_no_key_is_open_to_automatic_switching(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    w.signs_in(login_profile_id=w.other)
    await w.service.set_policy("auto")
    await w._runs_out()
    await asyncio.sleep(0.01)

    assert [why for why, _ in _held(w)] == [""]


# ── The CLI says it ran out while its account's reading still shows quota ────


@pytest.mark.parametrize("ahead", [False, True])
async def test_a_limit_told_ahead_of_the_reading_leaves_the_key_as_it_was(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, ahead: bool,  # noqa: F811
) -> None:
    """No other login has quota: nothing is left of the report, and every step
    to the key is the same with it as without it. Running panes, new ones and
    those that leave the account, and new readings that do not come."""
    w = World(accounts, "claude", monkeypatch)
    _asks_for_new_readings(w)
    w.accounts.store.set_pane_default("claude", w.key, automatic=True)
    await _open_to_automatic_switching(accounts)
    if ahead:
        await _refused_without_a_trace(w)

    async def new_panes() -> set[str]:
        return {await ak.slot_in_place_of_login(w.service, spent) for spent in ("", w.me)}

    assert await new_panes() == {""}, "still 96 %"
    await _reads_spent(w)
    assert set(accounts.incident.rereading) == {w.other} and not accounts.incident.early
    assert await new_panes() == {""}
    w.h.clock.advance(quota_failover.REREAD_BEFORE_KEY_S + 1)
    timer = f"reread:{accounts.incident.id}"
    w.service._disarm_timer(timer)
    await w.service.tick(timer)
    assert accounts.incident.reason == "no-candidate" and accounts.moved == []
    assert await new_panes() == {""}, "no answer came"
    w.reads(w.other, False)
    w.service.observe_usage("claude", w.other, w.h.usage.account_snapshots["claude"][w.other])
    assert await new_panes() == {w.key}
    await accounts.look_again()
    assert [paid for _slot, _panes, paid in accounts.moved] == [True]


@pytest.mark.parametrize("ahead", [False, True])
async def test_a_limit_told_ahead_leaves_the_panes_as_they_were_after_the_user_took_the_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, ahead: bool,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    _asks_for_new_readings(w)
    await _open_to_automatic_switching(accounts)
    if ahead:
        await _refused_without_a_trace(w)
    w.accounts.store.set_default("claude", w.key)
    if ahead:
        await _refused_without_a_trace(w)

    assert await ak.slot_off_spent_account(w.service, w.me) == w.me
    w.reads(w.me, False)
    assert await ak.slot_off_spent_account(w.service, w.me) == w.me, "the other login is not known to be out"
    w.reads(w.other, False)
    assert await ak.slot_off_spent_account(w.service, w.me) == w.key


async def test_a_limit_told_ahead_of_the_reading_goes_to_a_login_with_quota(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    w.h.headroom_reading("claude", w.other)
    w.h.headroom_reading("claude", w.me, used=96)
    w.h.clock.advance(65)
    _me_says_ahead(w)
    assert await w.take_over() == "login"
    assert not accounts.incident.early and ("claude", w.me) in w.service._ran_out
    assert not w.service.known_spent("claude", w.me), "a key still waits for its reading"


@pytest.mark.parametrize("evidence", [
    "nothing", "a hook", "another error", "one model", "another turn", "a turn before the reading"])
async def test_an_old_reading_alone_moves_nobody_off_an_account(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, evidence: str,  # noqa: F811
) -> None:
    """The other login has quota, and the pane's own log does not hold the
    limit as the end of that turn: the account may well have quota left."""
    w = World(accounts, "claude", monkeypatch)
    w.h.headroom_reading("claude", w.other)
    w.h.headroom_reading("claude", w.me, used=96)
    w.h.clock.advance(65)
    _me_says_ahead(w)
    now = w.h.clock.now()
    if evidence in ("nothing", "a hook"):
        app._record_pane_activity("p1", "turn_complete", "done", source="log", event_wall=now)
    if evidence == "a hook":
        app._record_pane_activity("p1", "turn_complete", "", detail="hook:stop_failure", source="hook")
    text = {"another error": "API Error: Connection error.", "one model": SESSION.replace("session", "Opus")}
    if evidence in text:
        app._record_pane_activity(
            "p1", "turn_complete", text[evidence], detail="api_error", source="log", event_wall=now)
    if evidence == "another turn":
        app._record_pane_activity("p1", "turn_complete", SESSION, detail="api_error", source="log", event_wall=now - 30)
    if evidence == "a turn before the reading":
        w.h.clock.advance(5)
        w.h.headroom_reading("claude", w.me, used=96)
    await _open_to_automatic_switching(accounts)

    with pytest.raises(quota_failover.FailoverRefused) as refused:
        await w._runs_out()
    assert refused.value.code == "READING_FIRST"
    assert w.went_to() == "held" and not w.service.incidents


async def test_a_switch_ahead_of_the_reading_that_fails_leaves_the_rest_to_the_reading(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w = World(accounts, "claude", monkeypatch)
    w.h.headroom_reading("claude", w.other)
    w.h.headroom_reading("claude", w.me, used=96)
    w.h.clock.advance(65)
    _me_says_ahead(w)
    with monkeypatch.context() as patch:
        async def refused(*_a: object, **_k: object) -> None:
            raise quota_failover.FailoverRefused("CANDIDATE_EXCLUDED", "ran out meanwhile")

        patch.setattr(w.service, "begin_switch", refused)
        assert await w.take_over() == "held"
    await asyncio.sleep(0.01)
    assert not accounts.incident.open and w.refreshed == [] and "take_over" not in w.asked
    assert ("claude", w.me) not in w.service._ran_out and w.h.events_of("quota_failover.stuck") == []

    w.reads(w.other, False)
    await _reads_spent(w)
    assert w.went_to() == "key", "the run that reading opened"


@pytest.mark.parametrize("why", ["audit-write-failed", "target-exhausted"])
async def test_a_switch_ahead_of_the_reading_that_fails_at_the_swap_is_over(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, why: str,  # noqa: F811
) -> None:
    """The switch cannot be written down, or the login turns out to be spent
    once the panes were asked. (A claude switch writes no credentials, so that
    write cannot fail: CONFIG_DIR_SWITCH_AGENTS.)"""
    w = World(accounts, "claude", monkeypatch)
    w.h.headroom_reading("claude", w.other)
    w.h.headroom_reading("claude", w.me, used=96)
    w.h.clock.advance(65)
    _me_says_ahead(w)
    reached: list[str] = []
    with monkeypatch.context() as patch:
        if why == "audit-write-failed":
            record = w.service.store.record

            def broken(tx: quota_failover.Transaction, **how: float) -> None:
                if tx.state == "swapping":
                    reached.append("write")
                    raise OSError("disk full")
                record(tx, **how)

            patch.setattr(w.service.store, "record", broken)
        else:
            eligible = w.service._require_eligible

            async def spent(agent_key: str, to_slot: str, **how: object) -> None:
                if how.get("allow_tried"):
                    reached.append("check")
                    w.h.exhausted_reading("claude", w.other)
                await eligible(agent_key, to_slot, **how)

            patch.setattr(w.service, "_require_eligible", spent)
        assert await w.take_over() == "held"
    await asyncio.sleep(0.01)
    run = accounts.incident
    assert len(reached) == 1 and len(run.transaction_ids) == 1
    assert (run.open, run.state, run.reason) == (False, "notify-stopped", why)
    assert w.refreshed == [] and "take_over" not in w.asked
    assert ("claude", w.me) not in w.service._ran_out and w.h.events_of("quota_failover.stuck") == []

    w.reads(w.other, False)
    await _reads_spent(w)
    assert w.went_to() == "key", "the run that reading opened"


async def test_a_switch_ahead_of_the_reading_that_the_user_cancels_stays_cancelled(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """Neither another pane at the limit nor the reading of 100 % starts it
    again, and with the other login out too no key is used."""
    w = World(accounts, "claude", monkeypatch)
    w.h.headroom_reading("claude", w.other)
    w.h.headroom_reading("claude", w.me, used=96)
    w.h.clock.advance(65)
    _open_on_a(accounts, "p1")
    _me_says_ahead(w)
    await w.take_over()
    run = accounts.incident
    [tx_id] = run.transaction_ids
    assert run.early and w.service.transactions[tx_id].open

    await w.service.cancel(tx_id)
    assert (run.open, run.state, run.reason) == (True, "notify-stopped", "user-cancelled")

    now = w.h.clock.now()
    app._record_pane_activity("p2", "turn_complete", SESSION, detail="api_error", source="log", event_wall=now)
    again, created = await w.service.report(w.h.report_payload(
        "claude", "p2", source="cli-text", text=SESSION, window_kind=None,
        errored_at=datetime.fromtimestamp(now, timezone.utc).isoformat()), _slot_id=w.me)
    assert again is run and not created

    w.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    w.reads(w.other, False)
    w.reads(w.me, False)
    w.service.observe_usage("claude", w.me, w.h.usage.account_snapshots["claude"][w.me])
    for _ in range(20):
        await asyncio.sleep(0.005)
    assert list(w.service.incidents) == [run.id] and run.transaction_ids == [tx_id]
    assert (run.state, run.reason) == ("notify-stopped", "user-cancelled")
    assert w.went_to() == "held" and accounts.moved == []


@pytest.mark.usefixtures("key_used_past_0259")
@pytest.mark.parametrize("ahead", [False, True])
async def test_a_limit_told_ahead_leaves_a_pane_left_behind_where_it_was(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, ahead: bool,  # noqa: F811
) -> None:
    """``move_left_behind``: the user took the key, and pane p1 is still on A."""
    w = World(accounts, "claude", monkeypatch)
    await _left_on_a_after_the_user_took_the_key(accounts)
    w.no_reading(w.other)
    await _switch_is_over(accounts)
    if ahead:
        await _refused_without_a_trace(w)
    await accounts.look_again()
    assert accounts.moved == [], "the other login is not known to be out"

    w.reads(w.other, False)
    if ahead:
        await _refused_without_a_trace(w)
    await accounts.look_again()
    assert accounts.moved == [(w.key, ["p1"], True)]


@pytest.mark.usefixtures("key_used_past_0259")
async def test_a_run_ahead_of_the_reading_goes_on_like_any_other_once_that_reads_spent(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """It waits for a busy pane; the other login runs out before it is free."""
    w = World(accounts, "claude", monkeypatch)
    w.h.headroom_reading("claude", w.other)
    w.h.headroom_reading("claude", w.me, used=96)
    w.h.clock.advance(65)
    _me_says_ahead(w)

    async def waits(*_a: object, **_k: object) -> None:
        next(iter(w.service.incidents.values())).state = "waiting-safe"

    monkeypatch.setattr(w.service, "begin_switch", waits)
    await w.take_over()
    run = accounts.incident
    assert run.early and run.open

    w.reads(w.other, False)
    await _reads_spent(w)
    assert accounts.incident is run and run.open and not run.early
    run.state = "detected"
    await w.service._go_on(run)
    assert w.went_to() == "key"


def _me_says_ahead(w: World) -> None:
    now = w.h.clock.now()
    w.says = {"window_kind": None, "errored_at": datetime.fromtimestamp(now, timezone.utc).isoformat()}
    app._record_pane_activity("p1", "turn_complete", SESSION, detail="api_error", source="log", event_wall=now)


def _asks_for_new_readings(w: World) -> None:
    """``me`` reads 96 %. The other login said on a screen that it ran out, and
    its reading is older: a run asks for a new one, and a key waits for it."""
    w.patch.setattr(
        w.service, "_reread_first", quota_failover.QuotaFailoverService._reread_first.__get__(w.service))
    w.patch.setattr(w.h.usage, "enabled", True, raising=False)
    now = w.h.clock.now()
    w.h.headroom_reading("claude", w.other, fetched_at=now - 60)
    w.service._note_ran_out("claude", w.other, now, now + 7200, None)
    w.h.headroom_reading("claude", w.me, used=96)
    w.h.clock.advance(65)


async def _refused_without_a_trace(w: World) -> None:
    def left() -> tuple:
        s = w.service
        return dict(s.incidents), dict(s._ran_out), dict(s._said_sure), {k for k, v in s._said.items() if v}, \
            set(s._timers), len(w.refreshed), len(w.h.events)

    before = left()
    _me_says_ahead(w)
    with pytest.raises(quota_failover.FailoverRefused) as refused:
        await w._runs_out()
    assert refused.value.code == "READING_FIRST"
    assert left() == before


async def _reads_spent(w: World) -> None:
    """The usage poll reads ``me`` at 100 %, which opens a run or joins one."""
    w.reads(w.me, False)
    w.service.observe_usage("claude", w.me, w.h.usage.account_snapshots["claude"][w.me])
    for _ in range(200):
        await asyncio.sleep(0.005)
        run = next((i for i in w.service.incidents.values() if i.open), None)
        if run is not None and (run.rereading or run.state != "detected"):
            w.accounts.incident = run
            return
    raise AssertionError("no run was opened")


# ── A run that went to a login when automatic switching was turned on ────────


async def test_a_pane_left_behind_goes_to_the_login_the_run_just_went_to(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """Turned on after the account ran out, automatic switching goes to the
    other login at once, which that run then counts as tried. A pane fixed to
    the spent account goes there too once the user makes the key active, on a
    current reading: not when the spacing of automatic switches has passed."""
    w = World(accounts, "claude", monkeypatch)
    row1(w)
    await w._already_ran_out()
    assert w.went_to() == "login"
    w.accounts.store.set_default("claude", w.key)
    w.reads(w.other, True)
    assert w._named(await ak.place_left_behind(w.service, w.me)) == "login"


@pytest.mark.parametrize("other_spent", [False, True])
async def test_a_tried_account_never_takes_a_pane_left_behind_to_the_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, other_spent: bool,  # noqa: F811
) -> None:
    """The key is active and the run tried every account, the key too, each
    with a current reading of quota: only the login is offered, and only while
    it is not known to be out."""
    w = World(accounts, "claude", monkeypatch)
    row1(w)
    await w._already_ran_out()
    w.accounts.store.set_default("claude", w.key)
    w.reads(w.other, True)
    if other_spent:
        _confirmed(w, w.other, 3600)
    rows = [{"slotId": s, "tier": "fresh-headroom", "excluded": "tried", "loginState": "ok"} for s in (w.key, w.other)]

    async def unclear(*_a: object, **_k: object) -> None:
        raise ak.AccountsUnclear(rows)

    offered: list[str] = []
    ready_login = ak._ready_login

    def spied(candidates: list[dict]) -> str:
        offered.extend(str(row["slotId"]) for row in candidates)
        return ready_login(candidates)

    monkeypatch.setattr(ak, "_folder_login_with_quota", unclear)
    monkeypatch.setattr(ak, "_ready_login", spied)
    try:
        went = w._named(await ak.place_left_behind(w.service, w.me))
    except ak.AccountsUnclear:
        went = "held"
    assert w.key not in offered
    assert went == ("held" if other_spent else "login")


async def test_a_pane_left_behind_does_not_go_to_a_tried_login_that_just_ran_out(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """The run went to the other login, which then said it ran out too, its
    reset not known and no new reading yet: the pane left behind stays."""
    w = World(accounts, "claude", monkeypatch)
    row1(w)
    await w._already_ran_out()
    w.accounts.store.set_default("claude", w.key)
    w.reads(w.other, True)
    w.service._note_ran_out("claude", w.other, w.h.clock.now(), None, None)
    try:
        went = w._named(await ak.place_left_behind(w.service, w.me))
    except ak.AccountsUnclear:
        went = "held"
    assert went == "held"


async def test_a_new_pane_does_not_start_on_a_tried_login_that_just_ran_out(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """The same for a pane that starts: a login the run tried, with an earlier
    reading of quota, that said it ran out since is not started on."""
    w = World(accounts, "claude", monkeypatch)
    row1(w)
    await _open_to_automatic_switching(w.accounts)
    w.accounts.store.set_pane_default("claude", w.key, automatic=True)
    _confirmed(w, w.me, 3600)
    w.reads(w.other, True)
    w.service._note_ran_out("claude", w.other, w.h.clock.now(), None, None)
    signs = await asyncio.to_thread(w.service.login_signs)
    rows = [{"slotId": w.other, "tier": "fresh-headroom", "excluded": "tried", "loginState": "ok"}]

    async def tried_other(*_a: object, **_k: object) -> tuple:
        return signs, [dict(row) for row in rows]

    monkeypatch.setattr(w.service, "candidates_for_start", tried_other)
    assert await ak.slot_in_place_of_login(w.service) == ""
