"""terminal.input and user-command receipts: a line the user submits from a
main window's keyboard is their instruction to that pane ("local"); anything
injected into the pane afterwards voids it, and so does keyboard input from
anything that is not a main window."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from agent_team_backend import app as app_module
from agent_team_backend import user_commands


class _FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, data: dict) -> None:
        self.sent.append(data)

    async def send_text(self, data: str) -> None:
        import json

        self.sent.append(json.loads(data))


class _Terminals:
    def write(self, session_id: str, data: str) -> int:
        return 0

    def get(self, session_id: str):
        return SimpleNamespace(pane_id="p-1", metadata={"workspace_path": "/w"}, cwd="/w")

    def shell_in_foreground(self, session_id: str):
        return None


@pytest.fixture
async def session(monkeypatch):
    user_commands._reset_for_test()
    monkeypatch.setattr(app_module, "is_main_window", lambda s: getattr(s, "main", False))

    monkeypatch.setattr(app_module.dev_time_store, "human_input", lambda *a, **k: False)
    s = app_module.Session(_FakeWebSocket())  # type: ignore[arg-type]
    s.terminals = _Terminals()  # type: ignore[assignment]
    s.main = True
    yield s
    user_commands._reset_for_test()


async def _input(session, **payload) -> None:
    await app_module.handle_message(session, {"id": uuid.uuid4().hex, "type": "terminal.input",
                                              "payload": {"terminal_session_id": "t", **payload}})


async def test_a_typed_line_becomes_local(session) -> None:
    await _input(session, data="暫停排程", human=True)
    await _input(session, data="\r", human=True)
    got = user_commands.verify("local", "p-1")
    assert isinstance(got, user_commands.Receipt) and got.text == "暫停排程"


async def test_an_injection_after_it_voids_local(session) -> None:
    await _input(session, data="暫停排程\r", human=True)
    await _input(session, data="[Navide MSG] from: other", inject_id=uuid.uuid4().hex, seq=0)
    assert isinstance(user_commands.verify("local", "p-1"), user_commands.Refusal)


async def test_keyboard_input_from_a_non_main_window_issues_nothing(session) -> None:
    session.main = False
    await _input(session, data="暫停排程\r", human=True)
    assert isinstance(user_commands.verify("local", "p-1"), user_commands.Refusal)


async def test_an_untagged_write_that_is_not_the_keyboard_voids_local(session) -> None:
    await _input(session, data="暫停排程\r", human=True)
    await _input(session, data="pasted words")
    assert isinstance(user_commands.verify("local", "p-1"), user_commands.Refusal)


async def test_a_write_from_another_session_voids_local(session) -> None:
    await _input(session, data="暫停排程\r", human=True)
    session.main = False
    await _input(session, data="x", human=True)
    assert isinstance(user_commands.verify("local", "p-1"), user_commands.Refusal)


async def test_a_focus_report_from_the_main_window_keeps_local(session) -> None:
    await _input(session, data="暫停排程\r", human=True)
    await _input(session, data="\x1b[I\x1b[<0;10;5M")
    assert isinstance(user_commands.verify("local", "p-1"), user_commands.Receipt)
