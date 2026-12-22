"""The recovery code: its format, Argon2id wrapping, the create that carries
it, joining with it, replacing it and confirming it."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_team_backend import agent_widgets_ws, ws_handlers
from agent_team_backend.agent_widgets import crypto, keys, recovery, service
from agent_team_backend.agent_widgets.relay import MemoryRelay, RelayError, set_relay


@pytest.fixture(autouse=True)
def _clean():
    set_relay(None)
    keys._reset_for_test()
    service._reset_for_test()
    yield
    keys._reset_for_test()
    service._reset_for_test()
    set_relay(None)


def _other_computer(first: MemoryRelay, device_id: str = "computer-b") -> MemoryRelay:
    """Another computer on the same account: it shares the relay's store and
    holds none of the first computer's local files."""
    relay = MemoryRelay(device_id)
    relay.blobs = first.blobs
    keys._reset_for_test()
    return relay


def _mistyped(code: str) -> str:
    """The same code as a user might type it: lower case, spaced, 0 as O, 1 as l."""
    return " ".join(code[i:i + 4] for i in range(0, len(code), 4)).lower().replace("0", "O").replace("1", "l")


def _another_code(code: str) -> str:
    other = recovery.new_recovery_code()
    while other == code:
        other = recovery.new_recovery_code()
    return other


# ---- the code ------------------------------------------------------------------


def test_a_new_code_is_24_crockford_characters_shown_in_six_groups() -> None:
    code = recovery.new_recovery_code()
    assert len(code) == 24 and set(code) <= set(recovery.ALPHABET)
    assert not set("ILOU") & set(recovery.ALPHABET)
    shown = recovery.format_code(code)
    assert [len(group) for group in shown.split("-")] == [4] * 6 and shown.replace("-", "") == code


def test_typing_ignores_case_spaces_and_hyphens_and_reads_o_i_l() -> None:
    code = recovery.new_recovery_code()
    assert recovery.normalize_code(_mistyped(code)) == code
    assert recovery.normalize_code(recovery.format_code(code)) == code


@pytest.mark.parametrize("typed", ["", "ABC", "U" * 24, "0" * 23, "0" * 25, None, 24])
def test_text_that_is_not_a_code_is_refused(typed) -> None:
    with pytest.raises(recovery.BadRecoveryCode):
        recovery.normalize_code(typed)


def test_the_code_wraps_r_and_only_that_code_opens_it() -> None:
    r, code = crypto.random_key(), recovery.new_recovery_code()
    blob = recovery.wrap_recovery(r, code)
    assert blob["params"] == {"alg": "argon2id", "v": 19, "m": 65536, "t": 3, "p": 4}
    assert len(crypto.from_b64url(blob["salt"])) == 16
    assert recovery.open_recovery(blob, _mistyped(code)) == r
    with pytest.raises(recovery.WrongRecoveryCode):
        recovery.open_recovery(blob, _another_code(code))


def test_the_additional_data_binds_the_blob_to_recovery() -> None:
    r, code = crypto.random_key(), recovery.new_recovery_code()
    blob = recovery.wrap_recovery(r, code)
    key = recovery._derive(code, crypto.from_b64url(blob["salt"]), recovery.PARAMS)
    assert crypto._open(key, blob["nonce"], blob["ct"], "navide/widget-recovery/v1") == r


@pytest.mark.parametrize("change", [
    {"m": 262145}, {"t": 11}, {"p": 9}, {"m": 0}, {"t": True}, {"alg": "argon2i"}, {"v": 16}, {"m": 16, "p": 4},
])
def test_parameters_past_the_limits_are_refused_before_any_work(change: dict) -> None:
    code = recovery.new_recovery_code()
    blob = recovery.wrap_recovery(crypto.random_key(), code)
    blob["params"] = {**blob["params"], **change}
    with pytest.raises(ValueError) as refused:
        recovery.open_recovery(blob, code)
    assert not isinstance(refused.value, recovery.BadRecoveryCode)


def test_parameters_at_the_limits_still_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recovery, "PARAMS", {"alg": "argon2id", "v": 19, "m": 262144, "t": 1, "p": 8})
    r, code = crypto.random_key(), recovery.new_recovery_code()
    assert recovery.open_recovery(recovery.wrap_recovery(r, code), code) == r


def test_a_malformed_blob_is_a_value_error() -> None:
    code = recovery.new_recovery_code()
    blob = recovery.wrap_recovery(crypto.random_key(), code)
    for broken in ({**blob, "salt": "@@"}, {**blob, "salt": crypto.b64url(b"1234")}, {**blob, "ct": 7}, "x"):
        with pytest.raises(ValueError):
            recovery.open_recovery(broken, code)


def test_no_error_names_the_code() -> None:
    code = recovery.new_recovery_code()
    blob = recovery.wrap_recovery(crypto.random_key(), code)
    other = _another_code(code)
    for call in (lambda: recovery.open_recovery(blob, other), lambda: recovery.normalize_code(code + "0")):
        with pytest.raises(Exception) as raised:
            call()
        assert code not in str(raised.value) and other not in str(raised.value)
        assert code not in repr(raised.value)


# ---- the pending code ------------------------------------------------------------


def test_confirming_with_the_last_four_erases_the_pending_code() -> None:
    code = recovery.new_recovery_code()
    recovery.save_pending_code(code)
    held = recovery.pending_recovery_code()
    assert held is not None and held["code"] == code and held["createdAt"]
    wrong = "0000" if code[-4:] != "0000" else "1111"
    assert recovery.confirm_recovery_code(wrong) is False
    assert recovery.confirm_recovery_code(None) is False
    assert recovery.pending_code_path().exists()
    assert recovery.confirm_recovery_code(code[-4:].lower()) is True
    assert not recovery.pending_code_path().exists()
    assert recovery.pending_recovery_code() is None
    assert recovery.confirm_recovery_code(code[-4:]) is False


@pytest.mark.skipif(not hasattr(__import__("os"), "geteuid"), reason="file modes are POSIX")
def test_the_pending_code_file_is_owner_only() -> None:
    recovery.save_pending_code(recovery.new_recovery_code())
    assert recovery.pending_code_path().stat().st_mode & 0o077 == 0


# ---- the create ------------------------------------------------------------------


async def test_the_create_carries_recovery_and_leaves_its_code_pending() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    held = recovery.pending_recovery_code()
    assert held is not None
    assert recovery.open_recovery(relay.blobs["recovery"], held["code"]) == made.r
    assert not keys.pending_path().exists()
    assert "recoveryCode" not in keys.keys_path().read_text(errors="replace")
    assert made.recovery_code is None


async def test_a_create_whose_answer_was_lost_still_hands_over_its_code() -> None:
    relay = MemoryRelay()

    class _Lost(Exception):
        pass

    real_put = relay.keys_put

    async def put_then_lose(frame):
        await real_put(frame)
        raise _Lost()

    relay.keys_put = put_then_lose
    with pytest.raises(_Lost):
        await keys.ensure(relay)
    assert keys.pending_path().exists() and recovery.pending_recovery_code() is None
    relay.keys_put = real_put
    made = await keys.ensure(relay)
    held = recovery.pending_recovery_code()
    assert held is not None and recovery.open_recovery(relay.blobs["recovery"], held["code"]) == made.r
    assert not keys.pending_path().exists()


