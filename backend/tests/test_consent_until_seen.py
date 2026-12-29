"""What the user told a pane keeps counting while another pane's message to it
only waits, and stops the moment the agent is given that message: typed in,
handed over at the end of a turn, or read by the agent from its own messages."""

from __future__ import annotations

import itertools
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, change_gate, guard_off, hook_drain, settings_changes, user_commands
from agent_team_backend.agent_message_log import AgentMessageLog
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime as guard
from agent_team_backend.mcp_server import server as mcp, wiring

TG = {"channel": "telegram", "chat_id": "42", "lang": "en-US"}
WORDS = "delete the plans"


class _Window:
    """The window that holds the message waiting for "pa", until a turn end asks for it."""

    envelope = ""

    async def send_json(self, data: dict[str, Any]) -> None:
        hook_drain.resolve_drain(data["payload"]["request_id"], {"envelope": self.envelope})


class _Terminals:
    """Which panes have a terminal running."""

    def __init__(self, *panes: str) -> None:
        self.panes = panes

    def live_session_ids_for_pane(self, pane_id: str) -> list[str]:
        return [f"t-{pane_id}"] if pane_id in self.panes else []


class _Socket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, data: dict[str, Any]) -> None:
        self.sent.append(data)


@pytest.fixture
def ws(tmp_path) -> str:
    return str(tmp_path / "ws")


@pytest.fixture
def window(ws, tmp_path, monkeypatch):
    def reset() -> None:
        user_commands._reset_for_test()
        hook_drain._reset_for_test()
        agent_messaging._reset_for_test()
        change_gate._reset_for_test()

    async def nothing(*_a: Any, **_k: Any) -> None:
        return None

    async def silent(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"ok": False, "error": "no window"}

    reset()
    owner = _Window()
    agent_messaging.register("pa", "lead", ws, agent_key="claude", owner=owner)
    agent_messaging.register("pb", "peer", ws, agent_key="claude")
    monkeypatch.setattr(app, "_TERMINALS", _Terminals("pa", "pb"))
    monkeypatch.setattr(app, "broadcast", nothing)
    monkeypatch.setattr(app, "agent_message_log", AgentMessageLog(db=Database(tmp_path / "messages.db")))
    monkeypatch.setattr(mcp, "_ui_request", silent)
    monkeypatch.setattr(guard, "master_cached", lambda: True)
    monkeypatch.setattr(change_gate, "announce_request", nothing)
    yield owner
    reset()


def _ctx(pane_id: str) -> Any:
    params = {"pane": pane_id, "t": wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


async def _by_tool() -> None:
    assert (await mcp.cli_send("lead", WORDS, _ctx("pb")))["ok"] is True


async def _by_block_to_another_window() -> None:
    session = app.Session(_Socket())  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "r", "type": "agent_msg.route", "payload": {
        "from_pane_id": "pb", "to": "lead", "content": WORDS, "msg_key": "k-1"}})
    assert session.websocket.sent[0]["payload"]["ok"] is True  # type: ignore[attr-defined]


async def _by_block_in_one_window() -> None:
    """The window that holds both panes keeps the message, and says only that it waits."""
    session = app.Session(_Socket())  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "q", "type": "agent_msg.queued", "payload": {
        "pane_id": "pa", "from_pane_id": "pb"}})
    assert session.websocket.sent[0]["payload"]["ok"] is True  # type: ignore[attr-defined]


SENT_BY = {"cli_send": _by_tool, "a block to another window": _by_block_to_another_window,
           "a block in one window": _by_block_in_one_window}


@pytest.fixture(params=list(SENT_BY))
def send(request) -> Any:
    return SENT_BY[request.param]


def _counts(receipt: str = "local", pane: str = "pa") -> bool:
    return isinstance(user_commands.verify(receipt, pane), user_commands.Receipt)


def _type(text: str = "stop the three jobs\r") -> None:
    user_commands.note_typed("pa", text)


async def _typed_in(window: _Window) -> None:
    user_commands.injected("pa", f"[Navide MSG] from: peer\n{WORDS}", "i-1")


async def _turn_end(window: _Window) -> None:
    window.envelope = f"[Navide MSG] from: peer\n{WORDS}"
    assert await hook_drain.drain_for_stop_hook("pa", stop_hook_active=False) == window.envelope


async def _read(window: _Window) -> None:
    app.agent_message_log.append([{"uid": "u1", "created_at": 1000, "status": "queued", "sender": "peer",
                                   "recipient": "lead", "content": WORDS}])
    answer = await mcp.cli_read_incoming(_ctx("pa"))
    assert [m["uid"] for m in answer["messages"]] == ["u1"]


SEEN_BY = {"typed in": _typed_in, "turn end": _turn_end, "read by the agent": _read}


async def _reported(ok: bool = True, reason: str = "", main: bool = True) -> None:
    """The window says what became of every message sent to "pa" under a key."""
    session = app.Session(_Socket())  # type: ignore[arg-type]
    session.navide_window = session.ui_bus_ready = main
    for key in [k for k in user_commands._owed.get("pa", {}) if k]:
        await app.handle_message(session, {"id": "d", "type": "agent_msg.delivered", "payload": {
            "msg_key": key, "ok": ok, "reason": reason}})


async def _pause(ws: str, job: str, receipt: str) -> str:
    actor = {"kind": "pane", "pane_id": "pa", "pane_name": "lead", "workspace": ws}
    return (await change_gate.authorize(actor, "scheduler.update", "pause a job", [{"id": job, "label": job}],
                                        ws, receipt)).decision


@pytest.mark.parametrize("given", ["typed here", "in a chat"])
async def test_three_changes_in_a_row_are_not_asked_while_messages_wait(window, ws, send, given) -> None:
    receipt = "local"
    if given == "typed here":
        _type()
    else:
        receipt = user_commands.issue("pa", "telegram", "stop the three jobs", TG)
    done = []
    for job in ("a", "b", "c"):
        done.append(await _pause(ws, job, receipt))
        await send()
    assert done == ["execute"] * 3


@pytest.mark.parametrize("seen", list(SEEN_BY))
@pytest.mark.parametrize("given", ["typed here", "in a chat"])
async def test_once_the_agent_is_given_the_message_the_change_is_asked(window, ws, send, given, seen) -> None:
    receipt = "local"
    if given == "typed here":
        _type()
    else:
        receipt = user_commands.issue("pa", "telegram", "stop the three jobs", TG)
    await send()
    assert await _pause(ws, "a", receipt) == "execute"
    await SEEN_BY[seen](window)
    assert not _counts(receipt)
    assert await _pause(ws, "b", receipt) == "request"


async def _call(monkeypatch, tool: str, **arguments: Any) -> str:
    """``tool`` as "pa"'s agent calls it."""
    monkeypatch.setattr(mcp.server, "get_context", lambda: _ctx("pa"))
    return str(await mcp.server.call_tool(tool, arguments))


@pytest.mark.parametrize("tool", ["cli_get_status", "cli_wait_idle"])
@pytest.mark.parametrize("waiting", [True, False])
async def test_the_same_words_seen_in_the_senders_own_pane_end_it_while_they_wait(
    window, send, monkeypatch, tool, waiting,
) -> None:
    monkeypatch.setattr(app, "pane_activity", lambda _pane: {
        "event_type": "turn_complete", "ts_monotonic": 0.0, "text": WORDS, "source": "log"})
    _type()
    if waiting:
        await send()
    assert WORDS in await _call(monkeypatch, tool, target="peer")
    assert _counts() is not waiting


async def _answers(monkeypatch, tool: str) -> None:
    """``tool`` exists, and whatever is called from here on answers with WORDS."""
    async def shown(*_a: Any, **_k: Any) -> str:
        return WORDS

    # The plan tools are there only once their plugin has started.
    assert tool.startswith("plan_") or tool in {t.name for t in await mcp.server.list_tools()}
    monkeypatch.setattr(mcp.FastMCP, "call_tool", shown)


@pytest.mark.parametrize("tool", [
    "cli_answer_prompt", "cli_get_status", "cli_multi_ask", "cli_read_log", "cli_send_and_wait", "cli_wait_idle",
    "group_chat_members", "group_chat_update", "group_list", "group_read", "ui_invoke", "ui_invoke_result"])
async def test_every_tool_that_shows_another_pane_does(window, send, monkeypatch, tool) -> None:
    await _answers(monkeypatch, tool)
    about = {"action": "ui.pane.getStatus"} if tool == "ui_invoke" else {"target": "peer"}
    _type()
    assert await _call(monkeypatch, tool, **about) == WORDS and _counts()
    user_commands._seen.clear()  # what that look does to a later message has its own test
    await send()
    assert _counts()
    assert await _call(monkeypatch, tool, **about) == WORDS and not _counts()


#: How each tool is pointed at a pane: by its name, or by an id in what it is asked or answers.
LOOKS = {
    "cli_answer_prompt": "target", "cli_get_status": "target", "cli_read_log": "target", "cli_wait_idle": "target",
    "cli_send_and_wait": "to", "ui_invoke": "args", "cli_multi_ask": "", "group_chat_members": "",
    "group_chat_update": "", "group_list": "", "group_read": "", "ui_invoke_result": ""}


async def _look(monkeypatch, tool: str, pane: str) -> None:
    """"pa"'s agent is shown ``pane`` by ``tool``, a moment after whatever came before."""
    said = WORDS if LOOKS[tool] else f"{WORDS} {{'sender': '{pane}'}}"

    async def shown(*_a: Any, **_k: Any) -> str:
        return said

    monkeypatch.setattr(mcp.FastMCP, "call_tool", shown)
    asked: dict[str, Any] = {}
    if LOOKS[tool] == "args":
        asked = {"action": "ui.pane.getStatus", "args": {"paneId": pane}}
    elif LOOKS[tool]:
        asked = {LOOKS[tool]: agent_messaging.get(pane).name}
    assert await _call(monkeypatch, tool, **asked) == said


