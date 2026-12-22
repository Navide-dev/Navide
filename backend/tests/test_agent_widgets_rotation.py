"""Key rotation on this computer, against MemoryRelay's rotate.* (the
Navide-Server's rules): a plain rotation, every interruption, a computer's
removal that replaces R, and the writes a rotation refuses."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

from agent_team_backend import device_signing
from agent_team_backend.agent_widgets import crypto, keys, recovery, rotation, service
from agent_team_backend.agent_widgets.relay import MemoryRelay, RelayError, set_relay


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class _Account:
    """One relay store and the computers on it; each computer has its own data
    folder (keys, exchange key, pairing key, widget store) and deviceId."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root, self.mp = root, monkeypatch
        self.clock = _Clock()
        self.relay = MemoryRelay("computer-a", clock=self.clock)
        self.code = ""

    def use(self, device_id: str) -> MemoryRelay:
        home = self.root / device_id
        home.mkdir(exist_ok=True)
        self.mp.setenv("AGENT_TEAM_DATA_DIR", str(home))
        self.relay._device_id = device_id
        keys._recovery_checked = False
        set_relay(self.relay)
        return self.relay


@pytest.fixture(autouse=True)
def _quiet(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(rotation, "NEEDED_JITTER_S", 0.0)
    rotation._reset_for_test()
    yield
    rotation._reset_for_test()
    set_relay(None)


@pytest.fixture
def account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Account:
    acc = _Account(tmp_path, monkeypatch)
    acc.use("computer-a")
    return acc


async def _create(acc: _Account) -> keys.AccountKeys:
    acc.use("computer-a")
    held = await keys.ensure(acc.relay)
    acc.code = recovery.pending_recovery_code()["code"]
    return held


async def _join(acc: _Account, device_id: str) -> keys.AccountKeys:
    acc.use(device_id)
    joined = await keys.join_with_code(acc.relay, acc.code)
    assert (await rotation.on_link_up())["status"] == "not_needed"  # the link comes up: it learns the list
    acc.use("computer-a")
    return joined


def _small(widget_id: str = "build-status", **extra) -> dict:
    return {"v": 1, "id": widget_id, "title": "Build",
            "layouts": {"small": {"type": "vstack", "children": [
                {"type": "text", "bind": "$.name", "style": "headline"},
                {"type": "progress", "bind": "$.pct", "variant": "circular", "color": "accent"}]}},
            "data": {"name": "Navide", "pct": 0.6}, **extra}


class _Phone:
    """A phone on the keyring's phone list: its pairing key and exchange key."""

    def __init__(self, phone_id: str) -> None:
        self.phone_id = phone_id
        self.sign = Ed25519PrivateKey.generate()
        self.x = X25519PrivateKey.generate()

    def entry(self) -> dict:
        return {"phoneId": self.phone_id, "signingKey": crypto.ed25519_public(self.sign),
                "xpub": crypto.data_key_public(self.x)}

    def open_grant(self, grant: dict) -> bytes:
        info = f"navide/widget-key/v1\n{self.phone_id}\n{grant['reqId']}\n{grant['ke']}"
        shared = self.x.exchange(X25519PublicKey.from_public_bytes(crypto.from_b64url(grant["epk"])))
        return crypto._open(crypto.hkdf32(shared, info), grant["nonce"], grant["ct"], info)


async def _add_phones(acc: _Account, *phones: _Phone) -> None:
    held = keys.load()
    keyring = acc.relay.blobs["keyring"]
    contents = crypto.open_keyring(held.r, keyring)
    contents["phones"] = [p.entry() for p in phones]
    await acc.relay.keys_put({"ke": keyring["ke"], "base": keyring["nonce"],
                              "keyring": crypto.seal_keyring(held.r, keyring["ke"], contents)})


def _writer_value(acc: _Account, key: str, value: dict, rev: int = 5) -> dict:
    held = keys.load()
    return crypto.seal_value(pub=acc.relay.blobs["dataKey"]["pub"], kid=crypto.hid(held.k, f"kv:{key}"),
                             ke=held.ke, rev=rev, plain=json.dumps(value).encode("utf-8"))


async def _published(acc: _Account) -> keys.AccountKeys:
    """Epoch 1 with one widget (naming a key-value key) and one writer's value."""
    held = await _create(acc)
    await service.publish(_small(dataRef="kv:stats"), "pane · claude")
    await acc.relay.kv_put(_writer_value(acc, "stats", {"pct": 0.9}))
    return held


# ---- a plain rotation -------------------------------------------------------------


async def test_a_rotation_reseals_everything_and_grants_only_the_phones_that_stay(account: _Account) -> None:
    old = await _published(account)
    stay, gone = _Phone("phone-stay"), _Phone("phone-gone")
    await _add_phones(account, stay, gone)
    account.relay.mark_leaving("phone-gone")

    out = await rotation.on_rotate_needed({"leaving": ["phone-gone"], "leavingComputers": []})

    assert out == {"status": "committed", "ke": 2}
    new = keys.load()
    assert new.ke == 2 and new.k != old.k and new.r == old.r
    relay = account.relay
    assert relay.blobs["keyring"]["ke"] == 2 and relay.needed is False and relay.leaving == []
    assert relay.lock is None and relay.events[-1] == ("widget.rotated", {"ke": 2, "cursor": relay.cursor})
    # The widget, re-sealed under K' by this computer, same body, rev moved on.
    envelopes = list(relay.envelopes.values())
    assert {e["kind"] for e in envelopes} == {"def"} and all(e["ke"] == 2 for e in envelopes)
    inner = crypto.open_envelope(new.k, envelopes[0])
    assert inner["id"] == "build-status" and json.loads(inner["body"])["title"] == "Build"
    assert inner["by"] == "computer-a" and inner["agent"] == "pane · claude"
    # The writer's value: same rev, sealed to the new data key under its new kid.
    (value,) = relay.values.values()
    assert value["kid"] == crypto.hid(new.k, "kv:stats") and value["rev"] == 5 and value["ke"] == 2
    assert json.loads(crypto.open_value(new.data_private, value)) == {"pct": 0.9}
    # The keyring: the phone that stays, every computer with a cert for epoch 2.
    contents = crypto.open_keyring(new.r, relay.blobs["keyring"])
    assert [p["phoneId"] for p in contents["phones"]] == ["phone-stay"]
    account_pub = crypto.account_signing_key(new.r).public_key()
    assert all(crypto.check_computer_cert(account_pub, 2, c["cert"], c["xpub"]) for c in contents["computers"])
    assert relay.computer_certs == [c["cert"] for c in contents["computers"]]
    # The grant: only for the phone that stays, opening K', its grantBy certified for epoch 2.
    assert set(relay.grants) == {"phone-stay"}
    grant = relay.grants["phone-stay"]
    assert grant["reqId"] == "rotate:2" and stay.open_grant(grant) == new.k
    assert crypto.check_computer_cert(account_pub, 2, grant["grantBy"], keys.computer_exchange_public())
    assert not rotation.pending_path().exists()


async def test_the_old_k_opens_nothing_of_the_new_epoch(account: _Account) -> None:
    old = await _published(account)
    account.relay.mark_leaving("phone-gone")
    assert (await rotation.rotate())["status"] == "committed"
    for envelope in account.relay.envelopes.values():
        with pytest.raises(Exception):
            crypto.open_envelope(old.k, envelope)
    for value in account.relay.values.values():
        with pytest.raises(Exception):
            crypto.open_value(old.data_private, value)
    with pytest.raises(Exception):
        crypto.open_data_key(old.k, account.relay.blobs["dataKey"])


async def test_nothing_to_rotate_is_not_a_rotation(account: _Account) -> None:
    await _published(account)
    assert await rotation.on_link_up() == {"status": "not_needed"}
    assert account.relay.blobs["keyring"]["ke"] == 1


async def test_a_phone_this_computer_unpaired_leaves_even_if_the_relay_never_says_so(account: _Account) -> None:
    await _published(account)
    stay, gone = _Phone("phone-stay"), _Phone("phone-gone")
    await _add_phones(account, stay, gone)
    out = await rotation.request(leaving_phones=["phone-gone"])
    assert out["status"] == "committed"
    contents = crypto.open_keyring(keys.load().r, account.relay.blobs["keyring"])
    assert [p["phoneId"] for p in contents["phones"]] == ["phone-stay"]
    assert set(account.relay.grants) == {"phone-stay"}


async def test_writes_that_waited_go_out_under_the_new_key(account: _Account) -> None:
    await _published(account)
    account.relay.mark_leaving("phone-gone")
    real_begin = account.relay.rotate_begin

    async def begin_then_publish(ke: int):
        out = await real_begin(ke)
        result = await service.update_data("build-status", {"name": "Navide", "pct": 1.0}, "pane · claude")
        assert result["waiting_reason"] == "rotating"
        return out

    account.relay.rotate_begin = begin_then_publish
    assert (await rotation.rotate())["status"] == "committed"
    data = account.relay.envelopes[(crypto.widget_hid(keys.load().k, "build-status"), "data")]
    assert data["ke"] == 2
    assert json.loads(crypto.open_envelope(keys.load().k, data)["body"])["data"]["pct"] == 1.0


def _phone_view(relay: MemoryRelay, k: bytes) -> dict[str, dict]:
    """What a phone shows from the store under ``k``: per wid the newest of each
    kind, and the widget gone only when its removal is at least as new as its
    def and data (the phone's rule)."""
    by_wid: dict[str, dict[str, dict]] = {}
    for (wid, kind), env in relay.envelopes.items():
        by_wid.setdefault(wid, {})[kind] = env
    shown: dict[str, dict] = {}
    for kinds in by_wid.values():
        revs = {kind: env["rev"] for kind, env in kinds.items()}
        if rotation._is_removed(revs):
            continue
        inners = {kind: crypto.open_envelope(k, env) for kind, env in kinds.items() if kind != "removed"}
        if inners:
            shown[next(iter(inners.values()))["id"]] = inners
    return shown


async def test_an_update_and_a_removal_made_during_the_rotation_both_land(account: _Account) -> None:
    await _published(account)
    await service.update_data("build-status", {"name": "Navide", "pct": 0.7}, "pane · claude")  # a data row
    await service.publish(_small("deploy"), "pane · claude")
    account.relay.mark_leaving("phone-gone")
    real_begin = account.relay.rotate_begin

    async def begin_then_write(ke: int):
        out = await real_begin(ke)
        updated = await service.update_data("build-status", {"name": "Navide", "pct": 1.0}, "pane · claude")
        removed = await service.remove("deploy", "pane · claude")
        assert updated["waiting_reason"] == removed["waiting_reason"] == "rotating"
        return out

    account.relay.rotate_begin = begin_then_write
    sent: list[dict] = []
    real_put = account.relay.put

    async def counted_put(envelope: dict):
        out = await real_put(envelope)  # a write refused while rotating is not counted
        sent.append(envelope)
        return out

    account.relay.put = counted_put
    assert (await rotation.rotate())["status"] == "committed"
    new = keys.load()
    # The store and the phone both hold the update and not the removed widget.
    shown = _phone_view(account.relay, new.k)
    assert set(shown) == {"build-status"}
    assert json.loads(shown["build-status"]["data"]["body"])["data"]["pct"] == 1.0
    assert all(env["ke"] == 2 for env in account.relay.envelopes.values())
    # Sealed into the new epoch, so nothing waits and nothing is sent again.
    assert sent == []
    doc = service._load()
    assert not doc["widgets"]["build-status"].get("pending") and not doc["widgets"]["deploy"].get("pending")
    # The next update is newer than the re-sealed one.
    await service.update_data("build-status", {"name": "Navide", "pct": 0.2}, "pane · claude")
    data = account.relay.envelopes[(crypto.widget_hid(new.k, "build-status"), "data")]
    assert json.loads(crypto.open_envelope(new.k, data)["body"])["data"]["pct"] == 0.2


async def test_a_widget_removed_then_published_again_survives_the_rotation(account: _Account) -> None:
    held = await _published(account)
    wid = crypto.widget_hid(held.k, "build-status")
    await service.remove("build-status", "pane · claude")
    removal = dict(account.relay.envelopes[(wid, "removed")])
    await service.publish(_small(), "pane · claude")
    # A store that still lists the older removal beside the newer def: the
    # phone's rule ignores it, and so does the rotation.
    account.relay.envelopes[(wid, "removed")] = removal
    account.relay.mark_leaving("phone-gone")
    assert (await rotation.rotate())["status"] == "committed"
    assert set(_phone_view(account.relay, keys.load().k)) == {"build-status"}


async def test_a_reseal_is_one_rev_above_and_does_not_follow_the_clock(account: _Account,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    held = await _published(account)
    old = account.relay.envelopes[(crypto.widget_hid(held.k, "build-status"), "def")]["rev"]
    monkeypatch.setattr(service, "_now_ms", lambda: old + 10**9)  # a clock far ahead
    account.relay.mark_leaving("phone-gone")
    assert (await rotation.rotate())["status"] == "committed"
    new = keys.load()
    assert account.relay.envelopes[(crypto.widget_hid(new.k, "build-status"), "def")]["rev"] == old + 1
    assert service._load()["widgets"]["build-status"]["rev"] == old + 1


async def test_a_recovery_mark_that_did_not_get_through_goes_again_on_the_next_link(account: _Account) -> None:
    await _create(account)
    account.relay.recovery_mark = None
    real = account.relay.recovery_pending

    async def down(state: str):
        raise RelayError("UNAVAILABLE")

    account.relay.recovery_pending = down
    await keys._mark_recovery_pending(account.relay, "set")
    assert account.relay.recovery_mark is None
    account.relay.recovery_pending = real
    await rotation.on_link_up()
    assert account.relay.recovery_mark is not None and account.relay.recovery_mark["deviceId"] == "computer-a"
    # Once through, or once the user confirmed the code, nothing goes again.
    account.relay.recovery_mark = None
    await rotation.on_link_up()
    assert account.relay.recovery_mark is None
    account.relay.recovery_pending = down
    await keys._mark_recovery_pending(account.relay, "set")
    account.relay.recovery_pending = real
    recovery.drop_pending_code()
    await rotation.on_link_up()
    assert account.relay.recovery_mark is None


# ---- interruptions ------------------------------------------------------------------


async def test_a_link_lost_after_begin_resumes_with_the_same_keys(account: _Account) -> None:
    await _published(account)
    account.relay.mark_leaving("phone-gone")
    real_stage = account.relay.rotate_stage
    calls = {"n": 0}

    async def drop_once(frame):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("link lost")
        return await real_stage(frame)

    account.relay.rotate_stage = drop_once
    with pytest.raises(ConnectionError):
        await rotation.rotate()
    pending = rotation._Pending.load()
    assert pending is not None and pending.ke == 2 and account.relay.blobs["keyring"]["ke"] == 1
    assert (await rotation.on_link_up())["status"] == "committed"
    assert keys.load().k == pending.k and keys.load().ke == 2


async def test_a_restart_half_way_through_staging_stages_again_and_commits(account: _Account,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    await _create(account)
    for n in range(4):
        await service.publish(_small(f"w{n}"), "pane · claude")
    account.relay.mark_leaving("phone-gone")
    monkeypatch.setattr(rotation, "STAGE_BATCH_BYTES", 1)  # one row a batch
    real_stage = account.relay.rotate_stage
    calls = {"n": 0}

    async def crash_on_third(frame):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("the app quit")
        return await real_stage(frame)

    account.relay.rotate_stage = crash_on_third
    with pytest.raises(RuntimeError):
        await rotation.rotate()
    assert len(account.relay.staged_envelopes) == 2  # half staged, still under this computer's lock
    rotation._last_revs.clear()  # what a restart loses
    assert (await rotation.rotate())["status"] == "committed"
    assert len(account.relay.envelopes) == 4 and all(e["ke"] == 2 for e in account.relay.envelopes.values())


async def test_a_commit_whose_answer_was_lost_is_found_on_the_relay(account: _Account) -> None:
    await _published(account)
    account.relay.mark_leaving("phone-gone")
    real_commit = account.relay.rotate_commit

    async def lose_answer(frame):
        await real_commit(frame)
        raise ConnectionError("answer lost")

    account.relay.rotate_commit = lose_answer
    with pytest.raises(ConnectionError):
        await rotation.rotate()
    assert keys.load().ke == 1 and rotation.pending_path().exists()
    account.relay.rotate_commit = real_commit
    assert (await rotation.on_link_up()) == {"status": "committed", "ke": 2}
    assert account.relay.blobs["keyring"]["ke"] == 2  # settled, not rotated a second time
    assert not rotation.pending_path().exists()


async def test_a_lapsed_lock_taken_by_another_computer_drops_these_keys(account: _Account) -> None:
    await _published(account)
    await _join(account, "computer-b")
    account.relay.mark_leaving("phone-gone")
    real_stage = account.relay.rotate_stage

    async def drop(frame):
        raise ConnectionError("link lost")

    account.relay.rotate_stage = drop
    with pytest.raises(ConnectionError):
        await rotation.rotate()
    account.relay.rotate_stage = real_stage
    mine = rotation._Pending.load()
    account.clock.now += 601  # the lock lapses
    account.use("computer-b")
    assert (await rotation.rotate())["status"] == "committed"
    account.use("computer-a")
    assert (await rotation.on_link_up())["status"] == "not_needed"
    assert not rotation.pending_path().exists()
    assert keys.load().ke == 2 and keys.load().k != mine.k


async def test_another_computer_holding_the_lock_is_busy(account: _Account) -> None:
    await _published(account)
    account.relay.mark_leaving("phone-gone")
    account.relay.lock = {"deviceId": "computer-b", "ke": 2, "expiresAt": account.relay._now_ms() + 60_000}
    assert (await rotation.rotate()) == {"status": "busy"}
    assert account.relay.blobs["keyring"]["ke"] == 1


async def test_a_phone_that_leaves_during_the_rotation_gets_no_grant_and_another_rotation(account: _Account) -> None:
    await _published(account)
    stay, late = _Phone("phone-stay"), _Phone("phone-late")
    await _add_phones(account, stay, late)
    account.relay.mark_leaving("phone-gone")
    real_stage = account.relay.rotate_stage

    async def leave_meanwhile(frame):
        account.relay.mark_leaving("phone-late")
        return await real_stage(frame)

    account.relay.rotate_stage = leave_meanwhile
    assert (await rotation.rotate())["status"] == "committed"
    assert set(account.relay.grants) == {"phone-stay"}
    assert account.relay.needed and account.relay.leaving == ["phone-late"]
    assert account.relay.events[-1] == ("widget.rotate.needed", {"leaving": ["phone-late"], "leavingComputers": []})


async def test_a_tampered_store_is_not_committed(account: _Account) -> None:
    await _published(account)
    account.relay.mark_leaving("phone-gone")
    account.relay.envelopes.clear()  # this computer's widget is gone from the store
    with pytest.raises(rotation.RotationAborted):
        await rotation.rotate()
    assert account.relay.blobs["keyring"]["ke"] == 1 and keys.load().ke == 1


async def test_an_aborted_rotation_is_tried_again_on_its_own(account: _Account,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    await _published(account)
    account.relay.mark_leaving("phone-gone")
    monkeypatch.setattr(rotation, "RETRY_DELAYS_S", (0.0, 0.0))
    kept = dict(account.relay.envelopes)
    account.relay.envelopes.clear()
    out = await rotation.on_rotate_needed({"leaving": ["phone-gone"], "leavingComputers": []})
    assert out == {"status": "failed", "reason": "RotationAborted"}
    account.relay.envelopes.update(kept)  # the store holds what this computer published again
    account.clock.now += 601  # the aborted attempt's lock lapses
    await rotation._retry["task"]
    assert account.relay.blobs["keyring"]["ke"] == 2 and keys.load().ke == 2
    assert rotation._retry["attempt"] == 0


async def test_retries_stop_after_the_last_wait_until_the_next_connection(account: _Account,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    await _published(account)
    account.relay.mark_leaving("phone-gone")
    monkeypatch.setattr(rotation, "RETRY_DELAYS_S", (0.0, 0.0))
    account.relay.envelopes.clear()
    await rotation.on_rotate_needed({})
    while rotation._retry["task"] is not None and not rotation._retry["task"].done():
        await rotation._retry["task"]
    assert rotation._retry["attempt"] == 2 and account.relay.blobs["keyring"]["ke"] == 1


async def test_a_commit_naming_a_removed_computer_fails_and_is_tried_again(account: _Account,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    await _published(account)
    account.relay.mark_leaving("phone-gone")
    monkeypatch.setattr(rotation, "RETRY_DELAYS_S", (0.0,))
    built = rotation._commit_frame

    def listing_a_removed_one(**kw):  # noqa: ANN003, ANN202
        frame, unreached = built(**kw)
        frame["root"] = {"recovery": recovery.wrap_recovery(crypto.random_key(), recovery.new_recovery_code()),
                         "recoveryBase": account.relay.blobs["recovery"]["nonce"],
                         "removed": [frame["computers"][0]["deviceId"]], "rootGrants": []}
        return frame, unreached

    monkeypatch.setattr(rotation, "_commit_frame", listing_a_removed_one)
    out = await rotation.on_rotate_needed({"leaving": ["phone-gone"], "leavingComputers": []})
    assert out == {"status": "failed", "reason": "BAD_REQUEST"}
    assert account.relay.blobs["keyring"]["ke"] == 1 and keys.load().ke == 1
    monkeypatch.setattr(rotation, "_commit_frame", built)
    await rotation._retry["task"]
    assert account.relay.blobs["keyring"]["ke"] == 2 and keys.load().ke == 2


# ---- removing a computer: R is replaced ---------------------------------------------


async def test_removing_a_computer_replaces_r_and_only_the_others_get_it(account: _Account) -> None:
    old = await _published(account)
    await _join(account, "computer-b")
    await _join(account, "computer-c")
    account.use("computer-c")
    await service.publish(_small("from-c"), "pane · codex")
    account.use("computer-a")
    old_recovery = dict(account.relay.blobs["recovery"])
    account.relay.mark_leaving_computer("computer-c")
    recovery.drop_pending_code()
    # B's code still waited; the new R replaces it, and the code that waits now is A's.
    account.relay.recovery_mark = {"deviceId": "computer-b", "name": "computer-b", "at": "2026-12-01T00:00:00Z"}

    out = await rotation.request(leaving_computers=["computer-c"])

    assert out == {"status": "committed", "ke": 2}
    new = keys.load()
    assert new.r != old.r
    relay = account.relay
    assert relay.events[-1] == ("widget.rotated", {"ke": 2, "cursor": relay.cursor, "rootChanged": True})
    # The new recovery: a new nonce, the code waiting for the user, opening R'.
    assert relay.blobs["recovery"]["nonce"] != old_recovery["nonce"] and old_recovery["nonce"] in relay.replaced_nonces
    code = recovery.pending_recovery_code()["code"]
    assert recovery.open_recovery(relay.blobs["recovery"], code) == new.r
    assert relay.recovery_mark is not None and relay.recovery_mark["deviceId"] == "computer-a"
    # The keyring no longer opens with the old R; C is off it, and so are its widgets.
    with pytest.raises(Exception):
        crypto.open_keyring(old.r, relay.blobs["keyring"])
    contents = crypto.open_keyring(new.r, relay.blobs["keyring"])
    assert sorted(c["deviceId"] for c in contents["computers"]) == ["computer-a", "computer-b"]
    ids = {crypto.open_envelope(new.k, e)["id"] for e in relay.envelopes.values()}
    assert ids == {"build-status"}
    assert set(relay.root_grants) == {"computer-b"} and relay.leaving_computers == []

    # The removed computer gets no new R: refused, and even a relay that let it
    # through has no rootGrant for it and a keyring its R does not open.
    account.use("computer-c")
    with pytest.raises(RelayError) as refused:
        await relay.keys_get()
    assert refused.value.code == "REVOKED"
    relay.revoked.discard("computer-c")
    assert "rootGrant" not in await relay.keys_get()
    assert await rotation.on_rotated({"ke": 2, "rootChanged": True}) == {"status": "needs_recovery_code"}
    assert keys.load().ke == 1

    # The computer that stays takes R' from its rootGrant and publishes under the new keys.
    account.use("computer-b")
    assert await rotation.on_rotated({"ke": 2, "rootChanged": True}) == {"status": "updated", "ke": 2}
    assert keys.load().r == new.r and keys.load().k == new.k
    result = await service.publish(_small("from-b"), "pane · claude")
    assert result["delivery"] == "sent"


async def test_a_removal_lists_the_computer_on_the_keyring_and_in_each_phone_grant(account: _Account) -> None:
    await _published(account)
    await _join(account, "computer-b")
    await _join(account, "computer-c")
    phone = _Phone("phone-stay")
    await _add_phones(account, phone)
    account.relay.mark_leaving_computer("computer-c")

    assert (await rotation.request(leaving_computers=["computer-c"]))["status"] == "committed"

    new = keys.load()
    contents = crypto.open_keyring(new.r, account.relay.blobs["keyring"])
    assert contents["removed"] == ["computer-c"]
    grant = account.relay.grants["phone-stay"]
    assert grant["removed"] == ["computer-c"] and phone.open_grant(grant) == new.k
    message = crypto.key_grant_message("computer-a", "phone-stay", grant["reqId"], phone.entry()["xpub"],
                                       grant["epk"], grant["ke"],
                                       crypto.sha256hex(crypto.from_b64url(grant["nonce"])
                                                        + crypto.from_b64url(grant["ct"])),
                                       grant["accountSignPub"], ["computer-c"])
    Ed25519PublicKey.from_public_bytes(crypto.from_b64url(keys.pairing_public_key())).verify(
        crypto.from_b64url(grant["sig"]), message)

    # A later rotation keeps the list; a phone leaving adds nothing to it.
    account.relay.mark_leaving("phone-stay")
    assert (await rotation.on_rotate_needed({"leaving": ["phone-stay"], "leavingComputers": []}))["status"] \
        == "committed"
    assert crypto.open_keyring(keys.load().r, account.relay.blobs["keyring"])["removed"] == ["computer-c"]


async def test_a_computer_removed_then_joined_again_leaves_the_removed_list(account: _Account) -> None:
    await _published(account)
    await _join(account, "computer-b")
    await _join(account, "computer-c")
    phone = _Phone("phone-stay")
    await _add_phones(account, phone)
    account.relay.mark_leaving_computer("computer-c")
    assert (await rotation.request(leaving_computers=["computer-c"]))["status"] == "committed"
    assert crypto.open_keyring(keys.load().r, account.relay.blobs["keyring"])["removed"] == ["computer-c"]
    assert rotation.local_leaving()["computers"] == []  # done: the commit dropped C

    # C signs in again under the same deviceId and joins with the new recovery code.
    account.relay.revoked.discard("computer-c")
    account.code = recovery.pending_recovery_code()["code"]
    await _join(account, "computer-c")
    assert crypto.open_keyring(keys.load().r, account.relay.blobs["keyring"])["removed"] == []

    # The next rotation keeps C off the list, and so does the grant it signs.
    account.relay.mark_leaving("phone-stay")
    phone2 = _Phone("phone-two")
    contents = crypto.open_keyring(keys.load().r, account.relay.blobs["keyring"])
    keyring = account.relay.blobs["keyring"]
    contents["phones"] = [phone.entry(), phone2.entry()]
    # A keyring an older computer wrote may still name a computer that is on the list: it is dropped too.
    contents["removed"] = ["computer-c"]
    await account.relay.keys_put({"ke": keyring["ke"], "base": keyring["nonce"],
                                  "keyring": crypto.seal_keyring(keys.load().r, keyring["ke"], contents)})
    assert (await rotation.on_rotate_needed({"leaving": ["phone-stay"], "leavingComputers": []}))["status"] \
        == "committed"
    assert crypto.open_keyring(keys.load().r, account.relay.blobs["keyring"])["removed"] == []
    assert account.relay.grants["phone-two"]["removed"] == []


@pytest.mark.parametrize("carries", [True, False])
async def test_a_grant_is_v2_with_removed_only_when_the_relay_carries_it(account: _Account, carries: bool) -> None:
    await _published(account)
    await _join(account, "computer-b")
    phone = _Phone("phone-stay")
    await _add_phones(account, phone)
    account.relay.carries_grant_removed = carries
    account.relay.mark_leaving_computer("computer-b")

    assert (await rotation.request(leaving_computers=["computer-b"]))["status"] == "committed"

    new = keys.load()
    # The keyring keeps the list either way; only the grant changes.
    assert crypto.open_keyring(new.r, account.relay.blobs["keyring"])["removed"] == ["computer-b"]
    grant = account.relay.grants["phone-stay"]
    assert phone.open_grant(grant) == new.k
    removed = ["computer-b"] if carries else None
    assert grant.get("removed") == removed
    digest = crypto.sha256hex(crypto.from_b64url(grant["nonce"]) + crypto.from_b64url(grant["ct"]))
    message = crypto.key_grant_message("computer-a", "phone-stay", grant["reqId"], phone.entry()["xpub"],
                                       grant["epk"], grant["ke"], digest, grant["accountSignPub"], removed)
    assert message.startswith(b"navide/mobile-widget-key-grant/v2\n" if carries
                              else b"navide/mobile-widget-key-grant/v1\n")
    Ed25519PublicKey.from_public_bytes(crypto.from_b64url(keys.pairing_public_key())).verify(
        crypto.from_b64url(grant["sig"]), message)


async def test_a_forced_rotation_commits_with_nothing_leaving(account: _Account) -> None:
    await _published(account)
    assert (await rotation.rotate())["status"] == "not_needed"
    assert await rotation.rotate(force=True) == {"status": "committed", "ke": 2}


async def test_a_root_grant_from_a_computer_not_on_the_list_is_not_taken(account: _Account) -> None:
    await _published(account)
    await _join(account, "computer-b")
    await _join(account, "computer-c")
    account.relay.mark_leaving_computer("computer-c")
    assert (await rotation.rotate())["status"] == "committed"
    account.use("computer-b")
    keys.known_computers_path().unlink()  # offline through more than one removal: by is unknown
    assert await rotation.on_rotated({"ke": 2, "rootChanged": True}) == {"status": "needs_recovery_code"}


async def test_a_removal_the_relay_adds_at_commit_turns_into_a_root_commit(account: _Account) -> None:
    await _published(account)
    await _join(account, "computer-b")
    account.relay.mark_leaving("phone-gone")
    real_stage = account.relay.rotate_stage

    async def removed_meanwhile(frame):
        account.relay.leaving_computers = ["computer-b"]  # recorded after this rotation was planned
        return await real_stage(frame)

    account.relay.rotate_stage = removed_meanwhile
    assert (await rotation.rotate())["status"] == "committed"
    assert account.relay.events[-1][1].get("rootChanged") is True and account.relay.root_grants == {}


async def test_a_root_grant_signed_by_a_computer_this_one_removed_is_not_taken(account: _Account) -> None:
    await _published(account)
    await _join(account, "computer-b")
    await _join(account, "computer-c")
    account.relay.mark_leaving_computer("computer-c")
    assert (await rotation.rotate())["status"] == "committed"
    account.use("computer-b")
    rotation._record_leaving([], ["computer-a"])  # B removed A meanwhile: A's grant is not taken
    assert await rotation.on_rotated({"ke": 2, "rootChanged": True}) == {"status": "needs_recovery_code"}
    assert keys.load().ke == 1


async def test_the_relay_cannot_take_back_a_removal_this_computer_made(account: _Account) -> None:
    await _published(account)
    await _join(account, "computer-b")
    out = await rotation.request(leaving_computers=["computer-b"])  # the relay never marks it leaving
    assert out["status"] == "failed"
    contents = crypto.open_keyring(keys.load().r, account.relay.blobs["keyring"])
    assert account.relay.blobs["keyring"]["ke"] == 1 and "computer-b" in {c["deviceId"] for c in contents["computers"]}
    account.relay.mark_leaving_computer("computer-b")
    account.clock.now += 601
    assert (await rotation.on_link_up())["status"] == "committed"
    assert account.relay.events[-1][1].get("rootChanged") is True


async def test_keys_made_before_a_computer_left_get_a_new_r_before_begin(account: _Account) -> None:
    await _published(account)
    await _join(account, "computer-b")
    account.relay.mark_leaving("phone-gone")
    real_stage = account.relay.rotate_stage

    async def drop(frame):
        raise ConnectionError("link lost")

    account.relay.rotate_stage = drop
    with pytest.raises(ConnectionError):
        await rotation.rotate()
    assert rotation._Pending.load().r is None
    account.relay.rotate_stage = real_stage
    account.relay.mark_leaving_computer("computer-b")
    assert (await rotation.on_link_up())["status"] == "committed"
    assert account.relay.events[-1][1].get("rootChanged") is True


# ---- the relay's rules (MemoryRelay as the Navide-Server) -----------------------------


async def _locked_commit_frame(acc: _Account) -> dict:
    await _published(acc)
    held = keys.load()
    await acc.relay.rotate_begin(2)
    k2, d2 = crypto.random_key(), crypto.new_data_key()
    cert = crypto.computer_cert(held.r, 2, "computer-a", keys.pairing_public_key(), keys.computer_exchange_public())
    return {"ke": 2, "keyring": crypto.seal_keyring(held.r, 2, {"K": crypto.b64url(k2)}),
            "dataKey": crypto.seal_data_key(k2, 2, d2),
            "dataKeyNotice": crypto.data_key_notice(held.r, 2, crypto.data_key_public(d2)),
            "grants": [], "counts": {"envelopes": 0, "values": 0}, "computers": [cert]}


async def test_a_commit_without_computers_is_refused(account: _Account) -> None:
    frame = await _locked_commit_frame(account)
    del frame["computers"]
    with pytest.raises(RelayError) as refused:
        await account.relay.rotate_commit(frame)
    assert refused.value.code == "BAD_REQUEST" and account.relay.blobs["keyring"]["ke"] == 1


async def test_a_commit_must_carry_the_staged_counts(account: _Account) -> None:
    frame = await _locked_commit_frame(account)
    frame["counts"] = {"envelopes": 1, "values": 0}
    with pytest.raises(RelayError) as refused:
        await account.relay.rotate_commit(frame)
    assert refused.value.details == {"staged": {"envelopes": 0, "values": 0}}


async def test_a_root_without_recovery_base_or_naming_the_sender_is_refused(account: _Account) -> None:
    frame = await _locked_commit_frame(account)
    blob = recovery.wrap_recovery(crypto.random_key(), recovery.new_recovery_code())
    frame["root"] = {"recovery": blob, "removed": [], "rootGrants": []}
    with pytest.raises(RelayError) as refused:
        await account.relay.rotate_commit(frame)
    assert refused.value.code == "BAD_REQUEST"
    frame["root"] = {"recovery": blob, "recoveryBase": None, "removed": ["computer-a"], "rootGrants": []}
    with pytest.raises(RelayError) as refused:
        await account.relay.rotate_commit(frame)  # computers names a removed computer: checked first
    assert refused.value.code == "BAD_REQUEST" and refused.value.details == {"removedComputers": ["computer-a"]}
    frame["computers"] = []
    account.relay.leaving_computers = ["computer-a"]
    frame["root"] = {"recovery": blob, "recoveryBase": account.relay.blobs["recovery"]["nonce"],
                     "removed": ["computer-a"], "rootGrants": []}
    with pytest.raises(RelayError) as refused:
        await account.relay.rotate_commit(frame)
    assert refused.value.details == {"leavingComputers": ["computer-a"]}


async def test_a_commit_while_a_computer_leaves_needs_root(account: _Account) -> None:
    frame = await _locked_commit_frame(account)
    account.relay.leaving_computers = ["computer-z"]
    with pytest.raises(RelayError) as refused:
        await account.relay.rotate_commit(frame)
    assert refused.value.details == {"leavingComputers": ["computer-z"]}


async def test_while_rotating_every_write_for_the_old_epoch_waits(account: _Account) -> None:
    await _published(account)
    held = keys.load()
    relay = account.relay
    await relay.rotate_begin(2)
    envelope = crypto.seal_envelope(k=held.k, ke=1, kind="data", rev=10**13, widget_id="build-status", body="{}",
                                    by="computer-a", agent="", signer=device_signing.private_key())
    for attempt in (relay.put(envelope), relay.kv_put(_writer_value(account, "stats", {}, rev=9))):
        with pytest.raises(RelayError) as refused:
            await attempt
        assert refused.value.code == "ROTATING"
    keyring = relay.blobs["keyring"]
    with pytest.raises(RelayError) as refused:
        await relay.keys_put({"ke": 1, "base": keyring["nonce"], "keyring": keyring})
    assert refused.value.code == "ROTATING"
    with pytest.raises(RelayError) as refused:
        await keys.replace_recovery(relay, held)
    assert refused.value.code == "ROTATING"
    # Another computer: BUSY to begin, LOCK_LOST for the holder's frames.
    relay._device_id = "computer-b"
    for call in (relay.rotate_begin(2), relay.rotate_renew(), relay.rotate_stage({"ke": 2})):
        with pytest.raises(RelayError) as refused:
            await call
        assert refused.value.code in ("BUSY", "LOCK_LOST")
    relay._device_id = "computer-a"


async def test_after_the_commit_old_epoch_writes_are_stale(account: _Account) -> None:
    old = await _published(account)
    account.relay.mark_leaving("phone-gone")
    assert (await rotation.rotate())["status"] == "committed"
    envelope = crypto.seal_envelope(k=old.k, ke=1, kind="data", rev=10**13, widget_id="build-status", body="{}",
                                    by="computer-a", agent="", signer=device_signing.private_key())
    with pytest.raises(RelayError) as refused:
        await account.relay.put(envelope)
    assert refused.value.code == "STALE_KEY" and refused.value.details["ke"] == 2
    value = crypto.seal_value(pub=crypto.data_key_public(old.data_private), kid="x" * 43, ke=1, rev=99, plain=b"{}")
    with pytest.raises(RelayError) as refused:
        await account.relay.kv_put(value)
    assert refused.value.code == "STALE_KEY"