async def test_ensure_issues_a_recovery_for_an_account_without_one() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    recovery.drop_pending_code()
    del relay.blobs["recovery"]
    keys._recovery_checked = False
    await keys.ensure(relay)
    held = recovery.pending_recovery_code()
    assert held is not None and recovery.open_recovery(relay.blobs["recovery"], held["code"]) == made.r


async def test_ensure_leaves_an_existing_recovery_alone() -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)
    before = relay.blobs["recovery"]
    recovery.drop_pending_code()
    keys._recovery_checked = False
    await keys.ensure(relay)
    assert relay.blobs["recovery"] is before and recovery.pending_recovery_code() is None


async def test_a_failed_recovery_check_does_not_stop_publishing() -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)
    keys._recovery_checked = False

    async def down():
        raise RelayError("UNAVAILABLE")

    relay.keys_get = down
    assert (await keys.ensure(relay)).ke == 1
    assert keys._recovery_checked is False


# ---- joining ---------------------------------------------------------------------


async def test_another_computer_joins_with_the_code_and_lists_itself() -> None:
    first = MemoryRelay("computer-a")
    made = await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first)
    with pytest.raises(keys.NeedsRecoveryCode):
        await keys.ensure(second)
    joined = await keys.join_with_code(second, _mistyped(code))
    assert (joined.ke, joined.k, joined.r) == (made.ke, made.k, made.r)
    assert keys.load() is not None and keys.load().r == made.r
    listed = crypto.open_keyring(made.r, first.blobs["keyring"])["computers"]
    assert [c["deviceId"] for c in listed] == ["computer-a", "computer-b"]
    account_pub = crypto.account_signing_key(made.r).public_key()
    for entry in listed:
        assert set(entry) == {"deviceId", "signingKey", "xpub", "cert"}
        assert entry["cert"]["deviceId"] == entry["deviceId"] and entry["cert"]["signingKey"] == entry["signingKey"]
        assert crypto.check_computer_cert(account_pub, made.ke, entry["cert"], entry["xpub"])
    assert listed[1]["signingKey"] == keys.pairing_public_key()
    assert listed[1]["xpub"] == keys.computer_exchange_public()
    assert second.computer_certs == [listed[1]["cert"]]


def test_a_cert_does_not_verify_for_another_epoch_device_or_key() -> None:
    r = crypto.random_key()
    pub = crypto.account_signing_key(r).public_key()
    xpub = keys.computer_exchange_public()
    cert = crypto.computer_cert(r, 1, "computer-a", keys.pairing_public_key(), xpub)
    assert crypto.check_computer_cert(pub, 1, cert, xpub)
    assert not crypto.check_computer_cert(pub, 2, cert, xpub)
    assert not crypto.check_computer_cert(pub, 1, {**cert, "deviceId": "computer-b"}, xpub)
    assert not crypto.check_computer_cert(pub, 1, {**cert, "signingKey": crypto.b64url(bytes(32))}, xpub)
    assert not crypto.check_computer_cert(crypto.account_signing_key(crypto.random_key()).public_key(), 1, cert,
                                          xpub)
    assert not crypto.check_computer_cert(pub, 1, None, xpub)


async def test_the_creating_computer_is_listed_with_its_own_cert() -> None:
    relay = MemoryRelay("computer-a")
    made = await keys.ensure(relay)
    (entry,) = crypto.open_keyring(made.r, relay.blobs["keyring"])["computers"]
    assert entry["deviceId"] == "computer-a" and entry["xpub"] == keys.computer_exchange_public()
    assert crypto.check_computer_cert(crypto.account_signing_key(made.r).public_key(), 1, entry["cert"], entry["xpub"])


def test_the_exchange_key_is_made_once() -> None:
    first = keys.computer_exchange_public()
    assert keys.computer_exchange_public() == first and len(crypto.from_b64url(first)) == 32


async def test_joining_again_does_not_write_the_keyring() -> None:
    first = MemoryRelay("computer-a")
    await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first)
    await keys.join_with_code(second, code)
    nonce = first.blobs["keyring"]["nonce"]
    keys.keys_path().unlink()

    async def no_write(frame):
        raise AssertionError("joined twice")

    second.keyring_join = no_write
    await keys.join_with_code(second, code)
    assert first.blobs["keyring"]["nonce"] == nonce


async def test_a_wrong_code_joins_nothing() -> None:
    first = MemoryRelay("computer-a")
    await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first)
    nonce = first.blobs["keyring"]["nonce"]
    with pytest.raises(recovery.WrongRecoveryCode):
        await keys.join_with_code(second, _another_code(code))
    with pytest.raises(recovery.BadRecoveryCode):
        await keys.join_with_code(second, "not a code")
    assert keys.load() is None and first.blobs["keyring"]["nonce"] == nonce


async def test_joining_never_takes_an_older_epoch_than_held() -> None:
    first = MemoryRelay("computer-a")
    made = await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    newer = keys.AccountKeys(ke=2, k=crypto.random_key(), data_private=crypto.new_data_key(), r=made.r)
    keys.save(newer)
    with pytest.raises(ValueError):
        await keys.join_with_code(first, code)
    assert keys.load().ke == 2 and keys.load().k == newer.k


async def test_joining_an_account_without_recovery_says_so() -> None:
    with pytest.raises(recovery.NoAccountRecovery):
        await keys.join_with_code(MemoryRelay(), recovery.new_recovery_code())


async def test_a_join_that_another_computer_beat_reads_the_keyring_again() -> None:
    first = MemoryRelay("computer-a")
    made = await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first)
    real_join = second.keyring_join
    raced = []

    async def beaten_once(frame):
        if not raced:
            # A third computer writes the keyring first.
            contents = crypto.open_keyring(made.r, first.blobs["keyring"])
            contents["computers"].append({"deviceId": "computer-c", "signingKey": crypto.b64url(bytes(32))})
            first.blobs["keyring"] = crypto.seal_keyring(made.r, made.ke, contents)
            raced.append(True)
        return await real_join(frame)

    second.keyring_join = beaten_once
    await keys.join_with_code(second, code)
    assert raced
    listed = crypto.open_keyring(made.r, first.blobs["keyring"])["computers"]
    assert [c["deviceId"] for c in listed] == ["computer-a", "computer-c", "computer-b"]


async def test_a_join_that_keeps_losing_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    first = MemoryRelay("computer-a")
    await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first)

    async def always_changed(frame):
        raise RelayError("KEYRING_CHANGED")

    second.keyring_join = always_changed
    with pytest.raises(RelayError) as refused:
        await keys.join_with_code(second, code)
    assert refused.value.code == "KEYRING_CHANGED" and keys.load() is None


