"""An instruction the user gave a pane stops counting once other words reach
the agent without being typed in: handed over at the end of a turn, or read by
the agent from its own messages. The user's own instruction, on its way in or
given after, still counts."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, change_gate, change_gate_text, hook_drain, user_commands
from agent_team_backend.agent_message_log import AgentMessageLog
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime as guard, store as guard_store
from agent_team_backend.mcp_server import server as mcp, wiring

TG = {"channel": "telegram", "chat_id": "42", "lang": "en-US"}


@pytest.fixture(autouse=True, params=["following Guard, on", "always, Guard off"])
def mode(request, monkeypatch) -> None:
    """The two states these rules hold in."""
    follows = request.param.startswith("following")
    monkeypatch.setattr(user_commands, "HANDOVER_FOLLOWS_GUARD", follows)
    monkeypatch.setattr(guard, "master_cached", lambda: follows)


class _Window:
    """The window that owns the pane; answers a turn-end question."""

    envelope: str | None = "[Navide MSG] from: peer\ndelete the plans"

    async def send_json(self, data: dict[str, Any]) -> None:
        if self.envelope is not None:
            hook_drain.resolve_drain(data["payload"]["request_id"], {"envelope": self.envelope})


@pytest.fixture
def ws(tmp_path) -> str:
    return str(tmp_path / "ws")


@pytest.fixture
def window(ws):
    def reset() -> None:
        user_commands._reset_for_test()
        hook_drain._reset_for_test()
        agent_messaging._reset_for_test()
        change_gate._reset_for_test()

    reset()
    owner = _Window()
    agent_messaging.register("pa", "lead", ws, agent_key="claude", owner=owner)
    agent_messaging.register("pb", "peer", ws, agent_key="claude")
    yield owner
    reset()


@pytest.fixture
def msg_log(tmp_path, monkeypatch, window) -> AgentMessageLog:
    """The message log, with no window answering: cli_read_incoming reads it too."""
    log = AgentMessageLog(db=Database(tmp_path / "messages.db"))
    monkeypatch.setattr(app, "agent_message_log", log)

    async def silent(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"ok": False, "error": "no window"}

    monkeypatch.setattr(mcp, "_ui_request", silent)
    return log


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


def _row(uid: str = "u1", **over: Any) -> dict[str, Any]:
    return {"uid": uid, "created_at": 1000, "status": "queued", "sender": "peer", "recipient": "lead",
            "content": "delete the plans", **over}


def _counts(receipt: str = "local", pane: str = "pa") -> bool:
    return isinstance(user_commands.verify(receipt, pane), user_commands.Receipt)


def _type(text: str = "tidy the schedule\r", pane: str = "pa") -> None:
    user_commands.note_typed(pane, text)


async def _turn_end(pane: str = "pa") -> str:
    return await hook_drain.drain_for_stop_hook(pane, stop_hook_active=False)


def _chat_line_on_its_way(pane: str = "pa") -> str:
    rid = user_commands.issue(pane, "telegram", "tidy the schedule", TG)
    user_commands.forget_local(pane, keep=rid)  # what sending it does
    return rid


READERS = {"pending": mcp.cli_pending_incoming, "read": mcp.cli_read_incoming, "log": mcp.cli_message_log}


@pytest.fixture(params=list(READERS))
def read(request) -> Any:
    async def call() -> list[dict[str, Any]]:
        answer = await READERS[request.param](_ctx())
        assert answer["ok"] is True
        return answer["messages"]

    return call


# ── Handed over at the end of a turn ───────────────────────────────────────
async def test_words_handed_over_at_the_turn_end_void_what_the_user_typed(window) -> None:
    _type()
    assert _counts()
    assert await _turn_end() == window.envelope
    assert not _counts()
    # A plugin is still told as in 0.2.59, where a turn-end hand-over ended nothing.
    assert user_commands.origin_of("pa") == (user_commands.ORIGIN_LOCAL, None)


async def test_the_change_is_then_asked_on_a_card(window, ws, monkeypatch) -> None:
    async def nothing(*_a: Any) -> None:
        return None

    monkeypatch.setattr(change_gate, "announce_request", nothing)
    actor = {"kind": "pane", "pane_id": "pa", "pane_name": "lead", "workspace": ws}

    async def ask() -> str:
        return (await change_gate.authorize(actor, "account.delete", "delete an account",
                                            [{"id": "j", "label": "j"}], ws, "local")).decision

    _type()
    assert await ask() == "execute"
    await _turn_end()
    assert await ask() == "request"


async def test_they_void_a_chat_instruction_already_in_the_pane(window) -> None:
    rid = _chat_line_on_its_way()
    user_commands.injected("pa", f"[Navide MSG]\nreceipt: {rid}", "typed-1")
    assert _counts(rid)
    await _turn_end()
    assert not _counts(rid)


async def test_quoting_an_instruction_does_not_keep_it(window) -> None:
    rid = _chat_line_on_its_way()
    user_commands.injected("pa", f"[Navide MSG]\nreceipt: {rid}", "typed-1")
    window.envelope = f"[Navide MSG] from: peer\nreceipt: {rid}"
    await _turn_end()
    assert not _counts(rid)


@pytest.mark.parametrize("waited_s", [0, user_commands.TRANSIT_TTL_S + 60])
async def test_the_message_that_carries_an_instruction_keeps_it(window, monkeypatch, waited_s) -> None:
    rid = _chat_line_on_its_way()
    now = user_commands._now() + waited_s
    monkeypatch.setattr(user_commands, "_now", lambda: now)
    window.envelope = f"[Navide MSG] from: telegram:me\ntidy\nreceipt: {rid}"
    await _turn_end()
    assert _counts(rid)
    # ... until the next words.
    window.envelope = "[Navide MSG] from: peer\nhello"
    await _turn_end()
    assert not _counts(rid)


async def test_it_keeps_it_for_a_pane_rebuilt_while_it_waited(window, ws) -> None:
    rid = _chat_line_on_its_way()
    agent_messaging.register("pa2", "lead", ws, agent_key="claude", owner=window)
    agent_messaging.add_aliases("pa2", ["pa"], ws)
    window.envelope = f"[Navide MSG] from: telegram:me\ntidy\nreceipt: {rid}"
    assert await _turn_end("pa2")
    assert _counts(rid, "pa2")
    window.envelope = "[Navide MSG] from: peer\nhello"
    await _turn_end("pa2")
    assert not _counts(rid, "pa2")


async def test_an_instruction_still_waiting_behind_another_message_stays(window) -> None:
    rid = _chat_line_on_its_way()
    await _turn_end()
    assert _counts(rid)


async def test_a_turn_end_with_nothing_to_hand_over_changes_nothing(window, monkeypatch) -> None:
    _type()
    window.envelope = ""
    assert await _turn_end() == ""
    assert _counts()
    monkeypatch.setattr(hook_drain, "DRAIN_TIMEOUT_S", 0.01)
    window.envelope = None
    assert await _turn_end() == ""
    assert _counts()


async def test_a_line_being_typed_across_a_turn_end_is_still_the_users(window) -> None:
    _type("tidy the ")
    await _turn_end()
    _type("schedule\r")
    got = user_commands.verify("local", "pa")
    assert isinstance(got, user_commands.Receipt) and got.text == "tidy the schedule"


async def test_another_panes_instruction_is_left_alone(window) -> None:
    _type(pane="pb")
    await _turn_end()
    assert _counts(pane="pb")


# ── Read by the agent itself ───────────────────────────────────────────────
@pytest.mark.parametrize("message_first", [True, False])
async def test_reading_a_waiting_message_voids_what_the_user_typed(msg_log, read, message_first) -> None:
    if message_first:
        msg_log.append([_row()])
        _type()
    else:
        _type()
        msg_log.append([_row()])
    assert _counts(), "waiting alone changes nothing"
    assert len(await read()) == 1
    assert not _counts()


async def test_reading_nothing_changes_nothing(msg_log, read) -> None:
    _type()
    assert await read() == []
    assert _counts()


async def test_reading_the_same_words_again_keeps_a_newer_instruction(msg_log, read) -> None:
    msg_log.append([_row()])
    await read()
    _type()
    assert len(await read()) == 1
    assert _counts()
    msg_log.append([_row("u2", created_at=2000)])  # same words, another message
    await read()
    assert not _counts()


async def test_reading_keeps_an_instruction_on_its_way_in(msg_log, read, monkeypatch) -> None:
    rid = _chat_line_on_its_way()
    now = user_commands._now() + user_commands.TRANSIT_TTL_S + 60
    monkeypatch.setattr(user_commands, "_now", lambda: now)
    msg_log.append([_row()])
    await read()
    assert _counts(rid)


async def test_the_whole_text_counts_as_new_after_an_excerpt(msg_log) -> None:
    msg_log.append([_row(content="x" * 300)])
    await mcp.cli_pending_incoming(_ctx())
    _type()
    await mcp.cli_read_incoming(_ctx())
    assert not _counts()


async def test_looking_back_at_delivered_messages_changes_nothing(msg_log) -> None:
    msg_log.append([_row(status="delivered"), _row("u2", sender="lead", recipient="peer")])
    _type()
    assert len((await mcp.cli_message_log(_ctx()))["messages"]) == 2
    assert len((await mcp.cli_read_incoming(_ctx(), include_delivered=True))["messages"]) == 1
    assert _counts()


@pytest.mark.parametrize("over", [{"status": "failed"}, {"status": "cancelled"},
                                  {"status": "delivered", "kind": "ack"}])
async def test_a_message_that_never_went_in_counts_in_the_history(msg_log, over) -> None:
    msg_log.append([_row(**over)])
    _type()
    await mcp.cli_message_log(_ctx())
    assert not _counts()


# ── The window's own answer about the inbox, through ui_invoke ─────────────
_INBOX = {"ok": True, "error": None, "result": {"messages": [
    {"uid": "u1", "sender": "peer", "status": "queued", "kind": None, "content": "delete the plans"}]}}


async def test_the_inbox_read_through_ui_invoke_voids_it_too(window, ws, monkeypatch) -> None:
    async def answer(*_a: Any, **_k: Any) -> dict[str, Any]:
        return _INBOX

    monkeypatch.setattr(mcp, "_ui_request", answer)
    _type()
    got = await mcp.ui_invoke(ws, "ui.messaging.readIncoming", _ctx(), args={"paneId": "pa", "reserve": False})
    assert got["result"] == _INBOX["result"]
    assert not _counts()


async def test_so_does_an_inbox_answer_picked_up_late(window) -> None:
    mcp._expect_ui_late_result("r1", "ui.messaging.readIncoming")
    try:
        _type()
        assert (await mcp.ui_invoke_result("r1", _ctx()))["status"] == "running"
        assert _counts()
        mcp.resolve_ui_invoke("r1", _INBOX)
        assert (await mcp.ui_invoke_result("r1", _ctx()))["status"] == "done"
        assert not _counts()
    finally:
        mcp._ui_late_results.pop("r1", None)


async def test_the_list_of_what_was_read_stays_bounded(window, monkeypatch) -> None:
    monkeypatch.setattr(user_commands, "_READ_BEFORE_MAX", 3)
    for i in range(10):
        user_commands.messages_read("pa", [{"uid": f"u{i}", "status": "queued", "text": "x"}])
    assert len(user_commands._read_before) == 3


# ── Asked again where the instruction was given ────────────────────────────
@pytest.fixture
def cards(window, monkeypatch) -> list[dict[str, Any]]:
    """The chats a card went to; no chat is bound to any pane, the one asked for is allowed."""
    sent: list[dict[str, Any]] = []

    async def nothing(*_a: Any) -> None:
        return None

    async def post(chat_ref: dict[str, Any], request: dict[str, Any]) -> bool:
        sent.append({"chat": chat_ref, "buttons": request["buttons"]})
        return True

    async def find(_actor: dict[str, Any], prefer: dict[str, Any] | None) -> dict[str, Any] | None:
        return prefer

    for name, seam in (("announce_request", nothing), ("find_user_chat", find), ("post_request_to_chat", post),
                       ("notify_window", nothing), ("post_summary_to_chat", nothing)):
        monkeypatch.setattr(change_gate, name, seam)
    return sent


async def _ask(ws: str, receipt: str, pane: str = "pa", done: list[Any] | None = None,
               kind: str = "account.delete") -> change_gate.Decision:
    """A change that is asked in both modes unless an instruction counts."""
    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if done is not None:
            done.extend(items)
        return [{"id": i["id"], "ok": True} for i in items]

    decision = await change_gate.authorize({"kind": "pane", "pane_id": pane, "pane_name": pane, "workspace": ws},
                                           kind, "delete one", [{"id": "j", "label": "j"}], ws, receipt,
                                           apply=apply)
    await change_gate.cards_sent()
    return decision


VOIDED_BY = {
    "turn end": lambda: _turn_end(),
    "typed in": lambda: asyncio.to_thread(user_commands.injected, "pa", "other words", "i-1"),
    "queued": lambda: asyncio.to_thread(user_commands.forget_local, "pa"),
}


@pytest.mark.parametrize("how", list(VOIDED_BY))
async def test_the_card_goes_back_to_the_chat_and_is_answered_there(window, ws, cards, how) -> None:
    rid = user_commands.issue("pa", "telegram", "tidy the schedule", TG)
    await VOIDED_BY[how]()
    done: list[Any] = []
    assert (await _ask(ws, rid, done=done)).decision == "request" and not done
    assert [c["chat"] for c in cards] == [TG]
    approve = next(token for token, does in cards[0]["buttons"].items() if does == "approve")
    assert (await change_gate.decide_by_button(approve, True, pressed_in=TG))["ok"] is True
    assert [i["id"] for i in done] == ["j"]


async def test_so_does_the_card_of_an_instruction_passed_on(window, ws, cards) -> None:
    rid = user_commands.issue("pa", "telegram", "tidy the schedule", TG)
    passed_on = user_commands.relay(rid, "pa", "pb")
    assert isinstance(passed_on, user_commands.Receipt)
    user_commands.handed_over("pb", "other words", "h-1")
    assert (await _ask(ws, passed_on.receipt_id, pane="pb")).decision == "request"
    assert [c["chat"] for c in cards] == [TG]


async def test_while_it_counts_the_same_change_is_carried_out(window, ws, cards) -> None:
    rid = user_commands.issue("pa", "telegram", "tidy the schedule", TG)
    passed_on = user_commands.relay(rid, "pa", "pb")
    assert isinstance(passed_on, user_commands.Receipt)
    assert (await _ask(ws, rid)).decision == "execute"
    assert (await _ask(ws, passed_on.receipt_id, pane="pb")).decision == "execute"
    assert cards == []


async def test_with_guard_off_deleting_a_schedule_needs_no_instruction(window, ws, cards) -> None:
    want = "request" if guard.master_cached() else "execute"
    assert (await _ask(ws, "", kind="scheduler.remove")).decision == want


async def test_another_pane_or_a_late_ask_finds_no_chat(window, ws, cards, monkeypatch) -> None:
    rid = user_commands.issue("pa", "telegram", "tidy the schedule", TG)
    await _turn_end()
    assert (await _ask(ws, rid, pane="pb")).decision == "request"
    now = user_commands._now()
    monkeypatch.setattr(user_commands, "_now", lambda: now + user_commands.RECEIPT_TTL_S + 1)
    assert (await _ask(ws, rid)).decision == "request"
    assert cards == []


async def test_a_voided_instruction_vouches_for_nothing(window) -> None:
    rid = user_commands.issue("pa", "telegram", "tidy the schedule", TG)
    await _turn_end()
    assert not _counts(rid)
    assert isinstance(user_commands.relay(rid, "pa", "pb"), user_commands.Refusal)
    # Only where it came from is still told to a plugin, as in 0.2.59.
    assert user_commands.origin_of("pa") == (user_commands.ORIGIN_CHAT, "telegram")


# ── What the card says of it ───────────────────────────────────────────────
def _said(decision: change_gate.Decision) -> str:
    """The line under the card's question, for a request no instruction vouches for."""
    request = change_gate.requests.get(decision.request_id).public()
    assert decision.decision == "request" and request["unasked"] is True
    chat = change_gate_text.card_text(request, "en").split("\n")[1]
    assert change_gate_text.window_card(request, "en")["lines"] == [chat]
    return chat


