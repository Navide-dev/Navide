"""A cloud copy that does not open here is not a delete.

Two computers of one account, each with a sync key of its own, meet on one
item. They live in one process: each has its own key ring (a keyring
namespace), store and local items, and ``on()`` picks whose ring is used.
"""

from __future__ import annotations

import pytest

from agent_team_backend import (
    app, device_crypto, server_link, sync_engine, sync_keyring, sync_scopes, trust_store,
)

from .test_sync_engine import Device, DictScope, FakeMcpStore, FakeServer


class _Settings:
    def __init__(self, doc: dict | None = None) -> None:
        self.doc = dict(doc or {})

    def get(self) -> dict:
        return dict(self.doc)

    def set(self, updates: dict) -> dict:
        self.doc.update(updates)
        return dict(updates)


class Computer(Device):
    def __init__(self, tmp_path, server: FakeServer, name: str, adapter, ring: str = "") -> None:
        super().__init__(tmp_path, server, name)
        self.ring = ring or name
        self.adapter = adapter
        self.engine.register(adapter)
        self.on()
        sync_keyring.ensure_account_key()

    def on(self) -> None:
        sync_keyring.bind(f"computer-{self.ring}")

    async def sync(self) -> dict:
        self.on()
        return await self.engine.sync(self.adapter.scope)

    def conflicts(self) -> list[dict]:
        self.on()
        return self.store.conflicts(self.adapter.scope)

    def resolve(self, item_id: str, keep: str) -> None:
        self.on()
        self.engine.resolve(self.adapter.scope, item_id, keep)


def _prompt(text: str, item_id: str = "x", default: bool = False) -> dict:
    return {"id": item_id, "name": item_id, "prompt": text, "isDefault": default}


async def _meet(tmp_path, *, one_key: bool = False):
    """A's x is in the cloud; B holds another x and has just met it."""
    server = FakeServer()
    a = Computer(tmp_path, server, "a", DictScope(items={"x": {"v": "a"}}))
    b = Computer(tmp_path, server, "b", DictScope(items={"x": {"v": "b"}}), ring="a" if one_key else "")
    await a.sync()
    await b.sync()
    return server, a, b


# ── recorded as unopened, never as a delete ──────────────────────────────────
async def test_a_copy_under_another_key_is_told_apart_from_a_delete(tmp_path):
    _server, _a, b = await _meet(tmp_path)
    [row] = b.conflicts()
    assert row["local"] == {"v": "b"}
    assert row["remoteUnreadable"] is True and row["remoteAbsent"] is False


async def test_keeping_a_copy_that_did_not_open_changes_nothing(tmp_path):
    server, _a, b = await _meet(tmp_path)
    before = dict(server.rows[("prompts", "x")])
    with pytest.raises(sync_engine.SyncError, match="cannot be opened"):
        b.resolve("x", sync_engine.KEEP_REMOTE)
    assert b.adapter.items == {"x": {"v": "b"}}
    assert [c["itemId"] for c in b.conflicts()] == ["x"]
    assert server.rows[("prompts", "x")] == before


async def test_keeping_the_local_copy_still_answers_it(tmp_path):
    server, a, b = await _meet(tmp_path)
    b.resolve("x", sync_engine.KEEP_LOCAL)
    assert (await b.sync())["pushed"] == 1
    assert server.rows[("prompts", "x")]["deviceId"] == "b" and b.conflicts() == []
    await a.sync()
    assert a.adapter.items == {"x": {"v": "a"}}


async def test_a_damaged_copy_is_not_a_delete_either(tmp_path):
    server, _a, b = await _meet(tmp_path, one_key=True)
    b.store.clear_conflict("prompts", "x")
    server.rows[("prompts", "x")]["body"] = "bm90IGFuIGVudmVsb3Bl"
    await b.sync()
    [row] = b.conflicts()
    assert row["remoteUnreadable"] is True
    with pytest.raises(sync_engine.SyncError):
        b.resolve("x", sync_engine.KEEP_REMOTE)
    assert b.adapter.items == {"x": {"v": "b"}}


