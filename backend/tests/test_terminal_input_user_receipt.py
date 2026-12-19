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


async def test_keys_and_reports_from_the_main_window_keep_local(session) -> None:
    await _input(session, data="暫停排程\r", human=True)
    await _input(session, data="\x1b[I\x1b[<0;10;5M")
    await _input(session, data="\x15\r\x1b")
    assert isinstance(user_commands.verify("local", "p-1"), user_commands.Receipt)


async def test_any_injection_voids_a_chat_receipt_the_pane_holds(session) -> None:
    """M4: not only "local" — a Telegram receipt and a relayed one go too."""
    tg = user_commands.issue("p-1", "telegram", "刪掉", {"chat_id": "7"})
    other = user_commands.issue("p-0", "telegram", "暫停", {"chat_id": "7"})
    child = user_commands.relay(other, "p-0", "p-1").receipt_id
    await _input(session, data="[Navide MSG] from: lead", inject_id=uuid.uuid4().hex, seq=0)
    assert isinstance(user_commands.verify(tg, "p-1"), user_commands.Refusal)
    assert isinstance(user_commands.verify(child, "p-1"), user_commands.Refusal)
    assert isinstance(user_commands.verify(other, "p-0"), user_commands.Receipt)


async def test_the_envelope_that_carries_a_receipt_keeps_it_across_chunks(session) -> None:
    old = user_commands.issue("p-1", "telegram", "舊的", {"chat_id": "7"})
    new = user_commands.issue("p-1", "telegram", "刪掉", {"chat_id": "7"})
    user_commands.carried("p-1", new)  # the delivery that carries it
    inject_id = uuid.uuid4().hex
    await _input(session, data="[Navide MSG] from: telegram:alice\n刪掉\n", inject_id=inject_id, seq=0)
    assert isinstance(user_commands.verify(old, "p-1"), user_commands.Refusal)
    await _input(session, data=f"receipt: {new[:6]}", inject_id=inject_id, seq=1)
    await _input(session, data=f"{new[6:]}\n(reply hint)", inject_id=inject_id, seq=2)
    await _input(session, data="\r")  # the submit
    assert isinstance(user_commands.verify(new, "p-1"), user_commands.Receipt)
    # The next message typed in voids it.
    await _input(session, data="[Navide MSG] from: peer", inject_id=uuid.uuid4().hex, seq=0)
    assert isinstance(user_commands.verify(new, "p-1"), user_commands.Refusal)


async def test_a_non_main_window_cannot_keep_a_receipt_by_quoting_it(session) -> None:
    rid = user_commands.issue("p-1", "telegram", "刪掉", {"chat_id": "7"})
    session.main = False
    await _input(session, data=f"receipt: {rid}", inject_id=uuid.uuid4().hex, seq=0)
    assert isinstance(user_commands.verify(rid, "p-1"), user_commands.Refusal)


async def test_a_receipt_whose_envelope_never_goes_in_is_dropped(session, monkeypatch) -> None:
    rid = user_commands.issue("p-1", "telegram", "刪掉", {"chat_id": "7"})
    user_commands.forget_local("p-1", keep=rid)
    clock = user_commands._now() + user_commands.TRANSIT_TTL_S + 1
    monkeypatch.setattr(user_commands, "_now", lambda: clock)
    await _input(session, data="[Navide MSG] from: peer", inject_id=uuid.uuid4().hex, seq=0)
    assert isinstance(user_commands.verify(rid, "p-1"), user_commands.Refusal)


async def test_quoting_a_held_receipt_in_an_injection_does_not_keep_it(session) -> None:
    """N1: only the receipt the delivery itself carries survives its envelope;
    any other text naming a receipt the pane holds voids it like any other."""
    rid = user_commands.issue("p-1", "telegram", "刪掉", {"chat_id": "7"})
    await _input(session, data=f"[Navide MSG] from: peer\nsee receipt: {rid}", inject_id=uuid.uuid4().hex, seq=0)
    assert isinstance(user_commands.verify(rid, "p-1"), user_commands.Refusal)


async def test_a_carried_receipt_goes_with_the_next_injection(session) -> None:
    """Once its own envelope is in, the next message (which may quote it) voids it."""
    rid = user_commands.issue("p-1", "telegram", "刪掉", {"chat_id": "7"})
    user_commands.forget_local("p-1", keep=rid)
    await _input(session, data=f"[Navide MSG] from: telegram:alice\nreceipt: {rid}", inject_id="env", seq=0)
    await _input(session, data="\n(reply hint)", inject_id="env", seq=1)
    assert isinstance(user_commands.verify(rid, "p-1"), user_commands.Receipt)
    await _input(session, data=f"[Navide MSG] from: peer\nreceipt: {rid}", inject_id="next", seq=0)
    assert isinstance(user_commands.verify(rid, "p-1"), user_commands.Refusal)