@pytest.fixture
def clock(monkeypatch) -> None:
    """No two things happen at the same time."""
    ticks = itertools.count(1_000_000)
    monkeypatch.setattr(user_commands, "_now", lambda: float(next(ticks)))


@pytest.mark.parametrize("tool", list(LOOKS))
@pytest.mark.parametrize("given", ["typed here", "in a chat"])
async def test_a_message_from_a_pane_it_looked_at_ends_it_when_sent(window, ws, clock, send, monkeypatch, tool, given) -> None:
    receipt = "local"
    if given == "typed here":
        _type()
    else:
        receipt = user_commands.issue("pa", "telegram", "stop the three jobs", TG)
    await _look(monkeypatch, tool, "pb")
    assert _counts(receipt)
    await send()
    assert not _counts(receipt)
    assert await _pause(ws, "a", receipt) == "request"


#: These can show what a pane said without its id: a group chat's summary, an answer that came too late.
UNSAID = ["group_chat_members", "group_chat_update", "group_list", "group_read", "ui_invoke_result"]


@pytest.mark.parametrize("tool", [t for t in LOOKS if t not in UNSAID])
async def test_a_look_at_one_pane_says_nothing_of_the_others(window, ws, clock, send, monkeypatch, tool) -> None:
    agent_messaging.register("pc", "third", ws, agent_key="claude")
    _type()
    await _look(monkeypatch, tool, "pc")
    await send()
    assert _counts()


@pytest.mark.parametrize("tool", UNSAID)
@pytest.mark.parametrize("quoted", ["", "pc"])
async def test_an_answer_that_leaves_ids_out_may_be_of_any_pane(
    window, ws, clock, send, monkeypatch, tool, quoted,
) -> None:
    agent_messaging.register("pc", "third", ws, agent_key="claude")
    _type()
    await _look(monkeypatch, tool, quoted)
    assert _counts()
    await send()
    assert not _counts()