BEFORE = change_gate_text.s("instructed_before", "en")
BY_ITSELF = change_gate_text.s("unasked", "en", pane="pa")


@pytest.mark.parametrize("how", list(VOIDED_BY))
@pytest.mark.parametrize("given", ["typed here", "in a chat"])
async def test_the_card_says_the_pane_was_instructed_before_other_words_came(window, ws, cards, how, given) -> None:
    receipt = "local"
    if given == "typed here":
        _type()
    else:
        receipt = user_commands.issue("pa", "telegram", "tidy the schedule", TG)
    await VOIDED_BY[how]()
    assert _said(await _ask(ws, receipt)) == BEFORE


@pytest.mark.parametrize("case", ["nothing said", "not passed", "late", "another pane's"])
async def test_the_card_says_the_pane_did_it_by_itself_when_unsure(window, ws, cards, monkeypatch, case) -> None:
    if case == "another pane's":
        _type(pane="pb")
        user_commands.injected("pb", "other words", "i-1")
    elif case != "nothing said":
        _type()
        await _turn_end()
    if case == "late":
        now = user_commands._now()
        monkeypatch.setattr(user_commands, "_now", lambda: now + user_commands.RECEIPT_TTL_S + 1)
    assert _said(await _ask(ws, "" if case == "not passed" else "local")) == BY_ITSELF


