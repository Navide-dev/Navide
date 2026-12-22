"""recoveryPending (Q6): the relay is told when a new recovery code waits to
be written down here, and the window is shown when one waits elsewhere."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import app, ws_handlers
from agent_team_backend.agent_widgets import keys, recovery, service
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


class _Session:
    navide_window = True

    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, frame: dict) -> None:
        self.sent.append(frame)


async def _pending() -> dict:
    session = _Session()
    await ws_handlers.lookup("agent_widgets.recovery.pending")(session, "m1", "agent_widgets.recovery.pending", {})
    (frame,) = session.sent
    return frame["payload"]


def _other(relay: MemoryRelay) -> dict[str, Any]:
    return {"deviceId": "computer-b", "name": "Office Mac", "at": "2026-12-21T02:00:00Z"}


async def test_a_new_code_is_marked_and_a_landed_put_clears_it() -> None:
    relay = MemoryRelay()
    set_relay(relay)
    await keys.ensure(relay)
    assert relay.recovery_mark["deviceId"] == relay.device_id()
    code = await keys.replace_recovery(relay)
    assert code is not None and relay.recovery_mark["deviceId"] == relay.device_id()
    assert (await relay.keys_get())["recoveryPending"] == relay.recovery_mark


async def test_confirming_clears_it() -> None:
    relay = MemoryRelay()
    set_relay(relay)
    await keys.ensure(relay)
    assert recovery.confirm_recovery_code(recovery.pending_recovery_code()["code"][-4:])
    await keys.recovery_confirmed()
    assert relay.recovery_mark is None


async def test_a_relay_that_cannot_mark_keeps_the_code() -> None:
    relay = MemoryRelay()
    set_relay(relay)

    async def down(state: str) -> dict:
        raise RelayError("TIMEOUT")

    relay.recovery_pending = down
    made = await keys.ensure(relay)
    assert made.r is not None and recovery.pending_recovery_code() is not None


async def test_the_window_sees_another_computers_code_not_its_own() -> None:
    relay = MemoryRelay()
    set_relay(relay)
    await keys.ensure(relay)
    payload = await _pending()
    assert payload["code"] and payload["elsewhere"] is None  # its own: the code card
    relay.recovery_mark = _other(relay)
    keys._pending_mark = None  # as on a fresh connection
    assert (await _pending())["elsewhere"] == _other(relay)


async def test_it_is_read_once_then_follows_the_pushes(monkeypatch: pytest.MonkeyPatch) -> None:
    relay = MemoryRelay()
    set_relay(relay)
    reads: list[bool] = []
    real = relay.keys_get

    async def counted():
        reads.append(True)
        return await real()

    relay.keys_get = counted
    assert await keys.recovery_elsewhere() is None
    assert await keys.recovery_elsewhere() is None
    assert len(reads) == 1
    sent: list[dict] = []

    async def broadcast(event: dict) -> None:
        sent.append(event)

    monkeypatch.setattr(app, "broadcast_main_windows", broadcast)
    await keys.on_recovery_pending_changed(_other(relay))
    assert sent and sent[0]["type"] == "agent_widgets.recovery.changed"
    assert sent[0]["payload"] == {"elsewhere": _other(relay)}
    assert await keys.recovery_elsewhere() == _other(relay) and len(reads) == 1
    await keys.on_recovery_pending_changed({**_other(relay), "deviceId": relay.device_id()})
    assert sent[-1]["payload"] == {"elsewhere": None}
    await keys.on_recovery_pending_changed(None)
    assert await keys.recovery_elsewhere() is None


async def test_another_relay_is_read_again() -> None:
    first = MemoryRelay()
    set_relay(first)
    await keys.ensure(first)
    keys._pending_mark = None
    first.recovery_mark = _other(first)
    assert await keys.recovery_elsewhere() == _other(first)
    second = MemoryRelay()
    set_relay(second)
    assert await keys.recovery_elsewhere() is None


async def test_the_relay_clears_it_when_its_computer_leaves() -> None:
    relay = MemoryRelay()
    relay.recovery_mark = _other(relay)
    relay.computer_left("computer-b")
    assert relay.recovery_mark is None
    with pytest.raises(RelayError) as refused:
        await relay.recovery_pending("maybe")
    assert refused.value.code == "BAD_REQUEST"


async def test_the_relay_answers_as_the_navide_server() -> None:
    relay = MemoryRelay()
    assert await relay.keys_get() == {}  # no keys: no recoveryPending either
    with pytest.raises(RelayError) as refused:
        await relay.recovery_pending("set")  # no recovery yet
    assert refused.value.code == "NOT_FOUND"
    await keys.ensure(relay)
    first = relay.recovery_mark
    relay.recovery_mark = {**first, "at": "2026-12-21T00:00:00Z"}
    again = await relay.recovery_pending("set")  # the same computer again keeps its `at`
    assert again == {"recoveryPending": {**first, "at": "2026-12-21T00:00:00Z"}}
    assert await relay.recovery_pending("clear") == {"recoveryPending": None}
    assert (await relay.keys_get())["recoveryPending"] is None


async def test_the_answer_updates_this_computer_without_a_push() -> None:
    relay = MemoryRelay()
    set_relay(relay)
    await keys.ensure(relay)
    relay.recovery_mark = _other(relay)
    keys._pending_mark = None
    assert await keys.recovery_elsewhere() == _other(relay)
    await keys.replace_recovery(relay)  # the relay pushes nothing to the computer that set it
    assert await keys.recovery_elsewhere() is None
    assert keys._pending_mark[1]["deviceId"] == relay.device_id()


async def test_a_code_is_available_only_once_the_account_has_keys() -> None:
    assert (await _pending())["available"] is None  # not linked: not known
    relay = MemoryRelay()
    set_relay(relay)
    assert (await _pending())["available"] is False  # no keys on the account yet
    await keys.ensure(relay)
    assert (await _pending())["available"] is True
    set_relay(None)
    assert (await _pending())["available"] is None


async def test_a_code_is_available_on_a_computer_that_holds_no_keys() -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)
    keys._reset_for_test()  # a new computer of the same account
    set_relay(relay)
    assert keys.load() is None
    assert (await _pending())["available"] is True


async def test_it_is_not_known_when_the_server_does_not_answer() -> None:
    relay = MemoryRelay()
    await keys.ensure(relay)

    async def unsupported() -> dict:
        raise RelayError("UNAVAILABLE")

    relay.keys_get = unsupported
    keys._reset_for_test()
    set_relay(relay)
    assert (await _pending())["available"] is None


async def test_a_code_becomes_available_when_another_computer_makes_the_keys(
        monkeypatch: pytest.MonkeyPatch) -> None:
    relay = MemoryRelay()
    set_relay(relay)
    assert (await _pending())["available"] is False

    async def broadcast(event: dict) -> None:
        pass

    monkeypatch.setattr(app, "broadcast_main_windows", broadcast)
    await keys.on_recovery_pending_changed(_other(relay))
    assert (await _pending())["available"] is True


async def test_the_first_computers_own_keys_make_it_available_even_when_the_mark_fails() -> None:
    relay = MemoryRelay()
    set_relay(relay)
    assert (await _pending())["available"] is False

    async def down(state: str) -> dict:
        raise RelayError("TIMEOUT")

    relay.recovery_pending = down
    await keys.ensure(relay)
    assert (await _pending())["available"] is True
