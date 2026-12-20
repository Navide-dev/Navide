"""The keyring's ``removed`` list: a computer that joins takes its own
deviceId out of it and keeps the rest (protocol "Joining")."""

from __future__ import annotations

import pytest

from agent_team_backend.agent_widgets import crypto, keys, recovery, service
from agent_team_backend.agent_widgets.relay import MemoryRelay, set_relay

GONE = "computer-gone-1"


@pytest.fixture(autouse=True)
def _clean():
    set_relay(None)
    keys._reset_for_test()
    service._reset_for_test()
    yield
    keys._reset_for_test()
    service._reset_for_test()
    set_relay(None)


def _other_computer(first: MemoryRelay, device_id: str) -> MemoryRelay:
    relay = MemoryRelay(device_id)
    relay.blobs = first.blobs
    keys._reset_for_test()
    return relay


def _list_removed(relay: MemoryRelay, r: bytes, ke: int, removed: list[str], *, drop: str | None = None) -> None:
    """As a removal rotation left it: ``removed`` written, ``drop`` off the computers."""
    contents = crypto.open_keyring(r, relay.blobs["keyring"])
    contents["removed"] = removed
    contents["computers"] = [c for c in contents["computers"] if c["deviceId"] != drop]
    relay.blobs["keyring"] = crypto.seal_keyring(r, ke, contents)


def _contents(relay: MemoryRelay, r: bytes) -> dict:
    return crypto.open_keyring(r, relay.blobs["keyring"])


async def test_a_removed_computer_joining_again_leaves_the_list() -> None:
    first = MemoryRelay("computer-a")
    made = await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    _list_removed(first, made.r, made.ke, [GONE, "computer-b"])
    second = _other_computer(first, "computer-b")
    await keys.join_with_code(second, code)
    contents = _contents(first, made.r)
    assert contents["removed"] == [GONE]
    me = next(c for c in contents["computers"] if c["deviceId"] == "computer-b")
    account_pub = crypto.account_signing_key(made.r).public_key()
    assert crypto.check_computer_cert(account_pub, made.ke, me["cert"], me["xpub"])  # the current R and ke
    assert second.computer_certs[-1] == me["cert"]


async def test_one_still_listed_but_removed_joins_again() -> None:
    first = MemoryRelay("computer-a")
    made = await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first, "computer-b")
    await keys.join_with_code(second, code)
    _list_removed(first, made.r, made.ke, ["computer-b"])
    keys.keys_path().unlink()
    await keys.join_with_code(second, code)
    assert _contents(first, made.r)["removed"] == []


async def test_any_other_join_keeps_the_list_as_it_is() -> None:
    first = MemoryRelay("computer-a")
    made = await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    _list_removed(first, made.r, made.ke, [GONE])
    second = _other_computer(first, "computer-b")
    await keys.join_with_code(second, code)
    assert _contents(first, made.r)["removed"] == [GONE]


async def test_a_keyring_without_the_field_gets_none_written() -> None:
    first = MemoryRelay("computer-a")
    made = await keys.ensure(first)
    code = recovery.pending_recovery_code()["code"]
    second = _other_computer(first, "computer-b")
    await keys.join_with_code(second, code)
    assert "removed" not in _contents(first, made.r)