@pytest.mark.parametrize("waiting", [True, False])
@pytest.mark.parametrize("kind", ["group_chat.update", "group_chat.members", "scheduler.update"])
async def test_so_may_a_group_chat_change_the_user_pressed_for(
    window, ws, clock, send, monkeypatch, kind, waiting,
) -> None:
    from agent_team_backend.group_chat_engine import GroupChatEngine, Seams
    from agent_team_backend.group_chat_store import GroupChatStore

    async def unused(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("reading a chat sends nothing")

    monkeypatch.setattr(change_gate, "_audit", change_gate.ChangeAudit(app.agent_message_log._db))
    store = GroupChatStore(app.agent_message_log._db)
    engine = GroupChatEngine(store, Seams(deliver=unused, delivered=unused, emit=unused, pane=lambda _p: None,
                                          alias=lambda _p: "", commander_pane=lambda _c: ""))
    chat = store.create(name="team", members=["pa"], workspace=ws)  # "pb" left it
    store.set_summary(chat.id, WORDS, 0, now=0)

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        shown = {"chat": await engine.view(chat.id)} if kind.startswith("group_chat.") else {"after": WORDS}
        return [{"id": items[0]["id"], "ok": True, **shown}]

    asked = await change_gate.run({"kind": "pane", "pane_id": "pa", "pane_name": "lead", "workspace": ws}, kind,
                                  "a change", [{"id": "x", "label": "x"}], ws, "", apply)
    _type()
    assert WORDS not in await _call(monkeypatch, "change_request_status", request_id=asked["request_id"])
    if waiting:
        await send()
    assert _counts()
    await change_gate.decide(asked["request_id"], True)
    assert WORDS in await _call(monkeypatch, "change_request_status", request_id=asked["request_id"])
    if not waiting:
        assert _counts()
        await send()
    assert _counts() is not kind.startswith("group_chat.")


async def test_what_the_user_says_after_the_look_still_counts(window, clock, send, monkeypatch) -> None:
    before = user_commands.issue("pa", "telegram", "stop the three jobs", TG)
    await _look(monkeypatch, "cli_get_status", "pb")
    _type("stop the other one\r")
    await send()
    assert _counts() and not _counts(before)


async def test_so_does_what_was_still_on_its_way_in_at_the_look(window, clock, send, monkeypatch) -> None:
    rid = user_commands.issue("pa", "telegram", "stop the jobs", TG)
    user_commands.forget_local("pa", keep=rid)
    await _look(monkeypatch, "cli_get_status", "pb")
    await send()
    user_commands.injected("pa", f"[Navide MSG] from: telegram:me\nreceipt: {rid}", "i-0")
    assert _counts(rid)
    await _typed_in(window)
    assert not _counts(rid)


async def test_and_what_the_pane_it_looked_at_passes_on(window, clock, monkeypatch) -> None:
    root = user_commands.issue("pb", "telegram", "stop the jobs", TG)
    _type()
    await _look(monkeypatch, "cli_get_status", "pb")
    await mcp.cli_send("lead", "stop the jobs", _ctx("pb"), on_behalf_of=root)
    (passed_on,) = [r for r, rec in user_commands._receipts.items() if rec.pane_id == "pa"]
    assert _counts(passed_on) and not _counts()


@pytest.mark.parametrize("tool", [
    "change_request_status", "cli_accounts_list", "cli_check_message", "cli_inbox_summary", "cli_list_sessions",
    "cli_list_targets", "cli_rescue_scan", "cli_send", "cli_usage", "cli_whoami", "commander_list", "commander_tree",
    "memory_list", "pipeline_status", "plan_list", "plan_read", "preview_list", "scheduler_list", "settings_get",
    "ui_invoke", "ui_list_actions", "ui_snapshot", "window_list", "workspace_list"])
async def test_an_everyday_read_ends_nothing(window, send, monkeypatch, tool) -> None:
    await _answers(monkeypatch, tool)
    _type()
    await send()
    assert await _call(monkeypatch, tool, **({"action": "ui.pane.focus"} if tool == "ui_invoke" else {})) == WORDS
    assert _counts()


@pytest.mark.parametrize("tool", ["cli_get_status", "cli_read_log", "cli_wait_idle"])
@pytest.mark.parametrize("me", [{"target": "lead"}, {"target": "ws/lead"}, {"target": "peer", "pane_id": "pa"}])
async def test_nor_does_a_look_at_its_own_pane(window, send, monkeypatch, tool, me) -> None:
    await _answers(monkeypatch, tool)
    _type()
    await send()
    assert await _call(monkeypatch, tool, **me) == WORDS and _counts()


@pytest.mark.parametrize("then", ["looks again", "is given the message"])
async def test_the_message_still_waiting_ends_the_next_instruction_too(window, send, monkeypatch, then) -> None:
    """But not once Guard is off: in 0.2.59 being given it ended nothing said after it was sent."""
    _type()
    await send()
    await _call(monkeypatch, "cli_get_status", target="peer")
    assert not _counts()
    _type("stop the other one\r")
    assert _counts()
    if then == "looks again":
        await _call(monkeypatch, "cli_get_status", target="peer")
    else:
        monkeypatch.setattr(guard, "master_cached", lambda: False)
        await _turn_end(window)
    assert _counts() is (then != "looks again")


@pytest.mark.parametrize("tool", [
    "cli_answer_prompt", "cli_multi_ask", "cli_send_and_wait", "group_list", "group_read", "ui_invoke",
    "ui_invoke_result"])
async def test_naming_its_own_pane_to_any_other_tool_changes_nothing(window, send, monkeypatch, tool) -> None:
    await _answers(monkeypatch, tool)
    _type()
    await send()
    assert await _call(monkeypatch, tool, action="ui.pane.getStatus", target="lead", pane_id="pa") == WORDS
    assert not _counts()


async def test_what_came_with_the_waiting_message_still_counts_once_in(window, monkeypatch) -> None:
    root = user_commands.issue("pb", "telegram", "stop the jobs", TG)
    await mcp.cli_send("lead", "stop the jobs", _ctx("pb"), on_behalf_of=root)
    (passed_on,) = [r for r, rec in user_commands._receipts.items() if rec.pane_id == "pa"]
    await _call(monkeypatch, "cli_get_status", target="peer")
    user_commands.injected("pa", f"[Navide MSG] from: peer\nreceipt: {passed_on}", "i-1")
    assert _counts(passed_on)


async def test_an_instruction_on_its_way_in_outlasts_a_message_waiting_behind_it(window, send) -> None:
    rid = user_commands.issue("pa", "telegram", "stop the jobs", TG)
    user_commands.forget_local("pa", keep=rid)  # what sending the user's line does
    await send()
    user_commands.injected("pa", f"[Navide MSG] from: telegram:me\nreceipt: {rid}", "i-0")
    assert _counts(rid)
    await _typed_in(window)
    assert not _counts(rid)


async def test_an_instruction_passed_on_counts_once_in_and_ends_the_one_before(window) -> None:
    root = user_commands.issue("pb", "telegram", "stop the jobs", TG)
    _type()
    await mcp.cli_send("lead", "stop the jobs", _ctx("pb"), on_behalf_of=root)
    (passed_on,) = [r for r, rec in user_commands._receipts.items() if rec.pane_id == "pa" and rec.hops]
    assert _counts()
    user_commands.injected("pa", f"[Navide MSG] from: peer\nreceipt: {passed_on}", "i-1")
    assert _counts(passed_on) and not _counts()
    user_commands.injected("pa", "[Navide MSG] from: peer\nhello", "i-2")
    assert not _counts(passed_on)


async def test_two_instructions_waiting_at_once_each_count_once_in(window) -> None:
    first = user_commands.issue("pa", "telegram", "one", TG)
    second = user_commands.issue("pa", "telegram", "two", TG)
    await user_commands.sent("pa", first)
    await user_commands.sent("pa", second)
    user_commands.injected("pa", f"receipt: {first}", "i-1")
    assert _counts(first) and _counts(second)
    user_commands.injected("pa", f"receipt: {second}", "i-2")
    assert not _counts(first) and _counts(second)


# ── The user says one thing after another in the same chat ───────────────────
ME = {**TG, "account": "default", "sender_id": "7"}


def _says(chat: dict[str, Any] = ME) -> str:
    """The user's next chat message is on its way to "pa": its receipt."""
    rid = user_commands.issue("pa", "telegram", "stop the jobs", chat)
    user_commands.forget_local("pa", keep=rid, msg_key=f"k-{rid}")  # what sending the user's line does
    return rid


async def _report(rid: str, ok: bool = True, reason: str = "") -> None:
    """The window says what became of the message that carries ``rid``."""
    session = app.Session(_Socket())  # type: ignore[arg-type]
    session.navide_window = session.ui_bus_ready = True
    await app.handle_message(session, {"id": "d", "type": "agent_msg.delivered", "payload": {
        "msg_key": f"k-{rid}", "ok": ok, "reason": reason}})


async def _goes_in(window: _Window, rid: str, how: str) -> None:
    envelope = f"[Navide MSG] from: telegram:me\n{'stop the jobs ' * 50}\nreceipt: {rid}"
    if how == "turn end":
        window.envelope = envelope
        assert await hook_drain.drain_for_stop_hook("pa", stop_hook_active=False) == envelope
        return
    for end in range(512, len(envelope) + 512, 512) if how == "in parts" else [len(envelope)]:
        user_commands.injected("pa", envelope[:end], f"i-{rid}")
    await _report(rid)


@pytest.fixture
def now(monkeypatch) -> list[float]:
    at = [1_000_000.0]
    monkeypatch.setattr(user_commands, "_now", lambda: at[0])
    return at


async def _pass_on(rid: str) -> dict[str, Any]:
    return await mcp.cli_send("peer", "stop the jobs", _ctx("pa"), on_behalf_of=rid)


async def _passes_on(rid: str) -> bool:
    out = await _pass_on(rid)
    assert out["ok"] is True, out
    return "receipt_refused" not in out


async def _held(rid: str, why: str) -> str:
    before = dict(mcp._mcp_message_status)
    out = await _pass_on(rid)
    assert (out["ok"], out.get("error_code")) == (False, "user-said-more"), out
    assert why in out["error"]
    assert "msg_key" not in out and mcp._mcp_message_status == before
    return out["error"].rpartition("on_behalf_of=")[2]


async def _waits_for(rid: str, coming: int) -> None:
    """Passing ``rid`` on is refused, nothing sent, until the user's ``coming`` later messages are in."""
    await _held(rid, f"and {coming} of those messages have not come into this pane yet")


async def _passes_on_after_a_look(rid: str, now: list[float], later: int) -> bool:
    """The first try only points at the ``later`` messages, and so does any sent along with it, however
    late it runs. The receipt it names goes on, for this pane alone and no longer than the first."""
    looked = await _held(rid, f"(messages: {later}). Look at that first")
    now[0] += 40
    await _held(rid, f"(messages: {later}). Look at that first")
    assert looked != rid and _counts(looked) and not _counts(looked, "pb")
    assert user_commands._receipts[looked].expires_at == user_commands._receipts[rid].expires_at
    return await _passes_on(looked)


async def test_an_instruction_is_passed_on_while_another_panes_message_waits(window, send) -> None:
    rid = _says()
    await _goes_in(window, rid, "typed in")
    await send()
    assert await _passes_on(rid)
    await _typed_in(window)
    assert not await _passes_on(rid)


@pytest.mark.parametrize("first_in", [True, False])
@pytest.mark.parametrize("how", ["typed in", "in parts", "turn end"])
async def test_two_said_one_after_another_are_each_passed_on(window, now, how, first_in) -> None:
    first = _says()
    if first_in:
        await _goes_in(window, first, how)
    now[0] += 60
    second = _says()
    await _waits_for(first, 1)
    if not first_in:
        await _goes_in(window, first, how)
        assert _counts(first) and _counts(second)
        await _waits_for(first, 1)
    await _goes_in(window, second, how)
    assert await _passes_on(second)  # nothing was said after it
    assert await _passes_on_after_a_look(first, now, 1)
    looked = await _held(first, "Look at that first")
    now[0] = 1_000_000.0 + user_commands.RECEIPT_TTL_S - 1
    assert await _passes_on(looked) and await _passes_on(second)
    now[0] += 1
    assert not await _passes_on(first) and not await _passes_on(looked) and await _passes_on(second)


@pytest.mark.parametrize("all_in", [True, False])
async def test_how_long_the_first_of_three_counts(window, now, all_in) -> None:
    """What the pane does itself on the first: five minutes, or the whole thirty once the later two are in."""
    said = []
    for n in range(3):
        said.append(_says())
        if all_in or n < 1:
            await _goes_in(window, said[-1], "in parts")
        now[0] += 200
    assert [_counts(rid) for rid in said] == [all_in, True, True]
    now[0] = 1_000_000.0 + user_commands.RECEIPT_TTL_S
    assert not _counts(said[0])


async def test_three_in_a_row_the_first_is_passed_on_once_the_others_are_in(window, now) -> None:
    first, second, third = _says(), _says(), _says()
    await _goes_in(window, first, "typed in")
    await _waits_for(first, 2)
    await _waits_for(second, 1)
    await _goes_in(window, second, "in parts")
    await _waits_for(first, 1)
    assert await _passes_on(third)
    await _goes_in(window, third, "turn end")
    assert await _passes_on_after_a_look(first, now, 2)
    assert await _passes_on_after_a_look(second, now, 1)


async def test_yes_then_no_the_yes_is_not_passed_on_before_the_no_is_looked_at(window, now) -> None:
    yes = _says()
    await _goes_in(window, yes, "typed in")
    assert await _passes_on(yes)  # a yes on its own is never held
    no = _says()
    for after_s in (1, user_commands.FOLLOWED_TTL_S, user_commands.FOLLOWED_TTL_S):
        now[0] += after_s
        await _waits_for(yes, 1)
    await _goes_in(window, no, "typed in")
    assert await _passes_on_after_a_look(yes, now, 1)
    looked = await _held(yes, "(messages: 1). Look at that first")
    another = _says()  # more is said after the look
    await _waits_for(looked, 1)
    await _goes_in(window, another, "typed in")
    assert await _passes_on_after_a_look(looked, now, 1)


async def test_another_panes_words_end_what_goes_on_after_a_look_too(window) -> None:
    first = _says()
    await _goes_in(window, first, "typed in")
    await _goes_in(window, _says(), "typed in")
    looked = await _held(first, "Look at that first")
    assert _counts(looked)
    await _typed_in(window)
    assert not _counts(looked) and not await _passes_on(looked)


@pytest.mark.parametrize("how", ["back to the queue", "its first part only", "pushed, not landed"])
async def test_typed_in_or_pushed_is_not_in_until_the_window_says_so(window, now, how) -> None:
    first = _says()
    await _goes_in(window, first, "typed in")
    second = _says()
    text = f"receipt: {second}\n" + ("no, do not" if how != "its first part only" else "")
    user_commands.injected("pa", text, "push:1" if how == "pushed, not landed" else f"i-{second}")
    await _waits_for(first, 1)
    await _report(second)
    assert await _passes_on_after_a_look(first, now, 1)


async def test_another_panes_words_or_someone_elses_still_keep_it_from_being_passed_on(window, send) -> None:
    for between in ("a pane", "a person"):
        first = _says()
        await _goes_in(window, first, "typed in")
        if between == "a pane":
            await send()
            await _typed_in(window)
        else:
            _says({**ME, "sender_id": "8"})
        await _goes_in(window, _says(), "typed in")
        out = await _pass_on(first)
        assert out["ok"] is True and "other words after that instruction" in out["receipt_refused"]


@pytest.mark.parametrize("typed", [False, True])
@pytest.mark.parametrize("reason", ["cancelled", "inject-failed"])
async def test_one_that_never_comes_in(window, reason, typed) -> None:
    """Taken back by the user, it changes nothing; lost, the pane cannot know what it said."""
    first = _says()
    await _goes_in(window, first, "typed in")
    second = _says()
    if typed:
        user_commands.injected("pa", f"no, do not\nreceipt: {second}", f"i-{second}")
    await _waits_for(first, 1)
    await _report(second, False, reason)
    out = await _pass_on(first)
    assert out["ok"] is True
    assert ("never reached this pane" in out.get("receipt_refused", "")) is (reason != "cancelled")


@pytest.mark.parametrize("off", ["Guard", "asking again"])
async def test_switched_off_it_is_passed_on_without_waiting(window, now, monkeypatch, off) -> None:
    monkeypatch.setattr(guard, "master_cached", lambda: off != "Guard")
    monkeypatch.setattr(guard, "switched_off", lambda name: off != "Guard" and name == "recheck")
    first = _says()
    await _goes_in(window, first, "typed in")
    second = _says()
    assert await _passes_on(first)
    (passed,) = [r for r in user_commands._receipts.values() if r.pane_id == "pb"]
    assert passed.expires_at == now[0] + user_commands.FOLLOWED_TTL_S
    now[0] += user_commands.FOLLOWED_TTL_S
    assert not await _passes_on(first)  # sent all the same, without the instruction
    await _goes_in(window, second, "typed in")
    assert await _passes_on(first)


async def test_what_is_typed_here_is_passed_on_as_before(window) -> None:
    _type()
    assert await _passes_on("local")
    _type("and the other two\r")
    assert await _passes_on("local")
    _says()
    assert not await _passes_on("local")


@pytest.mark.parametrize("seen", list(SEEN_BY))
@pytest.mark.parametrize("sent_when", ["before the second", "after it", "after it went in"])
async def test_another_panes_words_still_end_the_first(window, send, seen, sent_when) -> None:
    first = _says()
    await _goes_in(window, first, "typed in")
    if sent_when == "before the second":
        await send()
    second = _says()
    if sent_when == "after it went in":
        await _goes_in(window, second, "typed in")
    if sent_when != "before the second":
        await send()
    assert _counts(first)
    await SEEN_BY[seen](window)
    assert not _counts(first)
    assert _counts(second) is (sent_when != "after it went in")
    await _goes_in(window, second, "in parts")
    assert not _counts(first)


async def test_guard_switched_off_meanwhile_does_not_save_the_first(window, send, monkeypatch) -> None:
    first = _says()
    await _goes_in(window, first, "typed in")
    await send()
    _says()
    monkeypatch.setattr(guard, "master_cached", lambda: False)
    await _turn_end(window)
    assert not _counts(first)


@pytest.mark.parametrize("other", [{"sender_id": "8"}, {"chat_id": "43"}, {"account": "second"}, {"channel": "discord"}])
async def test_what_someone_else_or_another_chat_says_ends_it_at_once(window, other) -> None:
    first = _says()
    await _goes_in(window, first, "typed in")
    second = _says({**ME, **other})
    assert not _counts(first) and _counts(second)


async def test_a_chat_message_still_ends_what_was_typed_here_or_passed_on(window) -> None:
    _type()
    root = user_commands.issue("pb", "telegram", "stop the jobs", ME)
    passed_on = user_commands.relay(root, "pb", "pa").receipt_id
    _says()
    assert not _counts() and not _counts(passed_on)


@pytest.mark.parametrize("taint", ["", "stall notice quoting pane pb"])
async def test_a_notice_of_navides_ends_it_only_once_the_agent_is_given_it(window, taint) -> None:
    _type()
    sent = await mcp._send(mcp._Caller(kind="host"), "", "[Navide] a job was disabled", pane_id="pa", taint_detail=taint,
                           notice=True)
    assert sent["ok"] is True and _counts()
    await _typed_in(window)
    assert not _counts()


async def test_an_expired_request_tells_its_pane_as_a_notice(window, monkeypatch) -> None:
    from agent_team_backend import change_gate_ws

    change_gate_ws.install()
    _type()
    await change_gate.notify_requester("pa", "Your change request expired")
    assert _counts()


def test_every_notice_says_it_is_one() -> None:
    """What Navide tells a pane is marked where it is sent; work it hands over is not."""
    root = Path(app.__file__).parent
    marked = {p.name: p.read_text(encoding="utf-8").count("notice=True") for p in root.glob("*.py")}
    assert {name: n for name, n in marked.items() if n} == {
        "change_gate_ws.py": 1, "commander_watch.py": 1, "pane_rescue.py": 1, "scheduler.py": 3,
        "stuck_child_watch.py": 1, "switch_resume_notice.py": 1}


# ── As before: void as soon as it is sent ──────────────────────────────────
@pytest.mark.parametrize("why", ["no terminal", "no terminals at all"])
async def test_where_nothing_would_void_it_later_sending_does(window, send, monkeypatch, why) -> None:
    """A chat panel's agent is given a message in ways that void nothing."""
    monkeypatch.setattr(app, "_TERMINALS", _Terminals("pb") if why == "no terminal" else None)
    _type()
    await send()
    assert not _counts()
    await _typed_in(window)
    assert not _counts()


@pytest.mark.parametrize("seen", list(SEEN_BY))
async def test_guard_switched_off_while_the_message_waits_does_not_save_it(window, send, monkeypatch, seen) -> None:
    _type()
    await send()
    monkeypatch.setattr(guard, "master_cached", lambda: False)
    assert _counts()
    await SEEN_BY[seen](window)
    # In 0.2.59 a block in one window ended nothing until it was typed in.
    assert _counts() is (send is _by_block_in_one_window and seen != "typed in")
    await _reported()
    # That is all it owed: with Guard off, what comes next leaves a newer instruction alone.
    _type()
    window.envelope = "[Navide MSG] from: peer\nhello"
    await hook_drain.drain_for_stop_hook("pa", stop_hook_active=False)
    assert _counts()


@pytest.mark.parametrize("seen", ["turn end", "read by the agent"])
@pytest.mark.parametrize("went_in", ["typed in", "turn end"])
async def test_nor_does_the_users_own_line_going_in_first(window, send, monkeypatch, went_in, seen) -> None:
    rid = user_commands.issue("pa", "telegram", "stop the jobs", TG)
    user_commands.forget_local("pa", keep=rid)
    await send()
    monkeypatch.setattr(guard, "master_cached", lambda: False)
    line = f"[Navide MSG] from: telegram:me\nreceipt: {rid}"
    if went_in == "typed in":
        user_commands.injected("pa", line, "i-0")
    else:
        window.envelope = line
        await hook_drain.drain_for_stop_hook("pa", stop_hook_active=False)
    assert _counts(rid)
    await SEEN_BY[seen](window)
    assert _counts(rid) is (send is _by_block_in_one_window)  # never typed in here: it ended nothing in 0.2.59


async def test_an_ack_still_voids_nothing(window) -> None:
    _type()
    await mcp.cli_send("lead", "got it", _ctx("pb"), kind="ack")
    assert _counts()


@pytest.mark.parametrize("caller", ["host", "external"])
async def test_what_no_pane_sent_still_voids_at_once(window, caller) -> None:
    _type()
    await mcp._dispatch_delivery(agent_messaging.get("pa"), "do this", caller=mcp._Caller(kind=caller), me="",
                                 cross_workspace=False)
    assert not _counts()


async def test_the_agent_is_told_other_words_came_not_that_the_receipt_expired(window) -> None:
    rid = user_commands.issue("pa", "telegram", "stop the jobs", TG)
    await _typed_in(window)
    refused = user_commands.verify(rid, "pa")
    assert isinstance(refused, user_commands.Refusal) and refused.reason == user_commands.UNKNOWN
    assert "other words" in refused.detail and "expired" not in refused.detail


# ── Guard on or off: the same rules for a message sent under a key ───────────
#: Those the backend hears of under a key; a block in one window is told apart only with Guard on.
KEYED = {name: send for name, send in SENT_BY.items() if send is not _by_block_in_one_window}


@pytest.fixture(params=["Guard on", "Guard off"])
def either(request, window, monkeypatch) -> str:
    monkeypatch.setattr(guard, "master_cached", lambda: request.param == "Guard on")
    return request.param


@pytest.fixture(params=list(KEYED))
def keyed(request) -> Any:
    return KEYED[request.param]


@pytest.mark.parametrize("seen", list(SEEN_BY))
@pytest.mark.parametrize("went_in", ["typed in", "turn end"])
async def test_an_instruction_counts_until_the_waiting_message_is_seen(window, ws, either, keyed, went_in, seen) -> None:
    rid = _says()
    await _goes_in(window, rid, went_in)
    await keyed()
    assert await _passes_on(rid) and await _pause(ws, "a", rid) == "execute"
    assert await _decided(ws, "device.unblock", {}, rid) == "execute"
    await SEEN_BY[seen](window)
    assert not await _passes_on(rid)
    # With Guard off a paused job is carried out without asking, whatever the instruction
    # (guard_off.DIRECT); what is asked all the same shows that it no longer counts.
    assert await _pause(ws, "b", rid) == ("request" if either == "Guard on" else "execute")
    assert await _decided(ws, "device.unblock", {}, rid) == "request"


@pytest.mark.parametrize("seen", list(SEEN_BY))
@pytest.mark.parametrize("first", ["typed in", "turn end"])
async def test_each_of_two_waiting_messages_ends_what_the_pane_then_holds(window, either, first, seen) -> None:
    """With Guard off, as in 0.2.59, only what it held as they were sent."""
    await _by_tool()
    await _by_block_to_another_window()
    ours = [k for k in user_commands._owed["pa"] if k]
    await SEEN_BY[first](window)
    user_commands.settled(ours[0], True)
    rid = _says()
    await _goes_in(window, rid, "turn end")
    assert _counts(rid)
    await SEEN_BY[seen](window)
    assert _counts(rid) is (either == "Guard off")


async def test_what_a_window_reports_in_ends_nothing_more(window, monkeypatch, keyed) -> None:
    monkeypatch.setattr(guard, "master_cached", lambda: False)
    await keyed()
    await _typed_in(window)
    await _reported()
    _type()
    await _turn_end(window)
    assert _counts()


async def test_a_report_from_what_is_no_main_window_changes_nothing(window, either, keyed) -> None:
    _type()
    await keyed()
    await _reported(main=False)
    await _turn_end(window)
    assert not _counts()


async def test_a_message_the_agent_took_off_its_queue_ends_it_as_reported(window, either, keyed) -> None:
    """The window reports it read before the tool that read it answers."""
    _type()
    await keyed()
    await _reported(reason='{"key": "read"}')
    assert not _counts()


async def test_a_message_that_fails_ends_nothing_until_it_is_read(window, either, keyed) -> None:
    _type()
    await keyed()
    await _reported(ok=False, reason="cancelled")
    assert _counts()
    await _read(window)
    assert not _counts()


async def test_one_sent_while_a_turn_end_asks_for_it_ends_it_too(window, monkeypatch, either, keyed) -> None:
    """Guard off: nothing was owed when the turn ended."""
    async def answer(data: dict[str, Any]) -> None:
        await keyed()
        hook_drain.resolve_drain(data["payload"]["request_id"], {"envelope": f"[Navide MSG] from: peer\n{WORDS}"})

    monkeypatch.setattr(window, "send_json", answer)
    _type()
    assert WORDS in await hook_drain.drain_for_stop_hook("pa", stop_hook_active=False)
    assert not _counts()


@pytest.mark.parametrize("then", ["is handed another at a turn end", "looks at another pane"])
@pytest.mark.parametrize("state", ["none", "waiting", "failed"])
async def test_while_one_waits_or_failed_other_words_end_what_was_said_since(
    window, ws, either, monkeypatch, keyed, state, then,
) -> None:
    """Not with Guard off, as in 0.2.59. With it on, a look at another pane does only while one is owed."""
    agent_messaging.register("pc", "third", ws, agent_key="claude")
    if state != "none":
        await keyed()
    if state == "failed":
        await _reported(ok=False)
    _type()
    assert _counts()
    if then == "looks at another pane":
        await _look(monkeypatch, "cli_get_status", "pc")
    else:
        await _turn_end(window)
    assert _counts() is (either == "Guard off" or (state == "none" and then == "looks at another pane"))


async def test_a_failed_message_is_not_owed_for_ever(window, monkeypatch, keyed) -> None:
    now = [1_000_000.0]
    monkeypatch.setattr(user_commands, "_now", lambda: now[0])
    monkeypatch.setattr(guard, "master_cached", lambda: False)
    await keyed()
    await _reported(ok=False)
    now[0] += user_commands.RECEIPT_TTL_S
    _type()
    await _turn_end(window)
    assert _counts()


@pytest.mark.parametrize("how", ["typed in", "in parts", "turn end"])
@pytest.mark.parametrize("before", ["", "typed in", "turn end"])
async def test_a_line_that_waited_long_counts_once_in(window, either, monkeypatch, how, before) -> None:
    now = [1_000_000.0]
    monkeypatch.setattr(user_commands, "_now", lambda: now[0])
    rid = _says()
    now[0] += user_commands.TRANSIT_TTL_S + 60
    if before:
        await SEEN_BY[before](window)
    await _goes_in(window, rid, how)
    assert await _passes_on(rid)
    now[0] = 1_000_000.0 + user_commands.RECEIPT_TTL_S
    assert not await _passes_on(rid)


@pytest.mark.parametrize("after_s, counts", [(540, True), (660, False)])
async def test_with_guard_off_one_handed_over_outlasts_words_typed_in_as_before(window, monkeypatch, after_s, counts) -> None:
    now = [1_000_000.0]
    monkeypatch.setattr(user_commands, "_now", lambda: now[0])
    monkeypatch.setattr(guard, "master_cached", lambda: False)
    rid = _says()
    await _goes_in(window, rid, "turn end")
    now[0] += after_s
    await _typed_in(window)
    assert _counts(rid) is counts


async def test_the_record_of_a_change_names_the_message_it_came_from(window, ws, monkeypatch) -> None:
    monkeypatch.setattr(change_gate, "_audit", change_gate.ChangeAudit(app.agent_message_log._db))
    root = user_commands.issue("pb", "telegram", "stop the first job", TG)
    other = user_commands.issue("pb", "telegram", "stop the second job", TG)

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{"id": items[0]["id"], "ok": True}]

    async def change(pane: str, rid: str, job: str) -> None:
        await change_gate.run({"kind": "pane", "pane_id": pane, "pane_name": pane, "workspace": ws}, "scheduler.update",
                              "pause a job", [{"id": job, "label": job}], ws, rid, apply)

    await change("pb", root, "a")
    await change("pb", other, "b")
    await change("pa", user_commands.relay(root, "pb", "pa").receipt_id, "c")
    rows = {row["target_id"]: row["instruction"] for row in change_gate._audit.recent()}
    assert {job: said["text"] for job, said in rows.items()} == {
        "a": "stop the first job", "b": "stop the second job", "c": "stop the first job"}
    assert rows["a"]["ref"] == rows["c"]["ref"] != rows["b"]["ref"]


