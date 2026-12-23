"""A sign-out the server never heard (Q7) and removing a computer with the
account password.

Q7: when auth.logout does not go through, the machine's token may still work
on the server, so the sign-in form has to say which computer to remove from
another one. That is LOGOUT_PENDING_SETTING, set by the two sign-out paths and
cleared by the next sign-in.

p2p.account.device.remove forwards devices.remove with the password, hands the
server's refusal (code and reason) to the dialog, and never logs the password.
"""

from __future__ import annotations

import logging
import secrets
from typing import Any

import pytest

from agent_team_backend import confirm_token, server_link
from tests.test_ws_handlers_account import LOGIN, _call, env  # noqa: F401 - env is a fixture
from tests.test_ws_handlers_trust import _CONFIRM_KEY, _confirmation

PENDING = server_link.LOGOUT_PENDING_SETTING


@pytest.fixture
def linked(env, monkeypatch):  # noqa: F811 - the imported fixture
    """A signed-in machine called test-box, with a reconfigure that takes kwargs."""
    async def reconfigure(**_kwargs: Any) -> None:
        env["reconfigured"].append(1)

    monkeypatch.setattr(server_link, "reconfigure", reconfigure)
    monkeypatch.setattr(server_link, "link_device_name", lambda: "test-box")
    return env


def _server_says(monkeypatch, revoked: bool) -> None:
    async def logout_on_server() -> bool:
        return revoked

    monkeypatch.setattr(server_link, "logout_on_server", logout_on_server)


# ---- Q7: a sign-out the server did not hear -------------------------------------


async def test_an_unconfirmed_logout_records_which_computer_to_remove(linked, monkeypatch) -> None:
    _server_says(monkeypatch, False)
    resp = await _call("p2p.account.logout", {})
    assert resp["ok"] is True
    assert resp["payload"]["revoked"] is False
    pending = linked["settings"].get()[PENDING]
    assert pending["deviceName"] == "test-box"
    assert pending["at"]


async def test_a_confirmed_logout_records_nothing(linked, monkeypatch) -> None:
    linked["settings"].set({PENDING: {"deviceName": "old", "at": "x"}})
    _server_says(monkeypatch, True)
    resp = await _call("p2p.account.logout", {})
    assert resp["payload"]["revoked"] is True
    assert PENDING not in linked["settings"].get()


async def test_signing_out_with_no_link_records_nothing(linked, monkeypatch) -> None:
    """Nothing was linked, so nothing can still be on the account."""
    monkeypatch.setattr(server_link, "link_device_name", lambda: "")
    _server_says(monkeypatch, False)
    await _call("p2p.account.logout", {})
    assert PENDING not in linked["settings"].get()


async def test_clearing_a_pasted_token_unheard_records_the_computer(linked, monkeypatch) -> None:
    _server_says(monkeypatch, False)
    resp = await _call("p2p.link.configure", {"token": ""})
    assert resp["ok"] is True
    assert resp["payload"]["revoked"] is False
    assert linked["settings"].get()[PENDING]["deviceName"] == "test-box"


async def test_pasting_a_token_clears_the_record(linked) -> None:
    linked["settings"].set({PENDING: {"deviceName": "test-box", "at": "x"}})
    resp = await _call("p2p.link.configure", {"token": "nvd_" + secrets.token_hex(8)})
    assert resp["ok"] is True
    assert "revoked" not in resp["payload"]
    assert PENDING not in linked["settings"].get()


async def test_signing_in_clears_the_record(linked) -> None:
    linked["settings"].set({PENDING: {"deviceName": "test-box", "at": "x"}})
    resp = await _call("p2p.account.login", dict(LOGIN))
    assert resp["ok"] is True
    assert PENDING not in linked["settings"].get()


async def test_status_reports_the_record_while_signed_out(monkeypatch) -> None:
    from agent_team_backend import app
    from tests.test_ws_handlers_account import FakeSettings

    settings = FakeSettings()
    settings.set({PENDING: {"deviceName": "test-box", "at": "2026-12-21T00:00:00+00:00"}})
    monkeypatch.setattr(app, "ui_settings_store", settings)
    monkeypatch.setattr(server_link, "_link", None)
    assert (await server_link.status())["logoutPending"] == {
        "deviceName": "test-box", "at": "2026-12-21T00:00:00+00:00",
    }
    settings.set({PENDING: None})
    assert (await server_link.status())["logoutPending"] is None


# ---- removing a computer ---------------------------------------------------------