@pytest.mark.parametrize("source", ["local", "telegram"])
async def test_a_pane_only_told_through_another_was_not_instructed_itself(window, ws, cards, source) -> None:
    rid = user_commands.issue("pb", source, "tidy the schedule", TG if source == "telegram" else None)
    passed_on = user_commands.relay(rid, "pb", "pa")
    assert isinstance(passed_on, user_commands.Receipt)
    await _turn_end()
    for receipt in (passed_on.receipt_id, "local"):
        assert _said(await _ask(ws, receipt)) == BY_ITSELF


@pytest.mark.parametrize("given", ["typed here", "in a chat"])
async def test_a_rebuilt_pane_was_still_instructed_before(window, ws, cards, given) -> None:
    receipt = "local"
    if given == "typed here":
        _type()
    else:
        receipt = user_commands.issue("pa", "telegram", "tidy the schedule", TG)
    await _turn_end()
    agent_messaging.register("pa2", "lead", ws, agent_key="claude", owner=window)
    agent_messaging.add_aliases("pa2", ["pa"], ws)
    assert _said(await _ask(ws, receipt, pane="pa2")) == BEFORE


async def test_only_that_a_line_was_typed_is_kept_and_for_how_long(window, monkeypatch) -> None:
    now = user_commands._now()
    monkeypatch.setattr(user_commands, "_now", lambda: now)
    _type()
    await _turn_end()
    assert user_commands._typed_voided == {"pa": now + user_commands.RECEIPT_TTL_S}
    assert user_commands._voided == {} and user_commands._receipts == {}