async def test_a_copy_that_opens_is_still_shown_and_kept(tmp_path):
    _server, _a, b = await _meet(tmp_path, one_key=True)
    [row] = b.conflicts()
    assert row["remote"] == {"v": "a"} and row["remoteUnreadable"] is False
    b.resolve("x", sync_engine.KEEP_REMOTE)
    assert b.adapter.items == {"x": {"v": "a"}}


async def test_a_real_delete_can_still_be_taken(tmp_path):
    server = FakeServer()
    a = Computer(tmp_path, server, "a", DictScope(items={"x": {"v": 1}}))
    b = Computer(tmp_path, server, "b", DictScope(), ring="a")
    await a.sync()
    await b.sync()
    del a.adapter.items["x"]
    await a.sync()
    b.adapter.items["x"] = {"v": 2}
    await b.sync()
    [row] = b.conflicts()
    assert row["remote"] is None and row["remoteUnreadable"] is False
    b.resolve("x", sync_engine.KEEP_REMOTE)
    assert b.adapter.items == {} and b.conflicts() == []


# ── the two kinds whose local copy a delete removes ──────────────────────────
async def test_a_prompt_here_survives(tmp_path, monkeypatch):
    mine = [_prompt("default", "d", default=True), _prompt("from b")]
    settings = _Settings({sync_scopes.PROMPT_SKILLS_KEY: mine})
    monkeypatch.setattr(app, "ui_settings_store", settings)
    monkeypatch.setattr(sync_scopes, "_settings", lambda: settings)
    server = FakeServer()
    await Computer(tmp_path, server, "a", DictScope(items={"x": _prompt("from a")})).sync()
    b = Computer(tmp_path, server, "b", sync_scopes.PromptsScope())
    await b.sync()
    with pytest.raises(sync_engine.SyncError):
        b.resolve("x", sync_engine.KEEP_REMOTE)
    assert settings.doc[sync_scopes.PROMPT_SKILLS_KEY] == mine


async def test_an_mcp_server_here_survives(tmp_path, monkeypatch):
    mine = [{"name": "one", "command": "made-up", "args": ["b"], "env": {"ONLY_HERE": "1"}}]
    store = FakeMcpStore([dict(s) for s in mine])
    settings = _Settings()
    monkeypatch.setattr(app, "mcp_settings_store", store)
    monkeypatch.setattr(sync_scopes, "_settings", lambda: settings)
    server = FakeServer()
    theirs = {"i:one": {"name": "one", "command": "made-up", "args": ["a"]}}
    await Computer(tmp_path, server, "a", DictScope("mcp", theirs)).sync()
    b = Computer(tmp_path, server, "b", sync_scopes.McpScope())
    await b.sync()
    assert [c["itemId"] for c in b.conflicts()] == ["i:one"]
    with pytest.raises(sync_engine.SyncError):
        b.resolve("i:one", sync_engine.KEEP_REMOTE)
    assert store.servers == mine


# ── a notice makes no key for a scope that is off here ───────────────────────
def _link(monkeypatch, *, on: tuple[str, ...], pins: dict | None = None) -> server_link.ServerLink:
    settings = _Settings({sync_scopes.SCOPES_SETTING: {scope: True for scope in on}})
    monkeypatch.setattr(sync_scopes, "_settings", lambda: settings)
    monkeypatch.setattr(trust_store, "load", lambda: {"pins": pins or {}})
    link = server_link.ServerLink(connect=lambda url: None, config_loader=lambda: None)
    link._device_id = "b"
    return link


@pytest.mark.parametrize("scope", ["prompts", "mcp", "skills", "skill-files"])
@pytest.mark.parametrize("on", [(), ("memory",)])
async def test_a_notice_about_a_scope_that_is_off_makes_no_key(monkeypatch, scope, on):
    link = _link(monkeypatch, on=on)
    await link._on_sync_changed({"scope": scope, "cursor": 1})
    assert not sync_keyring.has_account_key()