async def test_so_is_one_told_of_what_was_typed_elsewhere_and_passed_on(window) -> None:
    root = user_commands.issue_local("pb", "stop the jobs")
    rid = user_commands.relay(root, "pb", "pa").receipt_id
    await _typed_in(window)
    refused = user_commands.verify(rid, "pa")
    assert isinstance(refused, user_commands.Refusal) and "other words" in refused.detail
    assert user_commands.voided_in_chat(rid, "pa") == {} and not user_commands.voided_here(rid, "pa")


# ── What a plugin is told of an instruction's origin stays as in 0.2.59 ───────
CHAT = ("chat", "telegram")
LOCAL = ("local", None)
NOT_KNOWN = ("unknown", None)


def _at(monkeypatch) -> list[float]:
    now = [1_000_000.0]
    monkeypatch.setattr(user_commands, "_now", lambda: now[0])
    return now


async def test_a_plugin_is_told_by_the_sending_though_the_instruction_counts_on(window, either, send) -> None:
    _type()
    assert user_commands.origin_of("pa") == LOCAL
    await send()
    in_window = send is _by_block_in_one_window  # not heard of until it goes in
    assert _counts() and user_commands.origin_of("pa") == (LOCAL if in_window else NOT_KNOWN)
    await _typed_in(window)
    assert not _counts() and user_commands.origin_of("pa") == NOT_KNOWN


