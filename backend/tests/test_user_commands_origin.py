"""user_commands.origin_of: where the instruction a pane acts on came from, as
the receipts Navide issued for it tell (what a plugin agent tool's caller
carries as origin/channel)."""

from __future__ import annotations

import pytest

from agent_team_backend import user_commands


@pytest.fixture(autouse=True)
def _clean():
    user_commands._reset_for_test()
    yield
    user_commands._reset_for_test()


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(user_commands, "_now", lambda: now[0])
    return now


def test_a_pane_with_no_receipt_is_unknown() -> None:
    assert user_commands.origin_of("p-1") == ("unknown", None)


def test_a_line_typed_into_the_pane_is_local(clock) -> None:
    user_commands.note_typed("p-1", "do it\r")
    assert user_commands.origin_of("p-1") == ("local", None)
    # Another pane's line vouches for nothing here.
    assert user_commands.origin_of("p-2") == ("unknown", None)


def test_a_chat_message_is_chat_with_its_channel(clock) -> None:
    user_commands.issue("p-1", "telegram", "open it", {"channel": "telegram", "chat_id": "1"})
    assert user_commands.origin_of("p-1") == ("chat", "telegram")


def test_the_newest_receipt_decides(clock) -> None:
    user_commands.note_typed("p-1", "first\r")
    clock[0] += 1
    user_commands.issue("p-1", "discord", "then this", {"channel": "discord"})
    assert user_commands.origin_of("p-1") == ("chat", "discord")
    clock[0] += 1
    user_commands.note_typed("p-1", "back at the desk\r")
    assert user_commands.origin_of("p-1") == ("local", None)


def test_anything_else_put_into_the_pane_makes_it_unknown(clock) -> None:
    user_commands.note_typed("p-1", "do it\r")
    user_commands.forget_local("p-1")
    assert user_commands.origin_of("p-1") == ("unknown", None)


def test_an_expired_receipt_vouches_for_nothing(clock) -> None:
    user_commands.note_typed("p-1", "do it\r")
    clock[0] += user_commands.RECEIPT_TTL_S + 1
    assert user_commands.origin_of("p-1") == ("unknown", None)


def test_a_relayed_chat_instruction_stays_chat(clock) -> None:
    rid = user_commands.issue("p-1", "slack", "ask the other pane", {"channel": "slack"})
    clock[0] += 1
    relayed = user_commands.relay(rid, "p-1", "p-2")
    assert relayed
    assert user_commands.origin_of("p-2") == ("chat", "slack")


def test_a_chat_that_names_no_channel_is_unknown(clock) -> None:
    user_commands.issue("p-1", "local", "from somewhere", {"chat_id": "1"})
    assert user_commands.origin_of("p-1") == ("unknown", None)