async def test_the_key_of_the_first_computer_is_then_taken(monkeypatch):
    sync_keyring.bind("computer-a")
    sync_keyring.ensure_account_key()
    theirs = sync_keyring.active_key_id()
    sync_keyring.bind("computer-b")
    await _link(monkeypatch, on=())._on_sync_changed({"scope": "prompts", "cursor": 1})
    sync_keyring.bind("computer-a")
    wrapped = sync_keyring.wrap_for(
        recipient_public_key=device_crypto.public_key(), from_device="a", to_device="b"
    )
    sync_keyring.bind("computer-b")
    sync_keyring.accept_wrapped(wrapped, from_device="a", to_device="b")
    assert sync_keyring.active_key_id() == theirs


async def test_the_only_computer_still_makes_its_key_with_a_scope_on(monkeypatch):
    link = _link(monkeypatch, on=("prompts",))
    rounds: list[str] = []

    class _Engine:
        async def sync(self, scope: str) -> None:
            rounds.append(scope)

        async def sync_all(self) -> None:
            rounds.append("all")

    monkeypatch.setattr(link, "sync_engine", _Engine)
    await link._sync_all()
    assert sync_keyring.has_account_key() and rounds == ["all"]
    await link._on_sync_changed({"scope": "prompts", "cursor": 1})
    await link._on_sync_changed({"scope": "mcp", "cursor": 1})
    assert rounds == ["all", "prompts"]


# ── a clash an older build left: no key mark, a delete or not ────────────────
def _left_by_an_older_build(b: Computer) -> None:
    with b.store._db.transaction() as cur:
        cur.execute("UPDATE sync_conflicts SET remote_kid = ''")


def _count_pulls(b: Computer) -> list[dict]:
    seen: list[dict] = []
    forward = b.engine._request

    async def request(msg_type: str, payload: dict) -> dict:
        if msg_type == "sync.pull":
            seen.append(payload)
        return await forward(msg_type, payload)

    b.engine._request = request
    return seen


async def _deleted_elsewhere(tmp_path):
    """A deleted x, which B had edited: B is asked."""
    server = FakeServer()
    a = Computer(tmp_path, server, "a", DictScope(items={"x": {"v": 1}, "y": {"v": 1}}))
    b = Computer(tmp_path, server, "b", DictScope(), ring="a")
    await a.sync()
    await b.sync()
    del a.adapter.items["x"]
    await a.sync()
    b.adapter.items["x"] = {"v": 2}
    await b.sync()
    return server, a, b


async def test_before_the_first_round_nothing_is_deleted_for_it(tmp_path):
    """The first start after the update, or one without a connection."""
    for meet in (_meet, _deleted_elsewhere):
        (tmp_path / meet.__name__).mkdir()
        _server, _a, b = await meet(tmp_path / meet.__name__)
        _left_by_an_older_build(b)
        before = dict(b.adapter.items)
        assert b.conflicts()[0]["remoteUnreadable"] is True
        with pytest.raises(sync_engine.SyncError):
            b.resolve("x", sync_engine.KEEP_REMOTE)
        assert b.adapter.items == before and len(b.conflicts()) == 1


async def test_a_real_delete_is_confirmed_by_the_next_round_and_can_be_taken(tmp_path):
    server, _a, b = await _deleted_elsewhere(tmp_path)
    _left_by_an_older_build(b)
    rows = {k: dict(v) for k, v in server.rows.items()}
    await b.sync()
    [row] = b.conflicts()
    assert row["remote"] is None and row["remoteUnreadable"] is False
    assert server.rows == rows and b.adapter.items["x"] == {"v": 2}
    b.resolve("x", sync_engine.KEEP_REMOTE)
    assert "x" not in b.adapter.items and b.conflicts() == []


async def test_a_copy_under_another_key_is_read_once_more_and_stays_unread(tmp_path):
    _server, _a, b = await _meet(tmp_path)
    _left_by_an_older_build(b)
    seen = _count_pulls(b)
    await b.sync()
    assert len(seen) == 2 and seen[1]["limit"] == 1
    await b.sync()
    assert len(seen) == 3  # only the round's own
    assert b.conflicts()[0]["remoteUnreadable"] is True
    with pytest.raises(sync_engine.SyncError):
        b.resolve("x", sync_engine.KEEP_REMOTE)
    assert b.adapter.items == {"x": {"v": "b"}}