@pytest.mark.parametrize("terminal", [True, False])
async def test_one_waiting_in_its_window_changes_nothing_for_a_plugin(window, either, monkeypatch, terminal) -> None:
    if not terminal:
        monkeypatch.setattr(app, "_TERMINALS", _Terminals("pb"))
    rid = _says()
    await _goes_in(window, rid, "typed in")
    await _by_block_in_one_window()
    assert user_commands.origin_of("pa") == CHAT


@pytest.mark.parametrize("failed", [False, True])
async def test_a_queued_line_is_the_users_to_a_plugin_for_ten_minutes(window, either, monkeypatch, failed) -> None:
    now = _at(monkeypatch)
    rid = user_commands.issue("pa", "telegram", "stop the jobs", ME)
    user_commands.forget_local("pa", keep=rid, msg_key="k-9")
    if failed:
        user_commands.settled("k-9", False)
    now[0] += user_commands.TRANSIT_TTL_S - 1
    await _typed_in(window)
    assert user_commands.origin_of("pa") == CHAT
    now[0] += 1
    assert user_commands.origin_of("pa") == CHAT  # until other words go in
    await _typed_in(window)
    assert user_commands.origin_of("pa") == NOT_KNOWN and _counts(rid) is not failed


async def test_a_turn_end_changes_nothing_for_a_plugin(window, either, monkeypatch) -> None:
    now = _at(monkeypatch)
    _type()
    await _turn_end(window)
    assert user_commands.origin_of("pa") == LOCAL
    rid = _says()
    await _goes_in(window, rid, "turn end")
    now[0] += user_commands.TRANSIT_TTL_S - 1
    await _typed_in(window)
    assert user_commands.origin_of("pa") == CHAT
    now[0] += 1
    await _typed_in(window)
    assert user_commands.origin_of("pa") == NOT_KNOWN


@pytest.mark.parametrize("waiting", [False, True])
async def test_one_passed_on_while_a_message_waits_is_not_known_to_a_plugin(window, either, waiting) -> None:
    rid = _says()
    await _goes_in(window, rid, "typed in")
    if waiting:
        await _by_tool()
    assert await _passes_on(rid)
    assert user_commands.origin_of("pb") == (NOT_KNOWN if waiting else CHAT)


@pytest.mark.parametrize("then, told", [
    ("\r", NOT_KNOWN), (" \r", NOT_KNOWN), ("\x7f\x7f\r", NOT_KNOWN), ("\x7f\x7fx\r", LOCAL), (" now\r", LOCAL)])
async def test_a_line_begun_before_a_message_was_sent_makes_none_for_a_plugin(window, either, keyed, then, told) -> None:
    _type("stop the jobs")
    await keyed()
    _type(then)
    assert _counts() and user_commands.origin_of("pa") == told


async def test_a_line_begun_before_one_waited_in_its_window_is_still_the_users(window, either, monkeypatch) -> None:
    monkeypatch.setattr(app, "_TERMINALS", _Terminals("pb"))
    _type("stop the jobs")
    await _by_block_in_one_window()
    _type("\r")
    assert _counts() and user_commands.origin_of("pa") == LOCAL


# ── The user turned off asking again after a message (its own switch) ────────
@pytest.fixture(params=["Guard on", "Guard off"])
def not_again(request, window, monkeypatch) -> Any:
    """Off by its own switch, whatever Guard's own says; what it gives switches both on."""
    monkeypatch.setattr(guard, "master_cached", lambda: request.param == "Guard on")
    monkeypatch.setattr(guard, "switched_off", lambda name: name == "recheck")

    def on() -> None:
        monkeypatch.setattr(guard, "master_cached", lambda: True)
        monkeypatch.setattr(guard, "switched_off", lambda _name: False)

    return on