@pytest.fixture
def remove(env, monkeypatch):  # noqa: F811
    confirm_token._reset_for_test(_CONFIRM_KEY)
    monkeypatch.setattr(server_link, "local_device_id", lambda: "dev-local")
    sent: list[tuple[str, str]] = []
    answer: dict[str, Any] = {"reply": {"ok": True, "payload": {"removed": True}}}

    async def remove_device(device_id: str, password: str) -> dict:
        sent.append((device_id, password))
        if isinstance(answer["reply"], Exception):
            raise answer["reply"]
        return answer["reply"]

    monkeypatch.setattr(server_link, "remove_device", remove_device)
    yield {"sent": sent, "answer": answer}
    confirm_token._reset_for_test()


def _req(device_id: str = "dev-2", **fields: Any) -> dict:
    """What the window sends: the fields plus a confirmation for this device."""
    return {"deviceId": device_id, **fields,
            "confirm": _confirmation("p2p.account.device.remove", device_id)}


def _password() -> str:
    return "pw-" + secrets.token_hex(6)


async def test_remove_forwards_the_device_and_password(remove) -> None:
    pw = _password()
    resp = await _call("p2p.account.device.remove", _req(password=pw))
    assert resp["ok"] is True
    assert resp["payload"] == {"deviceId": "dev-2", "removed": True}
    assert remove["sent"] == [("dev-2", pw)]


@pytest.mark.parametrize(
    ("error", "code", "details"),
    [
        ({"code": "AUTH_REJECTED", "message": "密碼不正確"}, "AUTH_REJECTED", {}),
        ({"code": "AUTH_REJECTED", "message": "no", "details": {"reason": "no_password"}},
         "AUTH_REJECTED", {"reason": "no_password"}),
        ({"code": "RATE_LIMITED", "message": "slow", "details": {"retryAfterMs": 3000}},
         "RATE_LIMITED", {"retryAfterMs": 3000}),
        ({"code": "FORBIDDEN", "message": "phone"}, "FORBIDDEN", {}),
    ],
)
async def test_a_refusal_keeps_the_servers_code_and_reason(remove, error, code, details) -> None:
    remove["answer"]["reply"] = {"ok": False, "error": error}
    resp = await _call("p2p.account.device.remove", _req(password=_password()))
    assert resp["ok"] is False
    assert resp["error"]["code"] == code
    assert resp["error"]["details"] == details


async def test_without_a_window_confirmation_nothing_is_sent(remove) -> None:
    resp = await _call("p2p.account.device.remove", {"deviceId": "dev-2", "password": _password()})
    assert resp["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert remove["sent"] == []


async def test_this_machine_cannot_remove_itself_here(remove) -> None:
    resp = await _call("p2p.account.device.remove", _req("dev-local", password=_password()))
    assert resp["error"]["code"] == "FORBIDDEN"
    assert remove["sent"] == []


async def test_offline_is_a_link_error(remove) -> None:
    remove["answer"]["reply"] = ConnectionError("not connected")
    resp = await _call("p2p.account.device.remove", _req(password=_password()))
    assert resp["error"]["code"] == "LINK_OFFLINE"


@pytest.mark.parametrize("payload", [{"password": "x"}, {"deviceId": "dev-2"}, {"deviceId": "dev-2", "password": 3}])
async def test_both_fields_are_required(remove, payload) -> None:
    resp = await _call("p2p.account.device.remove", payload)
    assert resp["error"]["code"] == "BAD_REQUEST"
    assert remove["sent"] == []


async def test_the_password_is_never_logged(remove, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    pw = _password()
    await _call("p2p.account.device.remove", _req(password=pw))
    remove["answer"]["reply"] = {"ok": False, "error": {"code": "AUTH_REJECTED", "message": "no"}}
    await _call("p2p.account.device.remove", _req(password=pw))
    assert all(pw not in record.getMessage() for record in caplog.records)
    assert all(pw not in str(record.args) for record in caplog.records)


async def test_remove_device_sends_devices_remove_on_the_link(monkeypatch) -> None:
    frames: list[tuple[str, dict]] = []

    class Link:
        _authenticated = True

        async def _request(self, msg_type: str, payload: dict) -> dict:
            frames.append((msg_type, payload))
            return {"ok": True}

    monkeypatch.setattr(server_link, "_link", Link())
    pw = _password()
    assert await server_link.remove_device("dev-2", pw) == {"ok": True}
    assert frames == [("devices.remove", {"deviceId": "dev-2", "password": pw})]


async def test_remove_device_refuses_without_a_connected_link(monkeypatch) -> None:
    monkeypatch.setattr(server_link, "_link", None)
    with pytest.raises(ConnectionError):
        await server_link.remove_device("dev-2", _password())