async def test_a_failed_read_leaves_the_clash_and_the_round_goes_on(tmp_path):
    _server, _a, b = await _deleted_elsewhere(tmp_path)
    _left_by_an_older_build(b)
    b.adapter.items["z"] = {"v": 3}
    forward = b.engine._request

    async def request(msg_type: str, payload: dict) -> dict:
        if payload.get("limit") == 1:
            raise TimeoutError
        return await forward(msg_type, payload)

    b.engine._request = request
    assert (await b.sync())["pushed"] == 1
    assert b.conflicts()[0]["remoteUnreadable"] is True and b.adapter.items["x"] == {"v": 2}
    b.engine._request = forward
    await b.sync()
    assert b.conflicts()[0]["remoteUnreadable"] is False


async def test_once_the_key_is_here_both_copies_are_shown(tmp_path):
    _server, a, b = await _meet(tmp_path)
    a.on()
    wrapped = sync_keyring.wrap_for(
        recipient_public_key=device_crypto.public_key(), from_device="a", to_device="b"
    )
    b.on()
    sync_keyring.forget_account_key()
    sync_keyring.accept_wrapped(wrapped, from_device="a", to_device="b")
    await b.sync()
    [row] = b.conflicts()
    assert (row["local"], row["remote"], row["remoteUnreadable"]) == ({"v": "b"}, {"v": "a"}, False)


async def test_a_copy_written_again_since_is_not_taken_for_a_delete(tmp_path):
    server, a, b = await _deleted_elsewhere(tmp_path)
    _left_by_an_older_build(b)
    a.adapter.items["y"] = {"v": 2}
    await a.sync()
    a.adapter.items["x"] = {"v": 9}
    await a.sync()
    await b.sync()
    assert b.conflicts()[0]["remoteUnreadable"] is True
    b.resolve("x", sync_engine.KEEP_LOCAL)
    await b.sync()  # refused by the server, and asked again with what is there now
    assert b.conflicts()[0]["remote"] == {"v": 9}
    assert server.rows[("prompts", "x")]["deviceId"] == "a"


async def test_an_answer_given_while_it_was_being_read_stands(tmp_path):
    _server, _a, b = await _deleted_elsewhere(tmp_path)
    _left_by_an_older_build(b)
    [(item_id, _wire, rev, mark)] = b.store.unread_conflicts("prompts")
    b.resolve("x", sync_engine.KEEP_LOCAL)
    b.store.settle_unread(
        "prompts", item_id, was=(rev, mark), remote=None, remote_kid=sync_engine._GONE
    )
    assert b.conflicts() == []


async def test_a_delete_not_signed_by_the_device_it_names_confirms_nothing(tmp_path):
    server, _a, b = await _deleted_elsewhere(tmp_path)
    _left_by_an_older_build(b)
    server.rows[("prompts", "x")]["sig"] = "forged"
    said = await b.sync()
    assert said["refused"] == ["x"]
    assert b.conflicts()[0]["remoteUnreadable"] is True
    with pytest.raises(sync_engine.SyncError):
        b.resolve("x", sync_engine.KEEP_REMOTE)
    assert b.adapter.items["x"] == {"v": 2}


async def test_a_copy_written_again_under_the_other_key_is_asked_about_twice(tmp_path):
    """As on 0.2.59: the answer was given about the older copy, so it does not
    replace the newer one; the clash is listed again first."""
    server, a, b = await _meet(tmp_path)
    _left_by_an_older_build(b)
    a.adapter.items["x"] = {"v": "a, later"}
    await a.sync()
    row = dict(server.rows[("prompts", "x")])
    await b.sync()
    b.resolve("x", sync_engine.KEEP_LOCAL)
    await b.sync()
    assert server.rows[("prompts", "x")] == row
    [again] = b.conflicts()
    assert again["remoteRev"] == row["rev"] and again["remoteUnreadable"] is True