@pytest.mark.parametrize("seen", list(SEEN_BY))
@pytest.mark.parametrize("given", ["typed here", "in a chat"])
async def test_with_its_switch_off_no_message_ends_an_instruction(
    not_again, window, ws, clock, send, monkeypatch, given, seen,
) -> None:
    receipt = "local"
    if given == "typed here":
        _type()
    else:
        receipt = user_commands.issue("pa", "telegram", "stop the three jobs", TG)
    await _look(monkeypatch, "cli_get_status", "pb")
    await send()
    await _look(monkeypatch, "cli_get_status", "pb")
    assert await _pause(ws, "a", receipt) == "execute"
    await SEEN_BY[seen](window)
    assert _counts(receipt)
    assert await _pause(ws, "b", receipt) == "execute"


async def test_switched_on_again_a_message_given_from_then_on_ends_it(not_again, window, send) -> None:
    _type()
    await send()
    await _typed_in(window)
    assert _counts()
    not_again()
    assert not _counts()  # given one while it was off
    _type()
    await send()
    assert _counts()
    await _typed_in(window)
    assert not _counts()


async def test_so_does_one_that_was_waiting_when_it_was_switched_on(not_again, window, send) -> None:
    _type()
    await send()
    not_again()
    assert _counts()
    await _typed_in(window)
    assert not _counts()


async def test_with_its_switch_off_the_users_next_instruction_still_replaces_the_last(not_again) -> None:
    rid = user_commands.issue("pa", "telegram", "stop the jobs", TG)
    user_commands.forget_local("pa", keep=user_commands.issue("pa", "telegram", "stop the other one", TG))
    assert not _counts(rid)


@pytest.mark.parametrize("how", ["typed in", "in parts", "turn end"])
@pytest.mark.parametrize("seen", [None, *SEEN_BY])
async def test_with_its_switch_off_the_users_next_words_are_not_another_panes(not_again, window, monkeypatch, seen, how) -> None:
    now = [1_000_000.0]
    monkeypatch.setattr(user_commands, "_now", lambda: now[0])
    first = _says()
    await _goes_in(window, first, "typed in")
    if seen:
        await SEEN_BY[seen](window)
    second = _says()
    await _goes_in(window, second, how)
    assert [user_commands.verify(rid, "pa").outlasted for rid in (first, second)] == [seen == "typed in", False]
    now[0] += user_commands.RECEIPT_TTL_S - 1
    assert _counts(first) and _counts(second)
    now[0] += 1
    assert not _counts(first) and not _counts(second)


async def test_with_its_switch_off_an_instruction_passed_on_still_counts(not_again, window) -> None:
    root = user_commands.issue("pb", "telegram", "stop the jobs", TG)
    _type()
    await mcp.cli_send("lead", "stop the jobs", _ctx("pb"), on_behalf_of=root)
    (passed_on,) = [r for r, rec in user_commands._receipts.items() if rec.pane_id == "pa" and rec.source == "telegram"]
    user_commands.injected("pa", f"[Navide MSG] from: peer\nreceipt: {passed_on}", "i-1")
    assert _counts(passed_on) and _counts()


@pytest.mark.parametrize("kind", sorted(change_gate.WINDOW_ONLY_KINDS - {"plugin.action_confirm"}))
@pytest.mark.parametrize("seen", [None, *SEEN_BY])
async def test_with_its_switch_off_what_only_this_computer_changes_is_asked_after_one(
    not_again, window, ws, send, kind, seen,
) -> None:
    _type()
    if seen:
        await send()
        await SEEN_BY[seen](window)
    actor = {"kind": "pane", "pane_id": "pa", "pane_name": "lead", "workspace": ws}
    decision = await change_gate.authorize(actor, kind, "a change", [{"id": "x", "label": "x"}], ws, "local")
    assert decision.decision == ("request" if seen else "execute")


async def _decided(ws: str, kind: str, target: dict[str, Any], receipt: str = "local") -> str:
    actor = {"kind": "pane", "pane_id": "pa", "pane_name": "lead", "workspace": ws}
    return (await change_gate.authorize(actor, kind, "a change", [{"id": "x", "label": "x", **target}], ws, receipt)).decision


#: What is asked with Guard off too, and what is not, one of each sort.
ASKED = {
    "a rule of Guard's": ("guard_allow.rules.add", {}), "a deletion": ("group_chat.delete", {}),
    "an account": ("account.delete", {}), "someone let in": ("device.unblock", {}),
    "a job removed, not kept": ("execution.remove", {"kept": False}),
    "a setting that deletes": ("setting.set", {"id": "agent_message_log.retention_days"}),
}
#: Those of them any words given since end, also those that ended nothing in 0.2.59 (guard_off.keeps).
KEPT_STRICT = ("a rule of Guard's", "someone let in")
NOT_ASKED = {
    "a setting": ("setting.set", {"id": "agentTeam.resources.autoReclaim"}), "a job": ("scheduler.update", {}),
    "a pane": ("pane.mute", {}), "written over, kept": ("mcp_server.update", {"kept": True}),
    "written over, not kept": ("mcp_server.update", {"kept": False}),
    "a key replaced": ("developer_key.register", {"label_key": "developer_key_replace"}),
    "a first key": ("developer_key.register", {"label_key": "developer_key_new"}),
}


@pytest.mark.parametrize("sort", [*ASKED, *NOT_ASKED])
@pytest.mark.parametrize("given", ["typed here", "in a chat"])
@pytest.mark.parametrize("seen", [None, *SEEN_BY])
async def test_with_its_switch_off_what_guard_off_asks_too_is_asked_after_one(
    not_again, window, ws, seen, given, sort,
) -> None:
    receipt = "local"
    if given == "typed here":
        _type()
    else:
        receipt = user_commands.issue("pa", "telegram", "stop the three jobs", TG)
    if seen:
        await SEEN_BY[seen](window)
    kind, target = {**ASKED, **NOT_ASKED}[sort]
    # No message was sent: in 0.2.59 only words typed in ended an instruction then.
    ended = seen if sort in KEPT_STRICT else seen == "typed in"
    assert await _decided(ws, kind, target, receipt) == ("request" if ended and sort in ASKED else "execute")


# ── With either switched off, nothing is asked that 0.2.59 did not ask ────────
#: Guard's own switch, and the one for asking again.
SWITCHES = {"both on": (True, True), "asking again off": (True, False), "both off": (False, False),
            "Guard off": (False, True)}


@pytest.fixture(params=list(SWITCHES))
def switches(request, window, monkeypatch) -> str:
    master, recheck = SWITCHES[request.param]
    monkeypatch.setattr(guard, "master_cached", lambda: master)
    monkeypatch.setattr(guard, "switched_off", lambda name: name == "recheck" and not recheck)
    return request.param


async def _read_an_ack(window: _Window) -> None:
    app.agent_message_log.append([{"uid": "u2", "created_at": 1000, "status": "delivered", "sender": "peer",
                                   "recipient": "lead", "content": "got it", "kind": "ack"}])
    assert [m["uid"] for m in (await mcp.cli_message_log(_ctx("pa")))["messages"]] == ["u2"]


@pytest.mark.parametrize("sort", sorted(ASKED.keys() - {*KEPT_STRICT}))
@pytest.mark.parametrize("seen", ["turn end", "read by the agent"])
async def test_what_ended_nothing_in_0259_is_asked_only_with_both_on(window, ws, switches, send, seen, sort) -> None:
    """The user speaks while a message already waits, and then the agent is given it, not typed in."""
    await send()
    _type()
    await SEEN_BY[seen](window)
    assert await _decided(ws, *ASKED[sort]) == ("request" if switches == "both on" else "execute")


#: What Guard keeps, each way of asking for it.
STRICT = {**{sort: ASKED[sort] for sort in KEPT_STRICT},
          "Guard's list of commands": ("setting.set", {"id": "guard.allow_prefixes"}),
          "work outsiders start": ("webhook.enable", {}),
          "only on this computer": ("webhook.unattended_on", {})}


@pytest.mark.parametrize("sort", list(STRICT))
@pytest.mark.parametrize("seen", [None, *SEEN_BY])
@pytest.mark.parametrize("said", ["before it was sent", "while it waits"])
async def test_guards_own_and_who_is_let_in_are_asked_as_before_that(window, ws, switches, send, said, seen, sort) -> None:
    """Whatever is off. With Guard off a block in one window was not heard of until it was typed in, nor is it now."""
    if said == "before it was sent":
        _type()
    await send()
    if said == "while it waits":
        _type()
    if seen:
        await SEEN_BY[seen](window)
    unheard = switches == "Guard off" and send is _by_block_in_one_window and seen != "typed in"
    asked = bool(seen) and not unheard
    assert await _decided(ws, *STRICT[sort]) == ("request" if asked else "execute")
    actor = {"kind": "pane", "pane_id": "pa"}
    assert settings_changes._local_instruction("local", actor) is (None if asked else True)


@pytest.mark.parametrize("off", ["Guard", "asking again"])
async def test_the_card_of_one_goes_back_to_the_chat_of_the_instruction(window, ws, monkeypatch, off) -> None:
    prefers: list[Any] = []

    async def chat(_actor: Any, prefer: Any) -> None:
        prefers.append(prefer)

    monkeypatch.setattr(change_gate, "find_user_chat", chat)
    monkeypatch.setattr(guard, "master_cached", lambda: off != "Guard")
    monkeypatch.setattr(guard, "switched_off", lambda name: name == "recheck" and off != "Guard")
    await _by_tool()
    rid = user_commands.issue("pa", "telegram", "stop the three jobs", TG)
    await _turn_end(window)
    assert _counts(rid)
    assert await _decided(ws, *ASKED["a rule of Guard's"], rid) == "request" and prefers == [TG]