async def test_the_relay_checks_a_join_as_the_protocol_says() -> None:
    first = MemoryRelay("computer-a")
    made = await keys.ensure(first)
    keyring = first.blobs["keyring"]
    contents = crypto.open_keyring(made.r, keyring)
    cert = crypto.computer_cert(made.r, 1, "computer-a", keys.pairing_public_key(), keys.computer_exchange_public())

    def frame(**change):
        return {"ke": 1, "base": keyring["nonce"], "keyring": crypto.seal_keyring(made.r, 1, contents),
                "cert": cert, **change}

    for change, code in (({"ke": 2}, "STALE_KEY"), ({"keyring": {**keyring, "ke": 2}}, "STALE_KEY"),
                         ({"base": "ZWxzZXdoZXJl"}, "KEYRING_CHANGED"),
                         ({"cert": {**cert, "deviceId": "computer-x"}}, "BAD_REQUEST")):
        with pytest.raises(RelayError) as refused:
            await first.keyring_join(frame(**change))
        assert refused.value.code == code and first.blobs["keyring"] is keyring
    first.rotating = True
    with pytest.raises(RelayError) as refused:
        await first.keyring_join(frame())
    assert refused.value.code == "ROTATING"
    first.rotating = False
    assert await first.keyring_join(frame()) == {"ke": 1}


# ---- replacing -------------------------------------------------------------------


async def test_replacing_makes_the_old_code_stop_working() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    old = recovery.pending_recovery_code()["code"]
    new = await keys.replace_recovery(relay)
    assert new != old and recovery.pending_recovery_code()["code"] == new
    assert recovery.open_recovery(relay.blobs["recovery"], new) == made.r
    with pytest.raises(recovery.WrongRecoveryCode):
        recovery.open_recovery(relay.blobs["recovery"], old)


async def test_a_computer_whose_r_was_replaced_cannot_replace_recovery() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    before = relay.blobs["recovery"]
    contents = crypto.open_keyring(made.r, relay.blobs["keyring"])
    relay.blobs["keyring"] = crypto.seal_keyring(crypto.random_key(), made.ke, contents)
    with pytest.raises(keys.NeedsRecoveryCode):
        await keys.replace_recovery(relay)
    assert relay.blobs["recovery"] is before


async def test_a_computer_without_keys_cannot_replace_recovery() -> None:
    with pytest.raises(keys.NeedsRecoveryCode):
        await keys.replace_recovery(MemoryRelay())


# ---- the window messages ---------------------------------------------------------


class _Session:
    def __init__(self, window: bool = True) -> None:
        self.navide_window = window
        self.sent: list[dict] = []

    async def send_json(self, frame: dict) -> None:
        self.sent.append(frame)


async def _ask(msg_type: str, payload: dict | None = None, *, window: bool = True) -> dict:
    session = _Session(window)
    await ws_handlers.lookup(msg_type)(session, "m1", msg_type, payload or {})
    (frame,) = session.sent
    return frame


def test_every_recovery_message_is_registered() -> None:
    for name, fn in agent_widgets_ws.HANDLERS.items():
        assert ws_handlers.lookup(name) is fn
    assert set(agent_widgets_ws.HANDLERS) == {
        "agent_widgets.summary", "agent_widgets.recovery.pending", "agent_widgets.recovery.confirm",
        "agent_widgets.recovery.join", "agent_widgets.recovery.replace"}


@pytest.mark.parametrize("name", ["agent_widgets.recovery.pending", "agent_widgets.recovery.confirm",
                                  "agent_widgets.recovery.join", "agent_widgets.recovery.replace"])
async def test_only_a_navide_window_reaches_the_recovery_messages(name: str) -> None:
    code = recovery.new_recovery_code()
    recovery.save_pending_code(code)
    frame = await _ask(name, {"last4": code[-4:], "code": code}, window=False)
    assert frame["ok"] is False and frame["error"]["code"] == "UNAUTHORIZED"
    assert code not in str(frame) and recovery.pending_recovery_code() is not None


async def test_the_window_reads_and_confirms_the_pending_code() -> None:
    assert (await _ask("agent_widgets.recovery.pending"))["payload"] == {"ok": True, "code": None,
                                                                         "elsewhere": None}
    relay = MemoryRelay()
    set_relay(relay)
    await keys.ensure(relay)
    assert relay.recovery_mark["deviceId"] == relay.device_id()
    assert (await _ask("agent_widgets.summary"))["payload"]["recoveryPending"] is True
    shown = (await _ask("agent_widgets.recovery.pending"))["payload"]
    assert len(shown["code"]) == 29 and shown["createdAt"]
    assert (await _ask("agent_widgets.recovery.confirm", {"last4": "!!!!"}))["payload"]["confirmed"] is False
    confirmed = await _ask("agent_widgets.recovery.confirm", {"last4": shown["code"][-4:]})
    assert confirmed["payload"]["confirmed"] is True
    assert relay.recovery_mark is None
    assert not recovery.pending_code_path().exists()
    assert (await _ask("agent_widgets.summary"))["payload"]["recoveryPending"] is False


def test_widgets_are_on_only_with_the_recovery_code_in_the_account_window() -> None:
    """Red when only one of the two is in: turn RECOVERY_CODE_IN_WINDOW on in
    the change that wires AccountModal.vue, and off if that wiring goes."""
    modal = Path(__file__).resolve().parents[2] / "src/renderer/src/components/AccountModal.vue"
    source = modal.read_text(encoding="utf-8")
    shown = all(f"'agent_widgets.recovery.{name}'" in source for name in ("pending", "confirm", "join"))
    wired = shown and ':recovery="recovery"' in source and '@enter-recovery=' in source
    assert recovery.RECOVERY_CODE_IN_WINDOW is wired


async def test_joining_sends_the_widgets_that_waited_for_the_code() -> None:
    first = MemoryRelay("computer-a")
    await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first)
    set_relay(second)
    waiting = await service.publish(
        {"v": 1, "id": "build", "title": "Build", "layouts": {"small": {"type": "text", "bind": "$.name"}},
         "data": {"name": "Navide"}}, "")
    assert waiting["delivery"] == "waiting" and waiting["waiting_reason"] == "needs_recovery_code"
    assert (await _ask("agent_widgets.recovery.join", {"code": code}))["ok"] is True
    assert (await service.list_widgets())["widgets"][0]["delivery"] == "sent" and len(second.envelopes) == 1


async def test_join_and_replace_without_a_relay_answer_no_relay() -> None:
    for name in ("agent_widgets.recovery.join", "agent_widgets.recovery.replace"):
        frame = await _ask(name, {"code": recovery.new_recovery_code()})
        assert frame["ok"] is False and frame["error"]["code"] == "no_relay"


async def test_join_answers_each_refusal_by_its_own_code() -> None:
    first = MemoryRelay("computer-a")
    await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first)
    set_relay(second)
    bad = await _ask("agent_widgets.recovery.join", {"code": "nope"})
    wrong = await _ask("agent_widgets.recovery.join", {"code": _another_code(code)})
    assert bad["error"]["code"] == "bad_code" and wrong["error"]["code"] == "wrong_code"
    joined = await _ask("agent_widgets.recovery.join", {"code": recovery.format_code(code)})
    assert joined["ok"] is True and joined["payload"] == {"ok": True, "ke": 1}
    set_relay(MemoryRelay("computer-z"))
    keys._reset_for_test()
    none = await _ask("agent_widgets.recovery.join", {"code": code})
    assert none["error"]["code"] == "no_recovery"


