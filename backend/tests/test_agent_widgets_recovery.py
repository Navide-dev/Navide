"""The recovery code: its format, Argon2id wrapping, the create that carries
it, joining with it, replacing it and confirming it."""

from __future__ import annotations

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
        assert crypto.check_computer_cert(account_pub, made.ke, entry["cert"])
    assert listed[1]["signingKey"] == keys.pairing_public_key()
    assert listed[1]["xpub"] == keys.computer_exchange_public()
    assert second.computer_certs == [listed[1]["cert"]]


def test_a_cert_does_not_verify_for_another_epoch_device_or_key() -> None:
    r = crypto.random_key()
    pub = crypto.account_signing_key(r).public_key()
    cert = crypto.computer_cert(r, 1, "computer-a", keys.pairing_public_key())
    assert crypto.check_computer_cert(pub, 1, cert)
    assert not crypto.check_computer_cert(pub, 2, cert)
    assert not crypto.check_computer_cert(pub, 1, {**cert, "deviceId": "computer-b"})
    assert not crypto.check_computer_cert(pub, 1, {**cert, "signingKey": crypto.b64url(bytes(32))})
    assert not crypto.check_computer_cert(crypto.account_signing_key(crypto.random_key()).public_key(), 1, cert)
    assert not crypto.check_computer_cert(pub, 1, None)


async def test_the_creating_computer_is_listed_with_its_own_cert() -> None:
    relay = MemoryRelay("computer-a")
    made = await keys.ensure(relay)
    (entry,) = crypto.open_keyring(made.r, relay.blobs["keyring"])["computers"]
    assert entry["deviceId"] == "computer-a" and entry["xpub"] == keys.computer_exchange_public()
    assert crypto.check_computer_cert(crypto.account_signing_key(made.r).public_key(), 1, entry["cert"])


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
    cert = crypto.computer_cert(made.r, 1, "computer-a", keys.pairing_public_key())

    def frame(**change):
        return {"ke": 1, "base": keyring["nonce"], "keyring": crypto.seal_keyring(made.r, 1, contents),
                "cert": cert, **change}

    for change, code in (({"ke": 2}, "STALE_KEY"), ({"keyring": {**keyring, "ke": 2}}, "STALE_KEY"),
                         ({"base": "elsewhere"}, "KEYRING_CHANGED"),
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
    assert (await _ask("agent_widgets.recovery.pending"))["payload"] == {"ok": True, "code": None}
    relay = MemoryRelay()
    set_relay(relay)
    await keys.ensure(relay)
    assert (await _ask("agent_widgets.summary"))["payload"]["recoveryPending"] is True
    shown = (await _ask("agent_widgets.recovery.pending"))["payload"]
    assert len(shown["code"]) == 29 and shown["createdAt"]
    assert (await _ask("agent_widgets.recovery.confirm", {"last4": "!!!!"}))["payload"]["confirmed"] is False
    confirmed = await _ask("agent_widgets.recovery.confirm", {"last4": shown["code"][-4:]})
    assert confirmed["payload"]["confirmed"] is True
    assert not recovery.pending_code_path().exists()
    assert (await _ask("agent_widgets.summary"))["payload"]["recoveryPending"] is False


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