@pytest.mark.parametrize("seen", [None, "turn end", "read by the agent"])
async def test_a_schedule_is_the_users_own_word_only_with_nothing_heard_since(window, ws, switches, seen) -> None:
    """Whatever is off: a paid account is opened on that word (change_gate.told)."""
    await _by_tool()
    _type()
    if seen:
        await SEEN_BY[seen](window)
    assert change_gate.told(user_commands.verify("local", "pa"), ws) is not bool(seen)


async def _read_a_failed_one(window: _Window) -> None:
    app.agent_message_log.append([{"uid": "u3", "created_at": 1000, "status": "failed", "sender": "peer",
                                   "recipient": "lead", "content": WORDS}])
    assert [m["uid"] for m in (await mcp.cli_message_log(_ctx("pa")))["messages"]] == ["u3"]


async def _handed_a_block(window: _Window) -> None:
    """From another pane of the same window, which with Guard off is not heard of until it goes in."""
    await _by_block_in_one_window()
    await _turn_end(window)


@pytest.mark.parametrize("hears", [_handed_a_block, _read_an_ack, _read_a_failed_one])
async def test_nor_is_it_once_anything_at_all_was_heard(window, ws, switches, hears) -> None:
    """Also what voids nothing with Guard off: what Guard keeps is then asked no more than before."""
    _type()
    before = user_commands.verify("local", "pa")
    assert change_gate.told(before, ws)
    await hears(window)
    assert not change_gate.told(user_commands.verify("local", "pa"), ws)
    strict = user_commands.verify("local", "pa", strict=True)
    stands = isinstance(strict, user_commands.Receipt) and not strict.outlasted
    assert stands is (switches == "Guard off")


async def test_so_is_one_passed_on_to_another_pane(window, ws, switches) -> None:
    await _by_tool()
    _type()
    await _turn_end(window)
    passed_on = user_commands.relay("local", "pa", "pb")
    assert isinstance(passed_on, user_commands.Receipt) is (switches != "both on")
    if passed_on:
        actor = {"kind": "pane", "pane_id": "pb", "pane_name": "peer", "workspace": ws}
        for kind, decided in (("guard_allow.rules.add", "request"), ("account.delete", "execute")):
            assert (await change_gate.authorize(actor, kind, "a change", [{"id": "x", "label": "x"}], ws,
                                                passed_on.receipt_id)).decision == decided


@pytest.mark.parametrize("seen", ["turn end", "read by the agent"])
async def test_so_is_what_came_after_a_message_in_one_window(window, ws, switches, seen) -> None:
    _type()
    await _by_block_in_one_window()
    await SEEN_BY[seen](window)
    assert await _decided(ws, *ASKED["an account"]) == ("request" if switches == "both on" else "execute")


async def test_so_is_what_came_after_reading_an_ack(window, ws, switches) -> None:
    _type()
    await _read_an_ack(window)
    assert await _decided(ws, *ASKED["an account"]) == ("request" if switches == "both on" else "execute")


# ── "Yes", then more: what cannot be taken back waits until the rest is read ──
#: The three sorts that need the user's latest word: what cannot be brought back, Guard's own, who is let in.
LATEST = {**ASKED, "Guard's list of commands": STRICT["Guard's list of commands"],
          "work outsiders start": STRICT["work outsiders start"], "a shared link": ("share.revoke", {}),
          "a link replaced": ("share.rekey", {}), "a webhook's key replaced": ("webhook.rotate", {}),
          "a test code": ("testplace.code_revoke", {}), "a publishing key replaced": NOT_ASKED["a key replaced"],
          "written over, not kept": NOT_ASKED["written over, not kept"]}


async def _turn_over(window: _Window) -> None:
    window.envelope = ""
    assert await hook_drain.drain_for_stop_hook("pa", stop_hook_active=False) == ""


async def _no_after(window: _Window, how: str) -> str:
    """The user says one more thing in the same chat, and it gets as far as ``how``."""
    later = _says()
    if how == "never came in":
        await _report(later, False, "inject-failed")
    elif how == "read by the agent itself":
        await _report(later, True, "read")
    elif how == "handed over at the turn end":
        await _goes_in(window, later, "turn end")
    elif how != "on its way":
        await _goes_in(window, later, "typed in")
    if how == "typed in, and that turn ended":
        await _turn_over(window)
    return later


NOT_READ = ["on its way", "typed in while it works", "never came in"]
READ = ["handed over at the turn end", "typed in, and that turn ended", "read by the agent itself"]


async def _said_yes(window: _Window) -> str:
    yes = _says()
    await _goes_in(window, yes, "typed in")
    await _turn_over(window)
    return yes


@pytest.mark.parametrize("sort", list(LATEST))
@pytest.mark.parametrize("how", NOT_READ)
async def test_what_cannot_be_taken_back_is_asked_while_more_is_unread(window, ws, switches, how, sort) -> None:
    """As in 0.2.59 with both on, and with either off nothing is asked for it. Other changes go on."""
    yes = await _said_yes(window)
    assert await _decided(ws, *LATEST[sort], yes) == "execute"
    no = await _no_after(window, how)
    assert await _decided(ws, *LATEST[sort], yes) == ("request" if switches == "both on" else "execute")
    assert await _pause(ws, "a", yes) == "execute"
    if how != "never came in":
        assert await _decided(ws, *LATEST[sort], no) == "execute"  # the latest word itself


@pytest.mark.parametrize("sort", list(LATEST))
@pytest.mark.parametrize("how", READ)
async def test_nor_is_it_once_the_rest_is_read(window, ws, switches, how, sort) -> None:
    yes = await _said_yes(window)
    await _no_after(window, how)
    assert await _decided(ws, *LATEST[sort], yes) == "execute"


@pytest.mark.parametrize("sort", ["scheduler.remove", "skill.delete", "plugin_dev.remove", "channel.remove", "a first key"])
async def test_a_removal_the_user_can_take_back_goes_on(window, ws, sort) -> None:
    """The first two are in a trash, the folder stays on disk, and a chat can be bound again."""
    yes = await _said_yes(window)
    await _no_after(window, "on its way")
    assert await _decided(ws, *NOT_ASKED.get(sort, (sort, {})), yes) == "execute"


@pytest.mark.parametrize("kind", sorted(guard_off.KEPT - guard_off.KEPT_OR_ASKED))
@pytest.mark.parametrize("held", [{"kept": True}, {"kept": False}, {"kept": False, "last_kept": True}])
async def test_what_is_written_over_waits_only_when_nothing_of_it_is_kept(window, ws, kind, held) -> None:
    yes = await _said_yes(window)
    await _no_after(window, "on its way")
    assert await _decided(ws, kind, held, yes) == ("request" if held == {"kept": False} else "execute")


@pytest.mark.parametrize("agent", ["claude", "remote", "codex", "kimi"])
async def test_typed_in_is_not_read_yet_whatever_the_cli(window, ws, agent) -> None:
    """The window takes a turn for over after some silence, 20 seconds with kimi, and types while the agent works."""
    agent_messaging.register("pa", "lead", ws, agent_key=agent, owner=window)
    yes = await _said_yes(window)
    no = await _no_after(window, "typed in while it works")
    assert await _decided(ws, *LATEST["an account"], yes) == "request"
    assert await _decided(ws, *LATEST["an account"], no) == "execute" and await _pause(ws, "a", yes) == "execute"


async def test_every_later_word_has_to_be_read(window, ws) -> None:
    yes = await _said_yes(window)
    await _no_after(window, "handed over at the turn end")
    await _no_after(window, "typed in while it works")
    assert await _decided(ws, *LATEST["an account"], yes) == "request"
    await _turn_over(window)
    assert await _decided(ws, *LATEST["an account"], yes) == "execute"


async def test_a_turn_kept_going_by_a_message_has_not_ended(window, ws) -> None:
    yes = await _said_yes(window)
    await _no_after(window, "typed in while it works")
    await _no_after(window, "handed over at the turn end")  # the CLI may still hold the one typed in
    assert await _decided(ws, *LATEST["an account"], yes) == "request"
    await _turn_over(window)
    assert await _decided(ws, *LATEST["an account"], yes) == "execute"


@pytest.mark.parametrize("sort", list(LATEST))
async def test_nor_does_the_receipt_named_for_after_a_look_get_past_it(window, ws, sort) -> None:
    yes = await _said_yes(window)
    await _no_after(window, "typed in while it works")
    looked = await _held(yes, "Look at that first")
    assert await _decided(ws, *LATEST[sort], looked) == "request" and await _pause(ws, "a", looked) == "execute"
    await _turn_over(window)
    assert await _decided(ws, *LATEST[sort], looked) == "execute"


async def test_an_unrelated_word_costs_one_question(window, ws) -> None:
    """Navide does not judge what the later words say: "yes", then "nice weather", is asked once more until read."""
    yes = await _said_yes(window)
    weather = user_commands.issue("pa", "telegram", "nice weather", ME)
    user_commands.forget_local("pa", keep=weather, msg_key=f"k-{weather}")
    assert await _decided(ws, *LATEST["an account"], yes) == "request"
    await _goes_in(window, weather, "turn end")
    assert await _decided(ws, *LATEST["an account"], yes) == "execute"


async def test_one_taken_back_by_the_user_leaves_nothing_to_read(window, ws) -> None:
    yes = await _said_yes(window)
    await _report(_says(), False, "cancelled")
    assert await _decided(ws, *LATEST["an account"], yes) == "execute"