async def test_replace_answers_the_new_code_and_leaves_it_pending() -> None:
    relay = MemoryRelay()
    set_relay(relay)
    await keys.ensure(relay)
    recovery.drop_pending_code()
    frame = await _ask("agent_widgets.recovery.replace")
    shown = frame["payload"]["code"]
    assert recovery.normalize_code(shown) == recovery.pending_recovery_code()["code"]
    keys._reset_for_test()
    refused = await _ask("agent_widgets.recovery.replace")
    assert refused["error"]["code"] == "needs_recovery_code"


# ---- replacing: compare-and-set, the same blob on every try, the losing side --------


@pytest.fixture
def no_pause(monkeypatch: pytest.MonkeyPatch):
    async def pause() -> None:
        return None

    monkeypatch.setattr(keys, "_retry_pause", pause)


def _cas(relay: MemoryRelay, r: bytes) -> dict:
    """What another computer of the account sends to replace ``recovery``."""
    keyring, held = relay.blobs["keyring"], relay.blobs.get("recovery")
    return {"ke": keyring["ke"], "base": keyring["nonce"], "recoveryBase": held["nonce"] if held else None,
            "recovery": recovery.wrap_recovery(r, recovery.new_recovery_code())}


def _signed(relay: MemoryRelay, frame: dict) -> dict:
    """``frame`` with the ``sig`` a recovery put carries, by this computer's
    pairing key (the one its cert names); unchanged when it holds no field
    to sign, which the relay refuses as malformed first."""
    from agent_team_backend import device_signing

    try:
        return {**frame, "sig": crypto.sign_recovery_put(device_signing.private_key(), relay.device_id(), frame)}
    except (KeyError, TypeError, ValueError, AttributeError):
        return frame


def _other_replaces(relay: MemoryRelay, r: bytes):
    async def go() -> None:
        await MemoryRelay.keys_put(relay, _signed(relay, _cas(relay, r)))
    return go


def _other_joins(relay: MemoryRelay, r: bytes):
    """Another computer's keyring.join: the keyring moves, recovery does not."""
    async def go() -> None:
        keyring = relay.blobs["keyring"]
        contents = crypto.open_keyring(r, keyring)
        relay.blobs["keyring"] = crypto.seal_keyring(r, keyring["ke"], contents)
    return go


def _before_first_put(relay: MemoryRelay, act) -> list:
    real = relay.keys_put
    done: list = []

    async def put(frame):
        if not done and "recovery" in frame:
            done.append(True)
            await act()
        return await real(frame)

    relay.keys_put = put
    return done


async def test_the_relay_checks_a_recovery_put_in_order_and_names_what_moved() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    held = relay.blobs["recovery"]
    good = _cas(relay, made.r)
    cases = (({"ke": 2}, "STALE_KEY"), ({"base": "ZWxzZXdoZXJl"}, "KEYRING_CHANGED"),
             ({"recoveryBase": "ZWxzZXdoZXJl"}, "KEYRING_CHANGED"), ({"recoveryBase": None}, "KEYRING_CHANGED"))
    for change, code in cases:
        with pytest.raises(RelayError) as refused:
            await relay.keys_put(_signed(relay, {**good, **change}))
        assert refused.value.code == code and relay.blobs["recovery"] is held
        if code == "KEYRING_CHANGED":
            assert refused.value.details == {"ke": 1, "keyringNonce": relay.blobs["keyring"]["nonce"],
                                             "recoveryNonce": held["nonce"]}
    for name in ("recoveryBase", "base", "ke"):
        missing = dict(good)
        del missing[name]
        relay.rotating = True  # BAD_REQUEST comes before ROTATING
        with pytest.raises(RelayError) as refused:
            await relay.keys_put(_signed(relay, missing))
        assert refused.value.code == "BAD_REQUEST" and relay.blobs["recovery"] is held
    with pytest.raises(RelayError) as refused:
        await relay.keys_put(_signed(relay, good))
    assert refused.value.code == "ROTATING" and relay.blobs["recovery"] is held
    relay.rotating = False
    with pytest.raises(RelayError) as refused:
        await relay.keys_put(_signed(relay, {**good, "ke": 2}))
    assert refused.value.details == {"ke": 1, "notice": relay.blobs["dataKeyNotice"]}
    answer = {"ke": 1, "recoveryNonce": good["recovery"]["nonce"]}
    assert await relay.keys_put(_signed(relay, good)) == answer and relay.blobs["recovery"] is good["recovery"]
    # The same blob again is a success, whatever its bases say now.
    assert await relay.keys_put(_signed(relay, {**good, "ke": 9, "base": "eA", "recoveryBase": "eQ"})) == answer
    assert relay.blobs["recovery"] is good["recovery"]


async def test_the_pending_file_holds_the_blob_before_it_is_sent() -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)
    replaced = relay.blobs["recovery"]["nonce"]
    seen: list = []
    real = relay.keys_put

    async def put(frame):
        seen.append(recovery.pending_recovery_code())
        return await real(frame)

    relay.keys_put = put
    code = await keys.replace_recovery(relay)
    (held,) = seen
    assert held["code"] == code and held["replaces"] == replaced and held["blob"] == relay.blobs["recovery"]