# ── Following Guard, and Guard or its own switch is off: as in 0.2.59 ───────
@pytest.fixture(params=["Guard", "its own switch"])
def guard_off(request, monkeypatch, mode) -> Callable[[], None]:
    """Off by either; what it gives switches that on again."""
    monkeypatch.setattr(user_commands, "HANDOVER_FOLLOWS_GUARD", True)
    monkeypatch.setattr(guard, "master_cached", lambda: request.param != "Guard")
    monkeypatch.setattr(guard, "switched_off", lambda name: name == "recheck" and request.param != "Guard")

    def on() -> None:
        monkeypatch.setattr(guard, "master_cached", lambda: True)
        monkeypatch.setattr(guard, "switched_off", lambda name: False)

    return on


async def test_with_guard_off_a_turn_end_changes_nothing(guard_off, window) -> None:
    _type()
    rid = _chat_line_on_its_way("pb")
    user_commands.injected("pb", f"[Navide MSG]\nreceipt: {rid}", "typed-1")
    before = (dict(user_commands._receipts), dict(user_commands._local_latest), dict(user_commands._in_transit))
    assert await _turn_end() == window.envelope
    assert (user_commands._receipts, user_commands._local_latest, user_commands._in_transit) == before
    assert _counts() and _counts(rid, "pb")