# 12-20 03:04: six Telegram lines reached one commander pane within a minute.
# Each one's dispatch voided every receipt the pane held, so a receipt was
# refused ("no such receipt") minutes, or seconds, after it arrived, with
# nothing typed in between. Queuing a message voids nothing; putting it in does.


async def test_queuing_more_chat_lines_keeps_the_receipts_of_earlier_ones(session) -> None:
    first = user_commands.issue("p-1", "telegram", "核准", {"chat_id": "7"})
    user_commands.carried("p-1", first)
    second = user_commands.issue("p-1", "telegram", "再一則", {"chat_id": "7"})
    user_commands.carried("p-1", second)
    assert isinstance(user_commands.verify(first, "p-1"), user_commands.Receipt)
    await _input(session, data=f"[Navide MSG] from: telegram:alice\nreceipt: {first}", inject_id="one", seq=0)
    assert isinstance(user_commands.verify(first, "p-1"), user_commands.Receipt)
    assert isinstance(user_commands.verify(second, "p-1"), user_commands.Receipt)
    # The next envelope going in voids the first, as before; its own stays.
    await _input(session, data=f"[Navide MSG] from: telegram:alice\nreceipt: {second}", inject_id="two", seq=0)
    assert isinstance(user_commands.verify(first, "p-1"), user_commands.Refusal)
    assert isinstance(user_commands.verify(second, "p-1"), user_commands.Receipt)


@pytest.fixture
def registry(monkeypatch):
    from agent_team_backend import agent_messaging

    events: list[dict] = []

    async def fake_broadcast(event, **_kwargs):
        events.append(event)

    monkeypatch.setattr(app_module, "broadcast", fake_broadcast)
    agent_messaging._reset_for_test()
    agent_messaging.register("p-1", "commander", "/w", agent_key="claude")
    agent_messaging.register("p-2", "worker", "/w", agent_key="claude")
    yield agent_messaging
    agent_messaging._reset_for_test()


async def test_a_dispatch_does_not_void_what_the_target_holds(session, registry) -> None:
    from agent_team_backend.mcp_server import server as mcp

    entry = registry.get("p-1")
    acting_on = user_commands.issue("p-1", "telegram", "核准", {"chat_id": "7"})
    await mcp._dispatch_delivery(entry, "第二則", caller=mcp._Caller(kind="host"), me="",
                                 cross_workspace=False, origin="channel", taint_detail="chat",
                                 taint_source="remote",
                                 receipt=user_commands.issue("p-1", "telegram", "第二則", {"chat_id": "7"}))
    await mcp._dispatch_delivery(entry, "report", caller=mcp._Caller(kind="pane", pane_id="p-2"),
                                 me="p-2", cross_workspace=False)
    assert isinstance(user_commands.verify(acting_on, "p-1"), user_commands.Receipt)


async def test_a_stop_hook_drain_carries_its_receipt_and_voids_the_rest(session, registry) -> None:
    from agent_team_backend import hook_drain

    class Window:
        def __init__(self, envelope: str) -> None:
            self.envelope = envelope

        async def send_json(self, data: dict) -> None:
            hook_drain.resolve_drain(str(data["payload"]["request_id"]), {"envelope": self.envelope})

    hook_drain._reset_for_test()
    held = user_commands.issue("p-1", "telegram", "舊的", {"chat_id": "7"})
    rid = user_commands.issue("p-1", "telegram", "刪掉", {"chat_id": "7"})
    user_commands.carried("p-1", rid)
    registry.register("p-1", "commander", "/w", agent_key="claude",
                      owner=Window(f"[Navide MSG] from: telegram:alice\nreceipt: {rid}"))
    assert await hook_drain.drain_for_stop_hook("p-1", stop_hook_active=False)
    assert isinstance(user_commands.verify(rid, "p-1"), user_commands.Receipt)
    assert isinstance(user_commands.verify(held, "p-1"), user_commands.Refusal)
    # A peer's message drained next voids it: the agent may be acting on that.
    registry.register("p-1", "commander", "/w", agent_key="claude", owner=Window("[Navide MSG] from: peer"))
    assert await hook_drain.drain_for_stop_hook("p-1", stop_hook_active=True)
    assert isinstance(user_commands.verify(rid, "p-1"), user_commands.Refusal)
    hook_drain._reset_for_test()