async def test_one_refused_read_does_not_keep_the_next_from_being_confirmed(tmp_path):
    server = FakeServer()
    a = Computer(tmp_path, server, "a", DictScope(items={"x": {"v": 1}, "y": {"v": 1}}))
    b = Computer(tmp_path, server, "b", DictScope(), ring="a")
    await a.sync()
    await b.sync()
    a.adapter.items.clear()
    await a.sync()
    b.adapter.items.update({"x": {"v": 2}, "y": {"v": 2}})
    await b.sync()
    _left_by_an_older_build(b)
    first = b.store.unread_conflicts("prompts")[0]
    forward = b.engine._request

    async def request(msg_type: str, payload: dict) -> dict:
        if payload.get("limit") == 1 and payload["since"] == first[2] - 1:
            return {"ok": False, "error": {"code": "INTERNAL", "message": "no"}}
        return await forward(msg_type, payload)

    b.engine._request = request
    await b.sync()
    assert {c["itemId"]: c["remoteUnreadable"] for c in b.conflicts()} == {
        first[0]: True, ({"x", "y"} - {first[0]}).pop(): False,
    }


async def test_a_damaged_copy_is_not_read_again_every_round(tmp_path):
    server, _a, b = await _meet(tmp_path, one_key=True)
    b.store.clear_conflict("prompts", "x")
    body = server.rows[("prompts", "x")]["body"]
    server.rows[("prompts", "x")]["body"] = body[:-8] + ("AAAAAAA=" if body.endswith("=") else "AAAAAAAA")
    server.rows[("prompts", "x")]["sig"] = None  # nothing to check it against, so it is opened
    await b.sync()
    await b.sync()
    seen = _count_pulls(b)
    await b.sync()
    assert len(seen) == 1 and b.conflicts()[0]["remoteUnreadable"] is True


# ── "keep this one" answers as it did before any of this ─────────────────────
@pytest.mark.parametrize("meet", [_meet, _deleted_elsewhere])
@pytest.mark.parametrize("older", [False, True])
async def test_keep_this_one_is_unchanged(tmp_path, meet, older):
    """Green on 0.2.59 too: the same record, the same upload, nothing asked twice."""
    server, _a, b = await meet(tmp_path)
    if older:
        _left_by_an_older_build(b)
    mine, rev = dict(b.adapter.items), server.rows[("prompts", "x")]["rev"]
    b.resolve("x", sync_engine.KEEP_LOCAL)
    state = b.store.state("prompts", "x")
    assert (state.rev, state.synced_hash, state.deleted) == (rev, "", False)
    assert b.conflicts() == [] and b.adapter.items == mine
    assert (await b.sync())["pushed"] == 1
    row = server.rows[("prompts", "x")]
    assert (row["rev"], row["deviceId"], row["deleted"]) == (rev + 1, "b", 0)
    assert b.conflicts() == [] and b.adapter.items == mine