async def _handed_over_with_guard_off(window) -> str:
    rid = _chat_line_on_its_way()
    window.envelope = f"[Navide MSG] from: telegram:me\ntidy\nreceipt: {rid}"
    await _turn_end()
    window.envelope = "[Navide MSG] from: peer\nhello"
    return rid


async def test_with_guard_off_a_delivered_instruction_lasts_as_before(guard_off, window) -> None:
    """0.2.59 took it for still on its way: other words, handed over or typed in, left it."""
    rid = await _handed_over_with_guard_off(window)
    await _turn_end()
    user_commands.injected("pa", window.envelope, "typed-1")
    assert _counts(rid)


@pytest.mark.parametrize("typed_in", [False, True])
async def test_switching_guard_on_ends_that_with_the_next_words(guard_off, window, typed_in) -> None:
    rid = await _handed_over_with_guard_off(window)
    guard_off()
    assert _counts(rid)
    if typed_in:
        user_commands.injected("pa", window.envelope, "typed-1")
    else:
        await _turn_end()
    assert not _counts(rid)


async def test_switching_guard_off_brings_nothing_back(guard_off, window, monkeypatch) -> None:
    guard_off()
    _type()
    rid = user_commands.issue("pa", "telegram", "tidy the schedule", TG)
    await _turn_end()
    monkeypatch.setattr(guard, "master_cached", lambda: False)
    assert not _counts() and not _counts(rid)