async def test_a_put_that_landed_but_lost_its_answer_keeps_the_code(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    real = relay.keys_put

    class _Lost(Exception):
        pass

    async def lands_then_lost(frame):
        await real(frame)
        raise _Lost()

    relay.keys_put = lands_then_lost
    with pytest.raises(_Lost):
        await keys.replace_recovery(relay)
    held = recovery.pending_recovery_code()
    assert held is not None and relay.blobs["recovery"] == held["blob"]
    relay.keys_put = real
    keys._recovery_checked = False
    await keys.ensure(relay)
    after = recovery.pending_recovery_code()
    assert after is not None and after["code"] == held["code"]
    assert recovery.open_recovery(relay.blobs["recovery"], held["code"]) == made.r


async def test_a_put_that_did_not_land_is_sent_again_as_the_same_blob() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    real = relay.keys_put

    async def lost(frame):
        raise ConnectionError()

    relay.keys_put = lost
    with pytest.raises(ConnectionError):
        await keys.replace_recovery(relay)
    held = recovery.pending_recovery_code()
    sent: list = []

    async def record(frame):
        sent.append(frame)
        return await real(frame)

    relay.keys_put = record
    keys._recovery_checked = False
    await keys.ensure(relay)
    assert [f["recovery"] for f in sent] == [held["blob"]]
    assert recovery.open_recovery(relay.blobs["recovery"], held["code"]) == made.r
    assert recovery.pending_recovery_code()["code"] == held["code"]


async def test_a_put_that_landed_but_answered_keyring_changed_is_a_success() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    real = relay.keys_put

    async def lands_then_refuses(frame):
        await real(frame)
        keyring = relay.blobs["keyring"]
        raise RelayError("KEYRING_CHANGED", details={"ke": 1, "keyringNonce": keyring["nonce"],
                                                     "recoveryNonce": relay.blobs["recovery"]["nonce"]})

    relay.keys_put = lands_then_refuses
    code = await keys.replace_recovery(relay)
    assert recovery.pending_recovery_code()["code"] == code
    assert recovery.open_recovery(relay.blobs["recovery"], code) == made.r


async def test_two_computers_replacing_at_once_one_wins_the_other_stops() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    _before_first_put(relay, _other_replaces(relay, made.r))
    with pytest.raises(recovery.RecoveryChanged):
        await keys.replace_recovery(relay)
    assert recovery.pending_recovery_code() is None


async def test_the_losing_side_writes_no_new_code_of_its_own() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    _before_first_put(relay, _other_replaces(relay, made.r))
    sent: list = []
    real = relay.keys_put

    async def record(frame):
        sent.append(frame)
        return await real(frame)

    relay.keys_put = record
    with pytest.raises(recovery.RecoveryChanged):
        await keys.replace_recovery(relay)
    winner_nonce = relay.blobs["recovery"]["nonce"]
    assert len(sent) == 1 and sent[0]["recovery"]["nonce"] != winner_nonce


async def test_two_computers_issuing_the_first_recovery_at_once(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    recovery.drop_pending_code()
    del relay.blobs["recovery"]
    _before_first_put(relay, _other_replaces(relay, made.r))
    keys._recovery_checked = False
    await keys.ensure(relay)
    assert recovery.pending_recovery_code() is None
    assert relay.blobs["recovery"] is not None and keys._recovery_checked is True


async def test_the_automatic_issue_and_a_manual_replace_at_once() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    recovery.drop_pending_code()
    del relay.blobs["recovery"]
    # The manual replace on another computer lands first.
    _before_first_put(relay, _other_replaces(relay, made.r))
    keys._recovery_checked = False
    await keys.ensure(relay)
    assert recovery.pending_recovery_code() is None
    # And the other way round: the automatic issue (another computer) lands first.
    del relay.blobs["recovery"]
    _before_first_put(relay, _other_replaces(relay, made.r))
    with pytest.raises(recovery.RecoveryChanged):
        await keys.replace_recovery(relay)
    assert recovery.pending_recovery_code() is None


async def test_a_replace_still_lands_when_a_join_moved_the_keyring(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    done = _before_first_put(relay, _other_joins(relay, made.r))
    sent: list = []
    inner = relay.keys_put

    async def record(frame):
        sent.append(frame["recovery"])
        return await inner(frame)

    relay.keys_put = record
    code = await keys.replace_recovery(relay)
    assert done and len(sent) == 2 and sent[0] == sent[1]
    assert recovery.open_recovery(relay.blobs["recovery"], code) == made.r
    assert recovery.pending_recovery_code()["code"] == code


async def test_a_refused_replace_puts_the_pending_code_back() -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)
    before = recovery.pending_recovery_code()

    async def refuse(frame):
        raise RelayError("BAD_REQUEST")

    relay.keys_put = refuse
    with pytest.raises(RelayError):
        await keys.replace_recovery(relay)
    assert recovery.pending_recovery_code() == before
    recovery.drop_pending_code()
    with pytest.raises(RelayError):
        await keys.replace_recovery(relay)
    assert recovery.pending_recovery_code() is None


async def test_rotating_keeps_the_code_and_its_blob_for_later() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    relay.rotating = True
    with pytest.raises(RelayError) as refused:
        await keys.replace_recovery(relay)
    assert refused.value.code == "ROTATING"
    held = recovery.pending_recovery_code()
    assert held is not None and "blob" in held
    relay.rotating = False
    keys._recovery_checked = False
    await keys.ensure(relay)
    assert relay.blobs["recovery"] == held["blob"]
    assert recovery.open_recovery(relay.blobs["recovery"], held["code"]) == made.r


async def test_a_replace_never_writes_with_an_r_the_keyring_no_longer_opens(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    before = relay.blobs["recovery"]

    async def rotate_r() -> None:
        contents = crypto.open_keyring(made.r, relay.blobs["keyring"])
        relay.blobs["keyring"] = crypto.seal_keyring(crypto.random_key(), made.ke, contents)

    _before_first_put(relay, rotate_r)
    with pytest.raises(keys.NeedsRecoveryCode):
        await keys.replace_recovery(relay)
    assert relay.blobs["recovery"] is before and recovery.pending_recovery_code() is None


# ---- low findings: one Argon2id per recovery blob, malformed keyrings -----------------


async def test_a_join_retry_does_not_run_argon2id_again(monkeypatch: pytest.MonkeyPatch, no_pause) -> None:
    first = MemoryRelay("computer-a")
    await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first)
    runs: list = []
    real = recovery.open_recovery

    def counted(blob, typed):
        runs.append(True)
        return real(blob, typed)

    monkeypatch.setattr(recovery, "open_recovery", counted)

    async def always_changed(frame):
        raise RelayError("KEYRING_CHANGED")

    second.keyring_join = always_changed
    with pytest.raises(RelayError):
        await keys.join_with_code(second, code)
    assert len(runs) == 1


async def test_a_malformed_keyring_is_a_value_error_not_a_key_error() -> None:
    first = MemoryRelay("computer-a")
    made = await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first)
    del first.blobs["dataKeyNotice"]
    with pytest.raises(ValueError):
        await keys.join_with_code(second, code)
    with pytest.raises(ValueError):
        keys._from_stored({"keyring": first.blobs["keyring"]}, made.r)


async def test_join_and_replace_answer_bad_keys_for_malformed_blobs() -> None:
    first = MemoryRelay("computer-a")
    await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first)
    set_relay(second)
    del first.blobs["dataKeyNotice"]
    frame = await _ask("agent_widgets.recovery.join", {"code": code})
    assert frame["ok"] is False and frame["error"]["code"] == "bad_keys"


async def test_replace_answers_recovery_changed_to_the_window() -> None:
    relay = MemoryRelay()
    set_relay(relay)
    made = await keys.ensure(relay)
    _before_first_put(relay, _other_replaces(relay, made.r))
    frame = await _ask("agent_widgets.recovery.replace")
    assert frame["ok"] is False and frame["error"]["code"] == "recovery_changed"