# ── the order people are told: sync on the first, pair, sync on the second ───
class _Pair:
    """Two computers whose links hand each other the key through the real
    request, offer and adopt steps. Pairing itself is a pin on each side."""

    def __init__(self, tmp_path, monkeypatch) -> None:
        self.server = FakeServer()
        self.pins: dict[str, dict] = {"a": {}, "b": {}}
        self.on: dict[str, bool] = {"a": False, "b": False}
        self.links: dict[str, server_link.ServerLink] = {}
        self.computers: dict[str, Computer] = {}
        self.here = "a"
        monkeypatch.setattr(server_link, "SYNC_KEY_WAIT_S", 0.3)
        monkeypatch.setattr(trust_store, "load", lambda: {"pins": dict(self.pins[self.here])})
        monkeypatch.setattr(trust_store, "pin_for", lambda device: self.pins[self.here].get(device))
        monkeypatch.setattr(sync_scopes, "enabled_scopes", lambda: {"prompts": self.on[self.here]})
        for name, other in (("a", "b"), ("b", "a")):
            computer = Computer.__new__(Computer)
            Device.__init__(computer, tmp_path, self.server, name)
            computer.ring = name
            computer.adapter = DictScope(items={f"{name}1": {"v": name}, "x": {"v": name}})
            computer.engine.register(computer.adapter)
            computer.engine._enabled = lambda _scope, name=name: self.on[name]
            link = server_link.ServerLink(connect=lambda url: None, config_loader=lambda: None)
            link._device_id, link._own_member = name, "m1"
            monkeypatch.setattr(link, "sync_engine", lambda computer=computer: computer.engine)
            # The round an adopted key starts is run by the test instead.
            monkeypatch.setattr(link, "_spawn", lambda coro: coro.close())
            monkeypatch.setattr(link, "_send_pair_frame", self._sender(name, other))
            self.computers[name], self.links[name] = computer, link

    def at(self, name: str) -> server_link.ServerLink:
        self.here = name
        self.computers[name].on()
        return self.links[name]

    def _sender(self, me: str, other: str):
        async def send(_device: str, kind: str, *, wrapped: str = "") -> bool:
            there = self.at(other)
            try:
                if kind == server_link.SYNC_KEY_REQUEST:
                    await there._offer_sync_key(me)
                else:
                    await there._adopt_sync_key(me, wrapped)
            finally:
                self.at(me)
            return True

        return send

    async def pair(self) -> None:
        pin = {"approved": True, "memberId": "m1", "encKey": device_crypto.public_key()}
        self.pins = {"a": {"b": pin}, "b": {"a": pin}}
        for name, other in (("a", "b"), ("b", "a")):  # what _finish_pairing ends with
            await self.at(name)._offer_sync_key(other)

    def unpair(self) -> None:
        self.pins = {"a": {}, "b": {}}

    async def switch_on(self, name: str) -> None:
        self.on[name] = True
        await self.at(name)._sync_all()

    def key(self, name: str) -> str | None:
        self.at(name)
        return sync_keyring.active_key_id()

    async def assert_in_step(self) -> None:
        """Every item on both, but the one both had: that is asked, both shown."""
        for name in ("a", "b", "a"):
            await self.at(name)._sync_all()
        assert self.key("a") and self.key("a") == self.key("b")
        for name in ("a", "b"):
            items = self.computers[name].adapter.items
            assert items["a1"] == {"v": "a"} and items["b1"] == {"v": "b"}
        [row] = self.computers["b"].conflicts()
        assert (row["local"], row["remote"], row["remoteUnreadable"]) == ({"v": "b"}, {"v": "a"}, False)


async def test_sync_on_the_first_then_pair_then_sync_on_the_second(tmp_path, monkeypatch):
    both = _Pair(tmp_path, monkeypatch)
    await both.switch_on("a")
    await both.at("b")._on_sync_changed({"scope": "prompts", "cursor": 1})  # A saved: B hears of it
    assert both.key("b") is None
    await both.pair()
    await both.switch_on("b")
    await both.assert_in_step()


async def test_paired_before_either_had_a_key_unpairing_and_the_right_order_help(tmp_path, monkeypatch):
    both = _Pair(tmp_path, monkeypatch)
    await both.pair()
    await both.switch_on("a")
    await both.switch_on("b")
    assert both.key("a") is None and both.key("b") is None  # known, not fixed here
    both.unpair()
    both.on["b"] = False
    await both.switch_on("a")
    await both.pair()
    await both.switch_on("b")
    await both.assert_in_step()


async def test_two_keys_already_there_stay_two_after_unpairing_and_the_right_order(tmp_path, monkeypatch):
    both = _Pair(tmp_path, monkeypatch)
    await both.switch_on("a")
    await both.switch_on("b")
    first = both.key("a"), both.key("b")
    assert first[0] != first[1]
    await both.pair()
    both.unpair()
    both.on["b"] = False
    await both.switch_on("a")
    await both.pair()
    await both.switch_on("b")
    assert (both.key("a"), both.key("b")) == first  # the order is no cure for these
    assert both.computers["a"].adapter.items["x"] == {"v": "a"}
    assert both.computers["b"].adapter.items["x"] == {"v": "b"}
