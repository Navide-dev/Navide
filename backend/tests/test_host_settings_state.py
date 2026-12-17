"""The phone's read-only browser and plugin rows ask the Electron Host
(host_settings_state.py): only the authenticated Host session answers, and no
answer in time reads as "no-host"."""

from __future__ import annotations

import asyncio
from typing import Any

from agent_team_backend import app, host_settings_state


class _Session:
    def __init__(self, host: bool) -> None:
        self.host_authenticated = host
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, message: dict[str, Any]) -> None:
        self.sent.append(message)


ANSWER = {"ok": True, "browser": {"firstPartyTools": True, "installed": True, "disabled": False},
          "plugins": {"installed": 3, "withGrants": 1, "shellFull": 0, "nativeBackendsEnabled": True}}


async def _ask_and_capture(monkeypatch) -> tuple[asyncio.Task, list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []

    async def unicast_host(event: dict[str, Any]) -> bool:
        events.append(event)
        return True

    monkeypatch.setattr(app, "unicast_host", unicast_host)
    task = asyncio.ensure_future(host_settings_state.request_state())
    for _ in range(100):
        if events:
            break
        await asyncio.sleep(0)
    return task, events


async def test_the_host_answer_reaches_the_request(monkeypatch) -> None:
    task, events = await _ask_and_capture(monkeypatch)
    assert events[0]["type"] == host_settings_state.REQUEST_TYPE
    request_id = events[0]["payload"]["request_id"]
    host = _Session(host=True)
    await host_settings_state.handle_result(host, "m1", host_settings_state.RESULT_TYPE,
                                            {"request_id": request_id, "response": ANSWER})
    assert await task == ANSWER
    assert host.sent[-1]["payload"] == {"delivered": True}


async def test_a_session_that_is_not_the_host_cannot_answer(monkeypatch) -> None:
    monkeypatch.setattr(host_settings_state, "ANSWER_TIMEOUT_S", 0.05)
    task, events = await _ask_and_capture(monkeypatch)
    request_id = events[0]["payload"]["request_id"]
    other = _Session(host=False)
    await host_settings_state.handle_result(other, "m2", host_settings_state.RESULT_TYPE,
                                            {"request_id": request_id, "response": ANSWER})
    assert other.sent[-1]["error"]["code"] == "UNAUTHORIZED"
    assert await task == {"ok": False, "error": "no-host"}


async def test_no_answer_in_time_is_no_host(monkeypatch) -> None:
    monkeypatch.setattr(host_settings_state, "ANSWER_TIMEOUT_S", 0.01)
    task, _events = await _ask_and_capture(monkeypatch)
    assert await task == {"ok": False, "error": "no-host"}


async def test_no_host_session_is_no_host(monkeypatch) -> None:
    async def unicast_host(event: dict[str, Any]) -> bool:
        return False

    monkeypatch.setattr(app, "unicast_host", unicast_host)
    assert await host_settings_state.request_state() == {"ok": False, "error": "no-host"}


async def test_a_malformed_result_is_refused() -> None:
    host = _Session(host=True)
    await host_settings_state.handle_result(host, "m3", host_settings_state.RESULT_TYPE, {"request_id": 1})
    assert host.sent[-1]["error"]["code"] == "BAD_REQUEST"