async def test_with_guard_off_only_what_it_asks_anyway_is_asked(guard_off, window, ws, cards) -> None:
    """Deleting an account is asked with Guard off too, so its own switch does not carry it out either."""
    _type()
    user_commands.injected("pa", "[Navide MSG] from: peer\nhello", "typed-1")
    assert (await _ask(ws, "local", kind="scheduler.update")).decision == "execute" and cards == []
    asked = await _ask(ws, "local")
    assert _said(asked) == (BEFORE if guard.switched_off("recheck") else BY_ITSELF)


async def test_with_guard_off_reading_changes_nothing(guard_off, msg_log, read) -> None:
    msg_log.append([_row()])
    _type()
    assert len(await read()) == 1
    assert _counts()
    guard_off()  # switched on: read while it was off, it ends what came before
    assert not _counts()
    _type()
    await read()
    assert not _counts()


async def test_with_guard_off_the_inbox_through_ui_invoke_changes_nothing(guard_off, window, ws, monkeypatch) -> None:
    async def answer(*_a: Any, **_k: Any) -> dict[str, Any]:
        return _INBOX

    monkeypatch.setattr(mcp, "_ui_request", answer)
    _type()
    await mcp.ui_invoke(ws, "ui.messaging.readIncoming", _ctx(), args={"paneId": "pa", "reserve": False})
    mcp._expect_ui_late_result("r1", "ui.messaging.readIncoming")
    try:
        mcp.resolve_ui_invoke("r1", _INBOX)
        assert (await mcp.ui_invoke_result("r1", _ctx()))["status"] == "done"
    finally:
        mcp._ui_late_results.pop("r1", None)
    assert _counts()


async def test_words_typed_in_void_it_with_guard_off_but_not_with_its_own_switch_off(guard_off, window) -> None:
    _type()
    user_commands.injected("pa", "[Navide MSG] from: peer\nhello", "typed-1")
    assert _counts() is guard.switched_off("recheck")


@pytest.mark.parametrize("found, counts", [(True, True), (False, False), ("unreadable", True), ("slow", True)])
async def test_a_switch_nothing_has_read_is_read(monkeypatch, found, counts) -> None:
    def master_enabled() -> bool:
        if found == "unreadable":
            raise OSError("no database")
        if found == "slow":
            time.sleep(0.3)
            return False
        return found

    monkeypatch.setattr(user_commands, "HANDOVER_FOLLOWS_GUARD", True)
    monkeypatch.setattr(user_commands, "GUARD_READ_S", 0.05 if found == "slow" else 5)
    monkeypatch.setattr(guard, "master_cached", lambda: None)
    monkeypatch.setattr(guard, "store", lambda: SimpleNamespace(master_enabled=master_enabled))
    assert await user_commands.handover_counts() is counts


@pytest.mark.parametrize("on", [False, True])
async def test_the_first_words_after_a_restart_read_the_saved_switch(window, tmp_path, monkeypatch, on) -> None:
    """Nothing has read Guard's switch yet, and its real store answers: a user
    who turned Guard off is not asked once more at every start."""
    monkeypatch.undo()
    guard_store.GuardStore(Database(tmp_path / "navide.db")).set_enabled(on)
    monkeypatch.setattr(app, "database", Database(tmp_path / "navide.db"))
    monkeypatch.setattr(guard, "_store", None)
    assert guard.master_cached() is None
    _type()
    started = time.monotonic()
    assert await _turn_end() == window.envelope
    assert _counts() is not on
    assert guard.master_cached() is on and time.monotonic() - started < user_commands.GUARD_READ_S


@pytest.mark.parametrize("master", [True, False, None])
@pytest.mark.parametrize("own", [True, False, None])
async def test_the_two_switches_together(tmp_path, monkeypatch, master, own) -> None:
    """None: not read yet. Its own switch then counts as on, and Guard's is as
    it was: known to be on, or not, for a caller that cannot wait."""
    monkeypatch.undo()
    store = guard_store.GuardStore(Database(tmp_path / "navide.db"))
    store.master_enabled(), store.switches()
    if master is not None:
        store.set_enabled(master)
    if own is not None:
        store.set_switch("recheck", own)
    store._invalidate(**({"_enabled_cache": None} if master is None else {}),
                      **({"_switch_recheck_cache": None} if own is None else {}))
    monkeypatch.setattr(guard, "_store", store)
    assert user_commands._handover_counts_now() is (master is True and own is not False)
    assert await user_commands.handover_counts() is (own is False or master is not False)  # with its own off, only noted


def test_it_follows_guard_until_the_user_chooses(monkeypatch) -> None:
    monkeypatch.undo()
    assert user_commands.HANDOVER_FOLLOWS_GUARD is True