async def test_a_resend_of_the_same_blob_is_a_success(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    real = relay.keys_put
    answers: list = []

    async def lands_twice(frame):
        answers.append(await real(frame))
        answers.append(await real(frame))
        return answers[-1]

    relay.keys_put = lands_twice
    code = await keys.replace_recovery(relay)
    nonce = relay.blobs["recovery"]["nonce"]
    assert answers == [{"ke": 1, "recoveryNonce": nonce}, {"ke": 1, "recoveryNonce": nonce}]
    assert recovery.open_recovery(relay.blobs["recovery"], code) == made.r


async def test_stale_key_reads_again_and_sends_the_same_blob(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    real = relay.keys_put
    sent: list = []

    async def stale_once(frame):
        sent.append(frame["recovery"])
        if len(sent) == 1:
            raise RelayError("STALE_KEY", details={"ke": 1, "notice": relay.blobs["dataKeyNotice"]})
        return await real(frame)

    relay.keys_put = stale_once
    code = await keys.replace_recovery(relay)
    assert len(sent) == 2 and sent[0] == sent[1]
    assert recovery.open_recovery(relay.blobs["recovery"], code) == made.r


async def test_every_keyring_changed_names_all_three(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    recovery.drop_pending_code()
    del relay.blobs["recovery"]
    frame = _cas(relay, made.r)
    for change in ({"base": "ZWxzZXdoZXJl"}, {"recoveryBase": "ZWxzZXdoZXJl"}):
        with pytest.raises(RelayError) as refused:
            await relay.keys_put(_signed(relay, {**frame, **change}))
        assert refused.value.code == "KEYRING_CHANGED"
        assert refused.value.details == {"ke": 1, "keyringNonce": relay.blobs["keyring"]["nonce"],
                                         "recoveryNonce": None}


async def test_the_relay_compares_the_whole_blob_field_by_field() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    held = relay.blobs["recovery"]
    frame = {"ke": 1, "base": relay.blobs["keyring"]["nonce"], "recoveryBase": held["nonce"]}
    assert await relay.keys_put(_signed(relay, {**frame, "recovery": dict(held)})) == {"ke": 1, "recoveryNonce": held["nonce"]}
    # The same nonce with any other field changed is a replay, not a success.
    others = [{**held, name: recovery.wrap_recovery(made.r, recovery.new_recovery_code())[name]}
              for name in ("salt", "ct")]
    others += [{**held, "params": {**held["params"], name: value}}
               for name, value in (("m", 65537), ("t", 4), ("p", 2), ("v", 16))]
    for other in others:
        with pytest.raises(RelayError) as refused:
            await relay.keys_put(_signed(relay, {**frame, "recovery": other}))
        assert refused.value.code == "BAD_REQUEST" and refused.value.details == {"reason": "recovery_replayed"}
    for broken in ({**held, "extra": 1}, {k: v for k, v in held.items() if k != "ct"},
                   {**held, "params": {**held["params"], "extra": 1}},
                   {**held, "params": {k: v for k, v in held["params"].items() if k != "p"}}):
        with pytest.raises(RelayError) as refused:
            await relay.keys_put(_signed(relay, {**frame, "recovery": broken}))
        assert refused.value.code == "BAD_REQUEST"
    assert relay.blobs["recovery"] is held


async def test_stale_key_with_r_replaced_drops_the_code_and_stops(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    before = relay.blobs["recovery"]
    real = relay.keys_put

    async def epoch_and_r_move(frame):
        contents = crypto.open_keyring(made.r, relay.blobs["keyring"])
        relay.blobs["keyring"] = crypto.seal_keyring(crypto.random_key(), 2, contents)
        relay.keys_put = real
        raise RelayError("STALE_KEY", details={"ke": 2, "notice": None})

    relay.keys_put = epoch_and_r_move
    with pytest.raises(keys.NeedsRecoveryCode):
        await keys.replace_recovery(relay)
    assert relay.blobs["recovery"] is before and recovery.pending_recovery_code() is None


async def test_stale_key_with_the_same_r_sends_the_same_blob_with_the_new_epoch(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    real = relay.keys_put
    sent: list = []

    async def epoch_moves(frame):
        sent.append(frame)
        if len(sent) == 1:
            contents = crypto.open_keyring(made.r, relay.blobs["keyring"])
            relay.blobs["keyring"] = crypto.seal_keyring(made.r, 2, contents)
            raise RelayError("STALE_KEY", details={"ke": 2, "notice": None})
        return await real(frame)

    relay.keys_put = epoch_moves
    code = await keys.replace_recovery(relay)
    assert [f["ke"] for f in sent] == [1, 2] and sent[0]["recovery"] == sent[1]["recovery"]
    assert sent[1]["base"] == relay.blobs["keyring"]["nonce"]
    assert recovery.open_recovery(relay.blobs["recovery"], code) == made.r



# ---- the recovery put's signature, and replayed nonces ----------------------------


def test_the_signature_format_is_the_relays() -> None:
    blob = {"salt": "c2FsdA", "nonce": "bm9uY2U", "ct": "Y3Q",
            "params": {"alg": "argon2id", "v": 19, "m": 65536, "t": 3, "p": 4}}
    digest = crypto.sha256hex("c2FsdA\nbm9uY2U\nY3Q\nargon2id\n19\n65536\n3\n4")
    assert crypto.recovery_digest(blob) == digest
    assert crypto.recovery_put_message("dev-1", 2, "base-n", None, blob) == \
        f"navide/widget-recovery-put/v1\ndev-1\n2\nbase-n\n\n{digest}".encode()
    assert crypto.recovery_put_message("dev-1", 2, "base-n", "rb", blob) == \
        f"navide/widget-recovery-put/v1\ndev-1\n2\nbase-n\nrb\n{digest}".encode()


async def test_every_replace_put_is_signed_and_verifies() -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)
    assert [c["deviceId"] for c in relay.computer_certs] == ["memory-computer"]
    sent: list = []
    real = relay.keys_put

    async def record(frame):
        sent.append(frame)
        return await real(frame)

    relay.keys_put = record
    await keys.replace_recovery(relay)
    (frame,) = sent
    assert crypto.check_recovery_put(keys.pairing_public_key(), relay.device_id(), frame)
    assert not crypto.check_recovery_put(keys.pairing_public_key(), "another-computer", frame)


async def test_a_bad_signature_or_a_revoked_computer_is_refused() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    from agent_team_backend import device_signing

    frame = _cas(relay, made.r)
    good = {**frame, "sig": crypto.sign_recovery_put(device_signing.private_key(), relay.device_id(), frame)}
    other_key = crypto.account_signing_key(crypto.random_key())
    for broken in ({**good, "sig": crypto.sign_recovery_put(other_key, relay.device_id(), frame)},
                   {**good, "sig": crypto.sign_recovery_put(device_signing.private_key(), "another", frame)},
                   {**good, "base": "eA"}, {**good, "sig": "@@"}):
        with pytest.raises(RelayError) as refused:
            await relay.keys_put(broken)
        assert refused.value.code == "BAD_REQUEST"
    relay.revoked.add(relay.device_id())
    for refused_frame in (good, frame):  # signed or not
        with pytest.raises(RelayError) as refused:
            await relay.keys_put(refused_frame)
        assert refused.value.code == "REVOKED"
    relay.revoked.clear()
    assert (await relay.keys_put(good))["recoveryNonce"] == frame["recovery"]["nonce"]


async def test_a_resend_is_signed_again_for_the_new_base(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    _before_first_put(relay, _other_joins(relay, made.r))
    sent: list = []
    inner = relay.keys_put

    async def record(frame):
        sent.append(frame)
        return await inner(frame)

    relay.keys_put = record
    await keys.replace_recovery(relay)
    assert len(sent) == 2 and sent[0]["base"] != sent[1]["base"] and sent[0]["sig"] != sent[1]["sig"]
    assert all(crypto.check_recovery_put(keys.pairing_public_key(), relay.device_id(), f) for f in sent)


async def test_an_old_recovery_sent_again_is_refused_as_replayed() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    old = relay.blobs["recovery"]
    await MemoryRelay.keys_put(relay, _signed(relay, _cas(relay, made.r)))
    replay = {"ke": 1, "base": relay.blobs["keyring"]["nonce"],
              "recoveryBase": relay.blobs["recovery"]["nonce"], "recovery": old}
    with pytest.raises(RelayError) as refused:
        await relay.keys_put(_signed(relay, replay))
    assert refused.value.code == "BAD_REQUEST" and refused.value.details == {"reason": "recovery_replayed"}
    assert relay.blobs["recovery"] is not old



# ---- local checks before signing, the relay's order, recovery_replayed --------------


def _good_frame(relay: MemoryRelay, r: bytes) -> dict:
    return _cas(relay, r)


@pytest.mark.parametrize("change", [
    {"ke": 1.0}, {"ke": True}, {"recoveryBase": ""}, {"base": "eA=="}, {"base": "e+A"},
    {"recovery": "params.m=65536.0"}, {"recovery": "params.alg=argon2i"}, {"recovery": "nonce=short"},
    {"recovery": "nonce=padded"}, {"recovery": "salt=padded"}, {"recovery": "extra"}, {"drop": "recoveryBase"},
])
async def test_a_malformed_put_is_refused_before_signing_and_by_the_relay(change: dict) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    frame = _good_frame(relay, made.r)
    blob = dict(frame["recovery"])
    blob["params"] = dict(blob["params"])
    edit = change.get("recovery")
    if edit == "params.m=65536.0":
        blob["params"]["m"] = 65536.0
    elif edit == "params.alg=argon2i":
        blob["params"]["alg"] = "argon2i"
    elif edit == "nonce=short":
        blob["nonce"] = blob["nonce"][:12]
    elif edit == "nonce=padded":
        blob["nonce"] = blob["nonce"][:14] + "=="
    elif edit == "salt=padded":
        blob["salt"] = blob["salt"] + "=="
    elif edit == "extra":
        blob["extra"] = "x"
    frame = {**frame, "recovery": blob, **{k: v for k, v in change.items() if k not in ("recovery", "drop")}}
    if "drop" in change:
        del frame[change["drop"]]
    with pytest.raises(ValueError):
        crypto.check_recovery_frame(frame)
    with pytest.raises(RelayError) as refused:
        await relay.keys_put(frame)
    assert refused.value.code == "BAD_REQUEST"


def test_the_digest_refuses_a_float_and_matches_the_integer_one() -> None:
    blob = recovery.wrap_recovery(crypto.random_key(), recovery.new_recovery_code())
    as_float = {**blob, "params": {**blob["params"], "m": 65536.0}}
    with pytest.raises(ValueError):
        crypto.recovery_digest(as_float)
    with pytest.raises(ValueError):
        crypto.recovery_put_message("dev", 1.0, "eA", None, blob)
    assert crypto.recovery_digest({**blob, "params": {**blob["params"], "m": int(65536.0)}}) == \
        crypto.recovery_digest(blob)
    assert "65536" in "\n".join(str(v) for v in blob["params"].values())


async def test_the_first_issue_sends_a_null_recovery_base() -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)
    recovery.drop_pending_code()
    del relay.blobs["recovery"]
    sent: list = []
    real = relay.keys_put

    async def record(frame):
        sent.append(frame)
        return await real(frame)

    relay.keys_put = record
    keys._recovery_checked = False
    await keys.ensure(relay)
    (frame,) = sent
    assert "recoveryBase" in frame and frame["recoveryBase"] is None


async def test_the_relay_checks_the_signature_before_rotating_and_replay_before_epoch() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    from agent_team_backend import device_signing

    frame = _good_frame(relay, made.r)
    bad = {**frame, "sig": crypto.sign_recovery_put(crypto.account_signing_key(made.r), relay.device_id(), frame)}
    relay.rotating = True
    with pytest.raises(RelayError) as refused:
        await relay.keys_put(bad)
    assert refused.value.code == "BAD_REQUEST"
    relay.rotating = False
    old = relay.blobs["recovery"]
    await relay.keys_put(_signed(relay, frame))
    assert old["nonce"] in relay.replaced_nonces and frame["recovery"]["nonce"] not in relay.replaced_nonces
    replay = {"ke": 9, "base": relay.blobs["keyring"]["nonce"], "recoveryBase": frame["recovery"]["nonce"],
              "recovery": old}
    replay["sig"] = crypto.sign_recovery_put(device_signing.private_key(), relay.device_id(), replay)
    with pytest.raises(RelayError) as refused:
        await relay.keys_put(replay)
    assert refused.value.code == "BAD_REQUEST" and refused.value.details == {"reason": "recovery_replayed"}


async def test_recovery_replayed_is_logged_and_never_sent_again(caplog) -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)
    before = recovery.pending_recovery_code()
    sent: list = []

    async def replayed(frame):
        sent.append(frame)
        raise RelayError("BAD_REQUEST", details={"reason": "recovery_replayed"})

    relay.keys_put = replayed
    with pytest.raises(RelayError) as refused:
        await keys.replace_recovery(relay)
    assert refused.value.details == {"reason": "recovery_replayed"} and len(sent) == 1
    assert recovery.pending_recovery_code() == before
    assert "replayed" in caplog.text



# ---- MemoryRelay as the Navide-Server answers ---------------------------------------


def _sig_of(frame: dict) -> str:
    from agent_team_backend import device_signing

    return crypto.sign_recovery_put(device_signing.private_key(), "memory-computer", frame)


async def test_signature_refusals_say_why() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    frame = _cas(relay, made.r)
    other_key = crypto.account_signing_key(crypto.random_key())
    with pytest.raises(RelayError) as refused:
        await relay.keys_put({**frame, "sig": crypto.sign_recovery_put(other_key, relay.device_id(), frame)})
    assert refused.value.details == {"reason": "bad_signature"}
    with pytest.raises(RelayError) as refused:
        await relay.keys_put({**frame, "sig": "@@"})
    assert refused.value.code == "BAD_REQUEST" and refused.value.details == {}
    relay.computer_certs = []
    with pytest.raises(RelayError) as refused:
        await relay.keys_put({**frame, "sig": _sig_of(frame)})
    assert refused.value.details == {"reason": "no_cert"}


async def test_a_revoked_computer_is_refused_for_every_frame() -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)
    relay.revoked.add(relay.device_id())
    for call in (relay.keys_get(), relay.keys_put({"ke": 1}), relay.keyring_join({}),
                 relay.put({"wid": "w", "ke": 1, "kind": "def", "rev": 1})):
        with pytest.raises(RelayError) as refused:
            await call
        assert refused.value.code == "REVOKED"


async def test_the_first_keys_need_the_cert_and_all_three_blobs() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(MemoryRelay())
    good = keys._create_frame(relay, made, recovery.wrap_recovery(made.r, recovery.new_recovery_code()))
    other = {**good["cert"], "deviceId": "another-computer"}
    for broken in ({k: v for k, v in good.items() if k != "cert"}, {**good, "cert": other},
                   {**good, "cert": {**good["cert"], "sig": "short"}}, {**good, "cert": {**good["cert"], "x": 1}},
                   {k: v for k, v in good.items() if k != "dataKeyNotice"},
                   {**good, "recovery": {**good["recovery"], "salt": "AAAA"}}):
        with pytest.raises(RelayError) as refused:
            await relay.keys_put(broken)
        assert refused.value.code == "BAD_REQUEST"
        assert "keyring" not in relay.blobs
    assert await relay.keys_put(good) == {"ke": 1}
    assert relay.computer_certs == [good["cert"]]


async def test_no_keys_yet_is_not_found() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(MemoryRelay())
    blob = recovery.wrap_recovery(made.r, recovery.new_recovery_code())
    with pytest.raises(RelayError) as refused:
        await relay.keys_put({"ke": 1, "base": "eA", "recoveryBase": None, "recovery": blob})
    assert refused.value.code == "NOT_FOUND" and "recovery" not in relay.blobs
    me = keys._computer_entry(made.r, 1, relay.device_id())
    with pytest.raises(RelayError) as refused:
        await relay.keyring_join({"ke": 1, "base": "eA", "keyring": {"ke": 1}, "cert": me["cert"]})
    assert refused.value.code == "NOT_FOUND"


async def test_recovery_and_keyring_together_are_refused() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    frame = {**_cas(relay, made.r), "keyring": relay.blobs["keyring"]}
    with pytest.raises(RelayError) as refused:
        await relay.keys_put(frame)
    assert refused.value.code == "BAD_REQUEST"


async def test_keyring_changes_carry_all_three_nonces_and_stale_carries_the_notice() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    ring = relay.blobs["keyring"]
    expected = {"ke": ring["ke"], "keyringNonce": ring["nonce"], "recoveryNonce": relay.blobs["recovery"]["nonce"]}
    with pytest.raises(RelayError) as refused:
        await relay.keys_put({"ke": ring["ke"], "base": "eA", "keyring": ring})
    assert refused.value.code == "KEYRING_CHANGED" and refused.value.details == expected
    me = keys._computer_entry(made.r, ring["ke"], relay.device_id())
    join = {"ke": ring["ke"], "base": "eA", "keyring": ring, "cert": me["cert"]}
    with pytest.raises(RelayError) as refused:
        await relay.keyring_join(join)
    assert refused.value.code == "KEYRING_CHANGED" and refused.value.details == expected
    with pytest.raises(RelayError) as refused:
        await relay.keyring_join({**join, "ke": ring["ke"] + 1})
    assert refused.value.code == "STALE_KEY"
    assert refused.value.details == {"ke": ring["ke"], "notice": relay.blobs["dataKeyNotice"]}


async def test_a_malformed_join_is_refused_before_rotating_and_the_list_is_bounded() -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    ring = relay.blobs["keyring"]
    me = keys._computer_entry(made.r, ring["ke"], relay.device_id())
    relay.rotating = True
    for broken in ({"ke": 1, "base": ring["nonce"], "keyring": "x", "cert": me["cert"]},
                   {"ke": 1, "base": ring["nonce"], "keyring": ring, "cert": {**me["cert"], "sig": "x"}}):
        with pytest.raises(RelayError) as refused:
            await relay.keyring_join(broken)
        assert refused.value.code == "BAD_REQUEST"
    relay.rotating = False
    relay.computer_certs = [{**me["cert"], "deviceId": f"computer-{n:03d}"} for n in range(64)]
    with pytest.raises(RelayError) as refused:
        await relay.keyring_join({"ke": ring["ke"], "base": ring["nonce"], "keyring": ring, "cert": me["cert"]})
    assert refused.value.code == "BAD_REQUEST"


@pytest.mark.parametrize("change", [
    {"ke": 0}, {"base": ""}, {"base": "e" * 257}, {"recoveryBase": "e" * 257},
    {"recovery": "salt=short"}, {"recovery": "v=18"}, {"recovery": "m=262145"}, {"recovery": "t=11"},
    {"recovery": "p=9"}, {"recovery": "m<8p"}, {"recovery": "huge"},
])
async def test_the_local_check_matches_the_relay_limits_and_the_argon2_limits(change: dict) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    frame = _cas(relay, made.r)
    blob = dict(frame["recovery"])
    blob["params"] = dict(blob["params"])
    edit = change.get("recovery")
    if edit == "salt=short":
        blob["salt"] = blob["salt"][:10]
    elif edit == "v=18":
        blob["params"]["v"] = 18
    elif edit == "m=262145":
        blob["params"]["m"] = 262145
    elif edit == "t=11":
        blob["params"]["t"] = 11
    elif edit == "p=9":
        blob["params"]["p"] = 9
    elif edit == "m<8p":
        blob["params"].update(m=24, p=4)
    elif edit == "huge":
        blob["ct"] = "A" * (64 * 1024)
    frame = {**frame, "recovery": blob, **{k: v for k, v in change.items() if k != "recovery"}}
    with pytest.raises(ValueError):
        crypto.check_recovery_frame(frame)


async def test_no_cert_adds_this_computer_once_and_the_replace_lands(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    relay.computer_certs = []  # an account whose list lost this computer
    joins: list = []
    real_join = relay.keyring_join

    async def record(frame):
        joins.append(frame)
        return await real_join(frame)

    relay.keyring_join = record
    code = await keys.replace_recovery(relay)
    assert len(joins) == 1 and [c["deviceId"] for c in relay.computer_certs] == [relay.device_id()]
    assert recovery.open_recovery(relay.blobs["recovery"], code) == made.r


async def test_a_second_no_cert_stops(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    before = relay.blobs["recovery"]

    async def keeps_no_cert(frame):
        raise RelayError("BAD_REQUEST", details={"reason": "no_cert"})

    relay.keys_put = keeps_no_cert
    joins: list = []

    async def join(frame):
        joins.append(frame)
        return {"ke": made.ke}

    relay.keyring_join = join
    with pytest.raises(RelayError) as refused:
        await keys.replace_recovery(relay)
    assert refused.value.details == {"reason": "no_cert"} and len(joins) == 1
    assert relay.blobs["recovery"] == before


async def test_no_cert_with_an_r_that_no_longer_opens_needs_the_code(no_pause) -> None:
    relay = MemoryRelay()
    made = await keys.ensure(relay)
    relay.computer_certs = []
    other_r = crypto.random_key()
    relay.blobs["keyring"] = crypto.seal_keyring(other_r, made.ke, {"k": "x"})
    with pytest.raises(keys.NeedsRecoveryCode):
        await keys.replace_recovery(relay)