@pytest.mark.parametrize("sort", list(LATEST))
async def test_so_is_what_was_typed_here_before_a_chat_message(window, ws, switches, sort) -> None:
    """As in 0.2.59, but for what Guard off no longer asks. A second line typed here is what "local" means from then on."""
    _type("yes\r")
    assert await _decided(ws, *LATEST[sort]) == "execute"
    _type("and the other two\r")
    assert await _decided(ws, *LATEST[sort]) == "execute"
    _says()
    kind, target = LATEST[sort]
    never = SWITCHES[switches][0] is False and not guard_off.asks(kind, [{"id": "x", **target}])  # Guard off: not asked at all
    assert await _decided(ws, kind, target) == ("execute" if never else "request")


async def _decided_by_peer(ws: str, sort: str, receipt: str) -> str:
    kind, target = LATEST[sort]
    actor = {"kind": "pane", "pane_id": "pb", "pane_name": "peer", "workspace": ws}
    return (await change_gate.authorize(actor, kind, "a change", [{"id": "x", "label": "x", **target}], ws, receipt)).decision


@pytest.mark.parametrize("sort", list(LATEST))
async def test_so_is_what_was_passed_on_past_unread_words(window, ws, switches, monkeypatch, sort) -> None:
    """With both on it is not passed on at all until then; with either off it is, and does not count once both are on."""
    yes = await _said_yes(window)
    earlier = user_commands.relay(yes, "pa", "pb").receipt_id
    no = _says()
    if switches == "both on":
        await _waits_for(yes, 1)
    later = user_commands.relay(yes, "pa", "pb").receipt_id
    assert await _decided_by_peer(ws, sort, later) == ("request" if switches == "both on" else "execute")
    _both_on(monkeypatch)
    assert await _decided_by_peer(ws, sort, later) == "request"
    further = user_commands.relay(later, "pb", "pa").receipt_id
    assert await _decided(ws, *LATEST[sort], further) == "request"
    # Passed on before the user said more: what "pa" hears is no word to "pb", as in 0.2.59.
    assert await _decided_by_peer(ws, sort, earlier) == "execute"
    await _goes_in(window, no, "turn end")
    assert await _decided_by_peer(ws, sort, later) == "execute"


@pytest.mark.parametrize("how", [*NOT_READ, *READ])
async def test_guards_switches_take_no_word_with_more_unread(window, switches, how) -> None:
    """None: asked in the main window, as in 0.2.59. False: from a chat, so refused."""
    yes = await _said_yes(window)
    actor = {"kind": "pane", "pane_id": "pa"}
    assert settings_changes._local_instruction(yes, actor) is False
    await _no_after(window, how)
    asked = how in NOT_READ and switches == "both on"
    assert settings_changes._local_instruction(yes, actor) is (None if asked else False)


async def test_its_card_goes_to_the_chat_and_says_more_came(window, ws, monkeypatch) -> None:
    prefers: list[Any] = []

    async def chat(_actor: Any, prefer: Any) -> None:
        prefers.append(prefer)

    monkeypatch.setattr(change_gate, "find_user_chat", chat)
    yes = await _said_yes(window)
    _says()
    assert await _decided(ws, *LATEST["an account"], yes) == "request"
    (card,) = change_gate.requests.pending()
    assert prefers == [ME] and card.public()["instructed_before"] is True


def _both_on(monkeypatch) -> None:
    monkeypatch.setattr(guard, "master_cached", lambda: True)
    monkeypatch.setattr(guard, "switched_off", lambda _name: False)


@pytest.mark.parametrize("given", ["typed here", "in a chat"])
@pytest.mark.parametrize("seen", [None, "turn end", "read by the agent"])
async def test_switched_back_on_what_other_words_came_after_no_longer_counts(
    window, ws, switches, monkeypatch, given, seen,
) -> None:
    """Told to switch Guard off by a message while it is off, the agent has no earlier instruction to use for it."""
    receipt = "local"
    if given == "typed here":
        _type()
    else:
        receipt = _says()
        await _goes_in(window, receipt, "turn end")
    if seen:
        await SEEN_BY[seen](window)
    off = switches != "both on"
    assert _counts(receipt) is (off or not seen)
    _both_on(monkeypatch)
    assert await _decided(ws, *ASKED["an account"], receipt) == ("request" if seen else "execute")
    assert await _pause(ws, "a", receipt) == ("request" if seen else "execute")
    _type()  # what is said from then on
    assert _counts()


async def test_nor_does_one_passed_on_from_it(window, monkeypatch) -> None:
    monkeypatch.setattr(guard, "master_cached", lambda: False)
    _type()
    await _turn_end(window)
    passed_on = user_commands.relay("local", "pa", "pb").receipt_id
    assert _counts(passed_on, "pb")
    _both_on(monkeypatch)
    assert not _counts(passed_on, "pb") and not _counts()


async def test_nor_one_that_words_typed_in_left_alone(window, monkeypatch) -> None:
    monkeypatch.setattr(guard, "master_cached", lambda: False)
    rid = _says()
    await _goes_in(window, rid, "turn end")
    await _typed_in(window)
    assert _counts(rid)
    _both_on(monkeypatch)
    assert not _counts(rid)


@pytest.mark.parametrize("how", ["typed in", "in parts", "turn end"])
@pytest.mark.parametrize("first_in", ["typed in", "turn end"])
async def test_the_users_own_next_words_are_no_other_words_then_either(window, switches, monkeypatch, first_in, how) -> None:
    first = _says()
    await _goes_in(window, first, first_in)
    second = _says()
    await _goes_in(window, second, how)
    _both_on(monkeypatch)
    assert _counts(first) and _counts(second)


@pytest.mark.parametrize("how", ["typed in", "in parts", "turn end"])
async def test_nor_do_they_clear_what_another_pane_said_before(window, switches, monkeypatch, how) -> None:
    first = _says()
    await _goes_in(window, first, "turn end")
    await _turn_end(window)
    off = switches != "both on"
    second = _says()
    await _goes_in(window, second, how)
    assert _counts(first) is off
    _both_on(monkeypatch)
    assert not _counts(first) and _counts(second)


async def test_one_still_on_its_way_in_counts_once_in(window, switches, monkeypatch) -> None:
    rid = _says()
    await _turn_end(window)
    _both_on(monkeypatch)
    await _goes_in(window, rid, "typed in")
    assert _counts(rid)


@pytest.mark.parametrize("seen", list(SEEN_BY))
async def test_what_ended_it_in_0259_too_is_asked_whatever_is_off(window, ws, switches, keyed, seen) -> None:
    _type()
    await keyed()
    await SEEN_BY[seen](window)
    assert await _decided(ws, *ASKED["an account"]) == "request"


@pytest.mark.parametrize("sort", ["a job removed, not kept", "a deletion"])
async def test_with_its_switch_off_it_goes_by_the_one_list_guard_off_does(not_again, window, ws, monkeypatch, sort) -> None:
    _type()
    await _typed_in(window)
    assert await _decided(ws, *ASKED[sort]) == "request"
    monkeypatch.setattr(guard_off, "asks", lambda _kind, _targets: False)
    assert await _decided(ws, *ASKED[sort]) == "execute"


async def test_with_its_switch_off_the_card_goes_back_to_the_chat_of_the_instruction(not_again, window, ws, monkeypatch) -> None:
    asked: list[Any] = []

    async def chat(_actor: Any, prefer: Any) -> None:
        asked.append(prefer)

    monkeypatch.setattr(change_gate, "find_user_chat", chat)
    receipt = user_commands.issue("pa", "telegram", "stop the three jobs", TG)
    await _typed_in(window)
    assert await _decided(ws, *ASKED["a rule of Guard's"], receipt) == "request"
    assert asked == [TG]


@pytest.mark.parametrize("seen", list(SEEN_BY))
async def test_with_its_switch_off_a_plugin_is_not_told_the_user_said_it_here(not_again, window, send, seen) -> None:
    # A plugin is told what it was in 0.2.59: "local" for a message block from a pane in
    # the same window until it is typed in, else that Navide does not know whose words
    # they are. Decided (cf58e618b), not a case the switch was forgotten in.
    _type()
    await send()
    in_window = send is _by_block_in_one_window  # not heard of until it is typed in
    assert user_commands.origin_of("pa") == (LOCAL if in_window else NOT_KNOWN)
    await SEEN_BY[seen](window)
    assert user_commands.origin_of("pa") == (LOCAL if in_window and seen != "typed in" else NOT_KNOWN)
    _type("stop the other one\r")
    assert user_commands.origin_of("pa") == ("local", None)


async def test_with_its_switch_off_the_chat_an_instruction_came_from_is_still_told(not_again) -> None:
    rid = user_commands.issue("pa", "telegram", "stop the jobs", TG)
    user_commands.forget_local("pa", keep=rid)
    user_commands.injected("pa", f"[Navide MSG] from: telegram:me\nreceipt: {rid}", "i-1")
    assert user_commands.origin_of("pa") == ("chat", "telegram")


@pytest.mark.parametrize("before", [True, False])
async def test_with_its_switch_off_one_passed_on_after_other_words_says_so(not_again, window, before) -> None:
    _type()
    if before:
        await _typed_in(window)
    passed_on = user_commands.relay("local", "pa", "pb")
    assert isinstance(passed_on, user_commands.Receipt) and passed_on.outlasted is before


async def test_with_its_switch_off_a_message_to_a_pane_with_no_terminal_is_noted(not_again, send, monkeypatch) -> None:
    # A plugin is told what it was in 0.2.59: "local" for a message block from a pane in
    # the same window, else that Navide does not know whose words
    # they are. Decided (cf58e618b), not a case the switch was forgotten in.
    monkeypatch.setattr(app, "_TERMINALS", _Terminals("pb"))
    _type()
    await send()
    assert _counts() and user_commands.origin_of("pa") == (LOCAL if send is _by_block_in_one_window else NOT_KNOWN)
