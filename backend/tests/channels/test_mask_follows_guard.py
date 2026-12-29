"""What goes to a chat is masked while Guard's master switch is on, and is as written while it is off.

"As written" is letter for letter but for what never went by the switch and stays:
1. a registered secret (Navide's own bot credentials);
2. an email address cut to its first letter and domain;
3. a share link, whole in a known direct chat only;
4. a sensitive Shipped Log item, told by its time and setting name;
5. what was masked when it was stored (a detected deploy command, a Navide group chat);
6. the values of an MCP server's settings on its card.
Every fake value is put together at run time."""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import hashlib
import logging
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from agent_team_backend import change_gate_text, channels, error_ledger, identity_notice
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import outbound, outgoing, quick_menu, redact, relay, secret_values, shipped_cmds
from agent_team_backend.channels import prompt_action as pa
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.telegram import TelegramAdapter
from agent_team_backend.channels.text import chunk_for
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime
from agent_team_backend.guard.store import GuardStore
from agent_team_backend.shipped_log import report as ship_report

from .test_manager import (  # noqa: F401 — fixtures
    Env, _awaiting, _prompt_message, _until, _until_relay_prompt, env, fast_timers)
from .test_media_adapters import TOKEN, Recorder as Transport, _send_file
from .test_outbound_retry import GROUP, Wall, _fail_next, wall  # noqa: F401 — a fixture
from .test_outgoing import Recorder, _calls, _key, _secret

R = secret_values.REDACTED
BODY = "Ab3xY7qLm2Zp9Wd4"


def _texts() -> list[str]:
    """One text for each rule, new and older."""
    pem = "PRIVATE " + "KEY-----"
    return [
        f"use {_secret()} now", f"use {_key()} now", f"git clone https://me:{BODY}@h.example/a.git",
        f"open https://h.example/cb#access_token={BODY}", f"https://me:{BODY[:8]}\n{BODY[8:]}@h.example/x",
        f"-----BEGIN {pem}\n{BODY}\n-----END {pem}", f'{{"password": "{BODY}"}}', f"x-api-key: {BODY}",
        f"https://h.example/?token={BODY}", "see /bot-docs/readme",
    ]


@pytest.fixture(autouse=True)
def guard(tmp_path: Path):
    store = GuardStore(Database(tmp_path / "guard.db"))
    store.master_enabled()  # held in memory, as channels.start leaves it
    runtime.set_store_for_test(store)
    yield store
    runtime.set_store_for_test(None)


#: Off by Guard's own switch, or by the masking's: the same either way.
BY_EITHER = pytest.mark.parametrize("by", ["Guard", "its own switch"])


def _switch(guard: GuardStore, by: str, on: bool) -> None:
    guard.set_enabled(on) if by == "Guard" else guard.set_switch("mask", on)


@pytest.fixture
def registered(monkeypatch) -> str:
    """A bot credential Navide holds."""
    value = "bot-" + BODY
    monkeypatch.setattr(redact._filter, "_secrets", {value})
    return value


# --- the switch ---------------------------------------------------------------------------

def test_it_goes_by_the_master_switch_alone(guard: GuardStore) -> None:
    assert secret_values.on()
    guard.set_commands_enabled(False)
    assert secret_values.on()
    guard.set_commands_enabled(True)
    guard.set_enabled(False)
    assert not secret_values.on()
    guard.set_enabled(True)
    assert secret_values.on()


@pytest.mark.parametrize("master", [True, False, None])
@pytest.mark.parametrize("own", [True, False, None])
def test_the_two_switches_together(guard: GuardStore, master: bool | None, own: bool | None) -> None:
    """None: not read yet, which counts as on."""
    guard.set_enabled(master is True)
    guard.set_switch("mask", own is True)
    guard._invalidate(**({"_enabled_cache": None} if master is None else {}),
                      **({"_switch_mask_cache": None} if own is None else {}))
    assert secret_values.on() is (master is not False and own is not False)


async def test_a_restart_keeps_the_masking_off_from_the_first_message_on(guard: GuardStore, tmp_path: Path) -> None:
    guard.set_switch("mask", False)
    runtime.set_store_for_test(GuardStore(Database(tmp_path / "guard.db")))
    runtime.read_switches()  # as the app does before it starts the chats (test_guard_switches)
    seen: list[bool] = []

    class Manager:
        async def start(self) -> None:
            seen.append(secret_values.on())

    await channels._start(Manager())  # type: ignore[arg-type]
    assert seen == [False]


def test_a_switch_not_read_counts_as_on(guard: GuardStore, tmp_path: Path, monkeypatch) -> None:
    guard.set_enabled(False)
    runtime.set_store_for_test(GuardStore(Database(tmp_path / "guard.db")))  # a restart: nothing read yet
    assert secret_values.on()
    runtime.set_store_for_test(None)
    assert secret_values.on()

    def broken() -> bool:
        raise OSError("disk")

    monkeypatch.setattr(runtime, "master_cached", broken)
    assert secret_values.on()


@pytest.mark.parametrize("fails", [False, True])
async def test_the_switch_is_read_before_the_first_message_goes_out(
        guard: GuardStore, tmp_path: Path, monkeypatch, fails: bool) -> None:
    guard.set_enabled(False)
    store = GuardStore(Database(tmp_path / "guard.db"))
    runtime.set_store_for_test(store)
    if fails:
        def broken() -> bool:
            raise OSError("disk")
        monkeypatch.setattr(store, "master_enabled", broken)
    seen: list[bool] = []

    class Manager:
        async def start(self) -> None:
            seen.append(secret_values.on())

    await channels._start(Manager())  # type: ignore[arg-type]
    assert seen == [fails]  # and an unreadable switch never keeps the chats from starting


async def test_starting_the_chats_reads_the_switch_first(guard: GuardStore, tmp_path: Path, monkeypatch) -> None:
    from agent_team_backend import agent_messaging, app

    guard.set_enabled(False)
    runtime.set_store_for_test(GuardStore(Database(tmp_path / "guard.db")))  # not read yet
    seen: list[bool] = []

    class Manager:
        def __init__(self, *args) -> None:
            self.on_pane_activity = self.on_hook_reply = lambda *a: None
            self.mirror = SimpleNamespace(on_local_prompt=None, on_registry=None, on_message_rows=None)

        async def start(self) -> None:
            seen.append(secret_values.on())

    for owner, name in ((app, "pane_activity_listeners"), (app, "hook_reply_listeners"), (app, "pane_prompt_listeners"),
                        (agent_messaging, "pane_listeners"), (agent_messaging, "message_row_listeners")):
        monkeypatch.setattr(owner, name, [])
    monkeypatch.setattr(app, "database", Database(tmp_path / "chats.db"))
    monkeypatch.setattr(channels, "ChannelManager", Manager)
    monkeypatch.setattr(channels, "_manager", None)
    monkeypatch.setattr(channels, "_start_task", None)
    await channels.start()
    await channels._start_task
    assert seen == [False]


# --- Guard off: as written ------------------------------------------------------------------

@BY_EITHER
@pytest.mark.parametrize("method", outgoing.SENDS)
async def test_off_every_way_out_is_as_written(guard: GuardStore, method: str, by: str) -> None:
    _switch(guard, by, False)
    for text in _texts():
        raw = Recorder()
        args, kwargs = _calls(text)[method]
        await getattr(outgoing.wrap(raw), method)(*args, **kwargs)
        assert raw.got == [(method, args, kwargs)], text


@BY_EITHER
def test_off_the_text_functions_give_back_what_they_got(guard: GuardStore, by: str) -> None:
    on = [redact.redact_outgoing(text) for text in _texts()]
    assert all(masked != text for masked, text in zip(on, _texts()))
    _switch(guard, by, False)
    for text in _texts():
        assert redact.redact_outgoing(text) == text
        assert outgoing.head(text, len(text)) == text and outgoing.head(text, 9) == text[:9]
        assert outgoing.file_name(text + ".pdf") == text + ".pdf"
        assert change_gate_text.scrub(text) == (text, 0)
        assert shipped_cmds.mask(text) == (redact.mask_emails(text))
    _switch(guard, by, True)
    assert [redact.redact_outgoing(text) for text in _texts()] == on


@BY_EITHER
def test_off_a_registered_bot_credential_is_still_masked(guard: GuardStore, registered: str, by: str) -> None:
    _switch(guard, by, False)
    assert redact.redact_outgoing(f"a {registered} b {_secret()}") == f"a {R} b {_secret()}"
    assert shipped_cmds.mask(f"a {registered} b") == f"a {R} b"


@BY_EITHER
def test_a_phones_text_goes_by_the_same_switches(guard: GuardStore, registered: str, by: str) -> None:
    from agent_team_backend import mobile_words

    text = f"deploy --token {BODY} as {registered}"
    assert BODY not in mobile_words.shown(text)
    _switch(guard, by, False)
    assert mobile_words.shown(text) == f"deploy --token {BODY} as {R}"
    assert BODY not in mobile_words.shown(text, always=True)  # for telling a masked name that comes back
    _switch(guard, by, True)
    assert BODY not in mobile_words.shown(text)


def test_off_a_bot_credential_where_a_phones_text_is_cut_leaves_no_part_of_it(guard: GuardStore, registered: str) -> None:
    from agent_team_backend import mobile_mask, mobile_words

    guard.set_enabled(False)
    for most in range(90, 90 + len(registered)):
        text = mobile_words.shown("a " * 44 + registered + " tail" * 20, most)
        assert BODY[:4] not in mobile_mask.cut_chars(text, most)


@BY_EITHER
def test_off_a_shipped_line_and_an_account_name_are_as_written(guard: GuardStore, by: str) -> None:
    line, name = f"run -k {_key()}", "acct-" + BODY * 2
    assert _key() not in ship_report.chat_text(line) and BODY not in identity_notice._chat_label(name)
    _switch(guard, by, False)
    assert ship_report.chat_text(line) == line
    assert identity_notice._chat_label(name) == name


async def test_off_the_sign_in_notice_names_the_account_to_the_chat_as_it_is(
        guard: GuardStore, monkeypatch) -> None:
    from agent_team_backend import app

    told: list[str] = []

    async def notify_identity(kind, status, *, label, **kw):
        told.append(label)

    async def broadcast(event) -> None:
        pass

    monkeypatch.setattr(app, "broadcast_main_windows", broadcast, raising=False)
    monkeypatch.setattr(channels, "get_manager", lambda: SimpleNamespace(notify_identity=notify_identity))
    account = "acct-" + BODY * 2
    identity_notice._reset_for_tests()
    try:
        for n, on in enumerate((True, False)):
            guard.set_enabled(on)
            assert await identity_notice.report("cli", f"claude:p-{n}", "needs-login", account) == "notify"
    finally:
        identity_notice._reset_for_tests()
    assert BODY not in told[0] and told[1] == account


async def test_off_a_plans_pdf_is_made_from_the_plan_as_it_is(
        env: Env, guard: GuardStore, monkeypatch, tmp_path: Path) -> None:
    made: list[bytes] = []
    names: list[str] = []

    async def send_file(loc, fh, filename, caption=None):
        names.append(filename)
        return ["f"]

    @contextlib.asynccontextmanager
    async def converted(data, root, host, timeout, preview=False):
        made.append(data)
        yield SimpleNamespace(path=out, size=out.stat().st_size, failure="", pages=1, preview=None)

    out = tmp_path / "out.pdf"
    out.write_bytes(b"%PDF-1.7")
    env.tg.send_file = send_file  # type: ignore[attr-defined]
    monkeypatch.setattr(mgr_mod.pdf, "converted", converted)
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "me", "direct", False, 1, "7")
    env.store.bind("pane-dm", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    html = "".join(f"<p>{text}</p>" for text in _texts()).encode()
    for on in (True, False):
        guard.set_enabled(on)
        await env.m.notify_plan_in_review("pane-dm", title="Beta", summary=f"use {_secret()}", html=html,
                                          stem=f"plan {_secret()}")
    assert _secret().encode() not in made[0] and made[1] == html
    assert names == ["plan redacted.pdf", f"plan {_secret()}.pdf"]
    first, second = (text for loc, text in env.tg.sent if loc.chat_id == "7")
    assert _secret() not in first and f"use {_secret()}" in second


async def test_off_a_prompts_card_shows_the_command_as_it_is(env: Env, guard: GuardStore) -> None:
    guard.set_enabled(False)
    command = f"deploy --password {_key()} && run-me 'a b'"
    env.fake.prompt = f"Allow Bash({command})?"
    await _awaiting(env)
    await _until_relay_prompt(env)
    assert command in _prompt_message(env)[1]


@pytest.mark.parametrize("on", [True, False])
async def test_a_chats_card_names_the_destination_by_the_switch(env: Env, guard: GuardStore, on: bool) -> None:
    guard.set_enabled(on)
    env.fake.agent = "codex"
    env.fake.options = ["Yes, proceed", "No"]
    env.fake.prompt = ("Would you like to run the following command?\n\n"
                       f"  $ curl https://me:{BODY[:8]}\n  {BODY[8:]}@h.example/x\n\n› 1. Yes, proceed (y)")
    await _awaiting(env)
    await _until_relay_prompt(env)
    [request] = env.m.relay._by_id.values()
    assert request.card["destination"] == (f"https://{R}" if on else f"https://me:{BODY[:8]}")


def test_an_address_a_line_break_cut_is_whole_only_for_a_chat_with_guard_off() -> None:
    dialog = ("Would you like to run the following command?\n\n"
              f"  $ curl https://me:{BODY[:8]}\n  {BODY[8:]}@h.example/x\n\n› 1. Yes, proceed (y)")
    assert pa.parse(dialog, "codex")["destination"] == f"https://{R}"
    assert pa.parse(dialog, "codex", masked=False)["destination"] == f"https://me:{BODY[:8]}"


async def test_statuss_last_output_goes_by_the_switch_as_it_stands(env: Env, guard: GuardStore) -> None:
    async def last() -> str:
        return next(line for line in await env.m.status_details("pane-1") if line.startswith("最後輸出："))

    text = f"use {_secret()} now"
    env.turn_complete("pane-1", text)
    # One turn, said once: what is shown follows the switch, not when the turn ended.
    for on in (True, False, True):
        guard.set_enabled(on)
        assert await last() == f"最後輸出：{text if not on else f'use {R} now'}"


async def test_statuss_last_output_from_a_stop_hook_goes_by_the_switch_too(env: Env, guard: GuardStore) -> None:
    text = f"use {_secret()} now"
    env.m._handle_hook_reply("pane-1", text, False)
    for on in (True, False):
        guard.set_enabled(on)
        lines = await env.m.status_details("pane-1")
        assert f"最後輸出：{text if not on else f'use {R} now'}" in lines


# --- what is not a chat's stays masked --------------------------------------------------------

async def test_off_the_log_is_still_masked(env: Env, guard: GuardStore, caplog) -> None:
    on = [redact.redact_outgoing(text) for text in _texts()]
    guard.set_enabled(False)
    assert [redact.redact_always(text) for text in _texts()] == on
    with caplog.at_level(logging.INFO):
        await env.m.notify_app_error("boom", f"failed: {_secret()}")
    assert "failed: " + R in caplog.text and _secret() not in caplog.text


@pytest.mark.parametrize("on", [True, False])
def test_a_chats_button_is_cut_by_the_switch_and_a_phones_never(guard: GuardStore, on: bool) -> None:
    row = f"Use https://me:{BODY * 3}@h.example/x"
    request = relay.RelayRequest("r1", "p1", "question", [row, "Other"], Location("telegram", "main", "1"))
    guard.set_enabled(on)
    as_before = f"1. {row}"[:40]
    assert relay.buttons_for(request)[0][0] == (f"1. Use https://me:{R}" if on else as_before)
    assert relay.buttons_for(request, masked=False)[0][0] == as_before


@pytest.mark.parametrize("on", [True, False])
async def test_the_computers_card_names_the_destination_as_the_dialog_has_it(
        guard: GuardStore, monkeypatch, on: bool) -> None:
    guard.set_enabled(on)
    dialog = "\n".join(["─" * 60, " Bash command", "", f"   curl https://me:{BODY[:8]}", f"   {BODY[8:]}@h.example/x", "",
                        " Do you want to proceed?", " ❯ 1. Yes", "   2. No, and tell Claude what to do differently (esc)"])

    async def awaiting(pane_id: str) -> dict:
        return {"options": ["Yes", "No, and tell Claude what to do differently (esc)"], "agent": "claude",
                "prompt": dialog, "command": dialog}

    monkeypatch.setattr(channels, "get_manager", lambda: None)
    monkeypatch.setattr(channels, "default_seams", lambda: SimpleNamespace(
        awaiting_info=awaiting, pane_workspace=lambda pane_id: "", pane_directory=lambda: []))
    card = await pa.pane_card("pane-1", "zh-TW")
    assert card is not None and card["destination"] == f"https://me:{BODY[:8]}"  # what 0.2.59 shows


@pytest.mark.parametrize("on", [True, False])
async def test_the_computers_card_is_all_as_0_2_59_shows_it(guard: GuardStore, monkeypatch, on: bool) -> None:
    guard.set_enabled(on)
    more = f"Yes, and use this one: {_secret()}"
    options = ["Yes", more, "No, and tell Claude what to do differently (esc)"]
    dialog = "\n".join(["─" * 60, " Bash command", "", f"   curl https://me:{BODY[:8]}", f"   {BODY[8:]}@h.example/x",
                        "   Fetch the page", "", " Do you want to proceed?", " ❯ 1. Yes", f"   2. {more}", f"   3. {options[2]}"])

    async def awaiting(pane_id: str) -> dict:
        return {"options": options, "agent": "claude", "prompt": dialog, "command": dialog}

    monkeypatch.setattr(channels, "get_manager", lambda: None)
    monkeypatch.setattr(channels, "default_seams", lambda: SimpleNamespace(
        awaiting_info=awaiting, pane_workspace=lambda pane_id: "",
        pane_directory=lambda: [{"pane_id": "pane-1", "name": "api"}]))
    command = f"curl https://me:{BODY[:8]}\n{BODY[8:]}@h.example/x\nFetch the page"
    # Every field, read off 0.2.59's own code for this dialog.
    assert await pa.pane_card("pane-1", "zh-TW") == {
        "action": "command", "allow_label": "允許執行（只這次）", "destination": f"https://me:{BODY[:8]}",
        "destructive": False, "dialog": f"Bash command\n\n{command}\n\nDo you want to proceed?",
        "lead": "api 想執行一個指令。", "more_options": [{"label": more[:40], "option": 2, "permanent": False}],
        "notes": [], "reason": "", "reject_label": "不要執行", "subject": command, "title": "允許 api 執行指令？",
        "warning": {"key": "", "text": "", "tone": ""}}


async def test_off_a_message_that_failed_is_kept_as_it_was_going_out(env: Env, guard: GuardStore, wall: Wall) -> None:
    guard.set_enabled(False)
    for text in _texts():
        _fail_next(env.tg)
        env.m.mirror.post(GROUP, text)
        await _until(lambda: env.store.outbound_count() == 1)
        [row] = env.store.due_outbound(float("inf"), 10)
        assert row["text"] == text
        env.store.drop_outbound(row["id"])
        _fail_next(env.tg)
        with pytest.raises(Exception):  # noqa: B017 — whatever the platform raised
            await env.m.mirror.send(GROUP, text, keep=60.0)
        [row] = env.store.due_outbound(float("inf"), 10)
        assert row["text"] == text
        env.store.drop_outbound(row["id"])


async def test_known_limit_kept_while_off_only_what_the_last_step_knows_is_masked(
        env: Env, guard: GuardStore, wall: Wall) -> None:
    """A KNOWN LIMIT, not what is wanted: a message kept while Guard was off is sent again as it
    is kept. With Guard on by then, the last way out still masks a key it knows and an address
    with a password in it; a private key, a quoted field, a header and a token in an address's
    query go out as they are. The same for one that waited to go for the first time."""
    guard.set_enabled(False)
    for text in _texts():
        env.m.outbound.keep(GROUP, text)
    guard.set_enabled(True)
    before = len(env.tg.sent)
    assert await env.m.outbound.run_due(everything=True) == len(_texts())
    sent = env.tg.texts()[before:]
    known, older = slice(0, 5), slice(5, None)
    assert sent[known] == [redact.redact_always(text) for text in _texts()[known]]
    assert all(R in text for text in sent[known])
    assert sent[older] == _texts()[older]


@pytest.mark.parametrize("keep_for", [outbound.URGENT_FOR_S, outbound.RETRY_FOR_S])
@pytest.mark.parametrize("on", [True, False])
async def test_a_kept_message_goes_out_as_it_is_kept_after_a_restart_and_a_switch(
        env: Env, guard: GuardStore, wall: Wall, on: bool, keep_for: float) -> None:
    text = f'{{"password": "{BODY}"}}'
    guard.set_enabled(on)
    _fail_next(env.tg)
    with pytest.raises(Exception):  # noqa: B017 — whatever the platform raised
        await env.m.mirror.send(GROUP, text, keep=keep_for)
    guard.set_enabled(not on)
    env.m.outbound = outbound.OutboundRetry(env.m, wall)  # as a restart makes it
    assert await env.m.outbound.run_due(everything=True) == 1
    assert env.tg.texts()[-1] == (redact.redact_always(text) if on else text)


async def test_guard_turned_on_while_a_message_waits_to_go_keeps_it_as_it_was_cut(
        env: Env, guard: GuardStore, wall: Wall) -> None:
    text = "\n".join([_words(3900, 1), f'{{"password": "{BODY}"}}', _words(3900, 2)])
    pieces = chunk_for("telegram", text)
    guard.set_enabled(False)
    env.tg.fail_sends_after, env.tg.fail_times = len(env.tg.sent), len(pieces)
    env.m.mirror.post(GROUP, text)
    guard.set_enabled(True)
    await _until(lambda: env.store.outbound_count() == len(pieces))
    assert [row["text"] for row in env.store.due_outbound(float("inf"), 10)] == pieces


@pytest.mark.parametrize("platform", ["telegram", "discord"])
async def test_off_a_message_goes_out_word_for_word_the_first_time_waited_on_and_again(
        env: Env, guard: GuardStore, wall: Wall, platform: str) -> None:
    if platform == "discord":
        chat, loc = await _discord(env)
    else:
        chat, loc = env.tg, GROUP
    guard.set_enabled(False)
    # Each block is a piece of its own, too long to go as one message with the next.
    pieces = ["\n\n\n".join([_words(chat.capabilities.text_limit * 3 // 4, i), *_texts()[i::3]]) for i in range(3)]
    text = "\n".join(pieces)
    assert chunk_for(platform, text) == pieces
    before = len(chat.sent)
    # A chat is sent about 20 messages a minute on purpose, so one of these waits is 3.00 s
    # long: the usual limit, also 3 s, was sometimes reached first.
    slow = 15

    def sent() -> list[str]:
        return chat.texts()[before:]

    env.m.mirror.post(loc, text)
    await _until(lambda: len(sent()) == len(pieces), slow)
    await env.m.mirror.send(loc, text, keep=60.0)
    assert sent() == pieces * 2
    chat.fail_sends_after, chat.fail_times = len(chat.sent), len(pieces)
    env.m.mirror.post(loc, text)
    await _until(lambda: env.store.outbound_count() == len(pieces), slow)
    assert [row["text"] for row in env.store.due_outbound(float("inf"), 100)] == pieces
    assert await env.m.outbound.run_due(everything=True) == len(pieces)
    chat.fail_sends_after = len(chat.sent)
    with pytest.raises(Exception):  # noqa: B017 — whatever the platform raised
        await env.m.mirror.send(loc, text, keep=60.0)
    assert await env.m.outbound.run_due(everything=True) == 1
    assert sent() == pieces * 4 and env.store.outbound_count() == 0


async def _discord(env: Env):
    assert (await env.m.configure("discord", {}, {"token": "tok-" + "D"}))["ok"]
    discord, loc = env.adapters["discord"], Location("discord", "default", "900", "", "team")
    discord.capabilities = dataclasses.replace(discord.capabilities, text_limit=2000)
    env.store.bind("pane-d", loc)
    return discord, loc


def _words(n: int, seed: int) -> str:
    """``n`` letters no stretch of which comes twice, with nowhere to break a line."""
    return "".join(chr(0x4E00 + (seed + i * 7919) % 20000) for i in range(n))


def _key_block() -> tuple[str, list[str]]:
    pem = "PRIVATE " + "KEY-----"
    body = [base64.b64encode(hashlib.sha384(str(n).encode()).digest()).decode() for n in range(170)]
    return "\n".join(["before", f"-----BEGIN {pem}", *body, f"-----END {pem}", "after"]), body


def _cut_in_a_secret(which: str) -> tuple[str, list[str]]:
    """A message Telegram gets in pieces, cut in a secret, and what of it must not be read."""
    if which == "a key":
        return _words(3979, 1) + "：" + _secret() + "。" + _words(3000, 5), [_secret()[:21], _secret()[-19:]]
    if which == "a tail that is in the mask's own word":
        secret = "gh" + "p_" + BODY * 2 + "dact"
        return _words(3964, 1) + secret, [secret[:20]]
    if which == "two halves that are elsewhere too":
        first, second = f"Kq7{BODY}nVw8", f"Zr5{BODY[::-1]}tHj2"
        start = f"{first} {second} "
        url = "https://me:"
        return (start + _words(3999 - len(start) - len(url) - len(first), 1) + f" {url}{first}{second}@h.example/x " + _words(500, 9),
                [first + second])
    text, body = _key_block()
    return text, body


CUT_IN = ["a key", "a tail that is in the mask's own word", "two halves that are elsewhere too", "a private key"]


@pytest.mark.parametrize("which", CUT_IN)
@pytest.mark.parametrize("sent_first", [0, 1])
@pytest.mark.parametrize("waited_on", [False, True])
async def test_off_a_message_is_kept_and_sent_again_as_it_was_cut(
        env: Env, guard: GuardStore, wall: Wall, which: str, sent_first: int, waited_on: bool) -> None:
    guard.set_enabled(False)
    text, _ = _cut_in_a_secret(which)
    pieces = chunk_for("telegram", text)
    assert len(pieces) > 1
    before = len(env.tg.sent)
    env.tg.fail_sends_after, env.tg.fail_times = before + sent_first, 1 if waited_on else len(pieces) - sent_first
    if waited_on:
        with pytest.raises(Exception):  # noqa: B017 — whatever the platform raised
            await env.m.mirror.send(GROUP, text, keep=60.0)
    else:
        env.m.mirror.post(GROUP, text)
        await _until(lambda: env.store.outbound_count() == len(pieces) - sent_first)
    # One that was waited on is one row, as in 0.2.59, so its pieces stay in order.
    kept = ["\n".join(pieces[sent_first:])] if waited_on else pieces[sent_first:]
    assert [row["text"] for row in env.store.due_outbound(float("inf"), 10)] == kept
    wall.t += outbound.next_delay(1)
    await env.m.outbound.run_due()
    assert env.tg.texts()[before:] == pieces and env.store.outbound_count() == 0


@pytest.mark.parametrize("unread", [False, True])
@pytest.mark.parametrize("which", CUT_IN)
async def test_on_or_unread_a_message_is_masked_then_cut_then_kept(
        env: Env, guard: GuardStore, wall: Wall, tmp_path: Path, which: str, unread: bool) -> None:
    if unread:
        guard.set_enabled(False)
        runtime.set_store_for_test(GuardStore(Database(tmp_path / "guard.db")))
    text, secret = _cut_in_a_secret(which)
    pieces = chunk_for("telegram", redact.redact_always(text))
    env.tg.fail_sends_after, env.tg.fail_times = len(env.tg.sent), len(pieces)
    env.m.mirror.post(GROUP, text)
    await _until(lambda: env.store.outbound_count() == len(pieces))
    rows = [row["text"] for row in env.store.due_outbound(float("inf"), 10)]
    assert rows == pieces and not [part for part in secret if part in "\n".join(rows)]


async def test_off_a_kept_messages_pieces_stay_in_order_when_the_first_fails_again(
        env: Env, guard: GuardStore, wall: Wall) -> None:
    guard.set_enabled(False)
    text = "\n".join(c * 3900 for c in "abc")
    before = len(env.tg.sent)
    env.tg.fail_sends_after, env.tg.fail_times = before, 2  # the send, then the first try again
    with pytest.raises(Exception):  # noqa: B017 — whatever the platform raised
        await env.m.mirror.send(GROUP, text, keep=outbound.RETRY_FOR_S)
    assert await env.m.outbound.run_due(everything=True) == 0
    assert len(env.tg.sent) == before
    assert await env.m.outbound.run_due(everything=True) == 1
    assert [t[0] for t in env.tg.texts()[before:]] == ["a", "b", "c"]


@pytest.mark.parametrize("waited_on", [False, True])
@pytest.mark.parametrize("on", [False, True])
async def test_a_discord_message_kept_while_off_is_sent_again_whole_and_in_order(
        env: Env, guard: GuardStore, wall: Wall, on: bool, waited_on: bool) -> None:
    discord, loc = await _discord(env)
    guard.set_enabled(False)
    fence = "`" * 3
    lines = [f'{{"n": "{i:02}", "said": "{_words(90, i)}", "password": "{BODY}"}}' for i in range(40)]
    text = "\n".join(["intro", f"{fence}json", *lines, fence, "end"])
    pieces = chunk_for("discord", text)
    assert len(pieces) > 2
    discord.fail_sends_after, discord.fail_times = 0, 1 if waited_on else len(pieces)
    if waited_on:
        with pytest.raises(Exception):  # noqa: B017 — whatever the platform raised
            await env.m.mirror.send(loc, text, keep=outbound.RETRY_FOR_S)
    else:
        env.m.mirror.post(loc, text)
        await _until(lambda: env.store.outbound_count() == len(pieces))
    rows = [row["text"] for row in env.store.due_outbound(float("inf"), 100)]
    assert rows == (["\n".join(pieces)] if waited_on else pieces) and discord.sent == []
    guard.set_enabled(on)
    assert await env.m.outbound.run_due(everything=True) == len(rows)
    sent = discord.texts()
    # As kept, Guard on or not: a quoted field is not one the last way out knows.
    assert [line for piece in sent for line in piece.split("\n") if line.startswith("{")] == lines
    assert sent[0].startswith("intro") and sent[-1].endswith("end") and env.store.outbound_count() == 0
    assert all(len(piece) <= 2000 and piece.count(fence) % 2 == 0 for piece in sent)


TWO_MESSAGES = {
    "a token, then a short word": (f"use {_secret()}", "ok"),
    "a header and its value, then a sentence with no space": (f"x-api-key: {BODY}", "今天先到這裡明天再繼續"),
    "a header with no value, then a sentence": ("the header is x-api-key:", "好的我知道了"),
    "a field with no value, then a quoted sentence": ('the field is "password":', '"好的" 我知道了'),
    "plain words": ("the build is green", "so it goes out tonight"),
}


@pytest.mark.parametrize("on", [False, True])
@pytest.mark.parametrize("which", list(TWO_MESSAGES))
async def test_two_messages_sent_as_one_are_sent_again_as_they_first_went(
        env: Env, guard: GuardStore, wall: Wall, which: str, on: bool) -> None:
    guard.set_enabled(on)
    before = len(env.tg.sent)

    def post() -> None:
        for text in TWO_MESSAGES[which]:
            env.m.mirror.post(GROUP, text)

    post()
    await _until(lambda: len(env.tg.sent) == before + 1)
    _fail_next(env.tg)
    post()
    await _until(lambda: env.store.outbound_count() == 1)
    assert await env.m.outbound.run_due(everything=True) == 1
    said = "\n\n".join(redact.redact_always(text) if on else text for text in TWO_MESSAGES[which])
    assert env.tg.texts()[before:] == [said, said]
    assert said.endswith(TWO_MESSAGES[which][1])


async def test_two_messages_sent_as_one_leave_the_second_whole(env: Env, guard: GuardStore, wall: Wall) -> None:
    # Masked as one text, the second would lose its first word: together they read as an address.
    first, second = f"open https://me:{BODY[:8]}", "m2Zp9Wd4Q1aB7@h.example/x thanks"
    before = len(env.tg.sent)

    def post() -> None:
        env.m.mirror.post(GROUP, first)
        env.m.mirror.post(GROUP, second)

    post()
    await _until(lambda: len(env.tg.sent) == before + 1)
    _fail_next(env.tg)
    post()
    await _until(lambda: env.store.outbound_count() == 1)
    assert await env.m.outbound.run_due(everything=True) == 1
    assert env.tg.texts()[before:] == [f"{first}\n\n{second}"] * 2


@pytest.mark.parametrize("which", ["waiting since Guard was off", "two messages, Guard on"])
async def test_known_limit_an_empty_line_in_a_value_hides_it_from_the_last_step(
        env: Env, guard: GuardStore, which: str) -> None:
    """A KNOWN LIMIT, not what is wanted. The last way out masks each paragraph by itself, so
    a value known only by what an empty line parts it from goes out as written (a key known
    by its own shape, whole in one paragraph, is still masked): (a) in a message that waited to go,
    or to go again, since before Guard was turned on, and (b) with Guard on all along, where
    two messages sent as one make an address only together. One message with Guard on is
    masked whole before it waits (the next test)."""
    parts = ["open https://me:", f"{BODY}@h.example/x"]
    before = len(env.tg.sent)
    if which.startswith("two"):
        for part in parts:
            env.m.mirror.post(GROUP, part)
    else:
        guard.set_enabled(False)
        env.m.mirror.post(GROUP, "\n\n".join(parts))
        guard.set_enabled(True)
    await _until(lambda: len(env.tg.sent) == before + 1)
    assert env.tg.texts()[-1] == "\n\n".join(parts)


@pytest.mark.parametrize("gap", ["\n", "\n\n", " │\n│ "])
@pytest.mark.parametrize("where", ["before the @", "in the value"])
async def test_a_value_broken_over_lines_is_masked_in_a_message_sent_and_sent_again(
        env: Env, guard: GuardStore, wall: Wall, where: str, gap: str) -> None:
    broken = f"{BODY}{gap}@" if where == "before the @" else f"{BODY[:8]}{gap}{BODY[8:]}@"
    text = f"intro\n\n\nopen https://me:{broken}h.example/x\n\nend"
    before = len(env.tg.sent)
    env.m.mirror.post(GROUP, text)
    await _until(lambda: len(env.tg.sent) == before + 1)
    _fail_next(env.tg)
    env.m.mirror.post(GROUP, text)
    await _until(lambda: env.store.outbound_count() == 1)
    assert await env.m.outbound.run_due(everything=True) == 1
    first, again = env.tg.texts()[before:]
    assert first == again and R in first and BODY[:8] not in first and BODY[8:] not in first
    assert first.startswith("intro\n\n\nopen https://") and first.endswith("h.example/x\n\nend")


@pytest.mark.parametrize("on", [True, False])
def test_the_paragraphs_are_put_back_as_they_were(guard: GuardStore, on: bool) -> None:
    guard.set_enabled(on)
    for text in ("", "\n", "\n\n", "\n\n\na\n\n\n\nb \n \n\n", "a\r\n\r\nb\n\n"):
        assert outgoing.words(text) == text


def _turn_on_after(env: Env, guard: GuardStore, monkeypatch, sends: int, on: bool = True) -> None:
    """Guard goes on (or off) once ``sends`` more messages went out."""
    real, left = env.tg.send_text, [sends]

    async def send_text(*args, **kwargs):
        ids = await real(*args, **kwargs)
        left[0] -= 1
        if left[0] == 0:
            guard.set_enabled(on)
        return ids

    monkeypatch.setattr(env.tg, "send_text", send_text)


async def test_guard_turned_on_between_two_kept_messages_counts_from_the_next(
        env: Env, guard: GuardStore, wall: Wall, monkeypatch) -> None:
    text = f'{{"password": "{BODY}"}} {_secret()}'  # the last way out knows only the second
    guard.set_enabled(False)
    for _ in range(3):
        env.m.outbound.keep(GROUP, text)
    _turn_on_after(env, guard, monkeypatch, 1)
    before = len(env.tg.sent)
    assert await env.m.outbound.run_due(everything=True) == 3
    masked = text.replace(_secret(), R)
    assert env.tg.texts()[before:] == [text, masked, masked]


async def test_guard_turned_on_part_way_through_a_kept_message_counts_from_the_next_piece(
        env: Env, guard: GuardStore, wall: Wall, monkeypatch) -> None:
    line = f'{{"password": "{BODY}"}} {_secret()}'
    text = "\n".join(f"{_words(3900, i)}\n{line}" for i in range(3))
    guard.set_enabled(False)
    env.m.outbound.keep(GROUP, text)  # whole, as a notice kept without its buttons is
    _turn_on_after(env, guard, monkeypatch, 1)
    before = len(env.tg.sent)
    assert await env.m.outbound.run_due(everything=True) == 1
    pieces = [f"{_words(3900, i)}\n{line}" for i in range(3)]
    assert env.tg.texts()[before:] == [pieces[0], *(piece.replace(_secret(), R) for piece in pieces[1:])]


@pytest.mark.parametrize("after", ["後面的說明", "](https://h.example/doc)", " x", "→ next", "😀"])
def test_guard_off_a_value_after_the_hash_goes_out_as_written(guard: GuardStore, after: str) -> None:
    text = f"https://h.example/cb#access_token={BODY * 2}{after}"
    assert redact.redact_outgoing(text) != text
    guard.set_enabled(False)
    assert outgoing.words(redact.redact_outgoing(text)) == text


# --- a kept piece that masking makes too long for one message ------------------------------------

def _near_the_limit() -> str:
    """A piece Telegram takes whole, and in two once its password is masked."""
    text = f"FIRST {_words(3960, 3)} https://me:pw1@h.example/x LAST"
    assert len(text) <= 4000 < len(redact.redact_always(text))
    return text


def _cuts_itself(env: Env, monkeypatch) -> None:
    """The chat cuts what is too long for it, as the platforms' own adapters do."""
    real = env.tg.send_text

    async def send_text(loc, text, **kwargs):
        return [i for part in chunk_for("telegram", text) for i in await real(loc, part, **kwargs)]

    monkeypatch.setattr(env.tg, "send_text", send_text)


@pytest.mark.parametrize("times", [1, 3])
async def test_a_piece_too_long_once_masked_never_repeats_what_went_out(
        env: Env, guard: GuardStore, wall: Wall, monkeypatch, times: int) -> None:
    _cuts_itself(env, monkeypatch)
    guard.set_enabled(False)
    env.m.outbound.keep(GROUP, _near_the_limit())
    guard.set_enabled(True)
    before = len(env.tg.sent)
    env.tg.fail_sends_after, env.tg.fail_times = before + 1, times
    for _ in range(times + 1):
        await env.m.outbound.run_due(everything=True)
    sent = env.tg.texts()[before:]
    assert env.store.outbound_count() == 0 and sent == chunk_for("telegram", redact.redact_always(_near_the_limit()))
    assert ["FIRST" in part for part in sent] == [True, False] and sent[-1].endswith("LAST")


async def test_after_part_of_a_piece_went_out_only_the_rest_is_kept(
        env: Env, guard: GuardStore, wall: Wall, monkeypatch) -> None:
    _cuts_itself(env, monkeypatch)
    later = [f"P{i} {_secret()} {_words(3998 - 4 - len(_secret()), i)}" for i in (1, 2)]
    guard.set_enabled(False)
    env.m.outbound.keep(GROUP, "\n".join([_near_the_limit(), *later]))
    guard.set_enabled(True)
    first, rest = chunk_for("telegram", redact.redact_always(_near_the_limit()))
    before = len(env.tg.sent)
    env.tg.fail_sends_after = before + 1
    assert await env.m.outbound.run_due(everything=True) == 0
    [row] = env.store.due_outbound(float("inf"), 10)
    assert row["text"] == "\n".join([rest, *later])  # what is not on its way yet stays as written
    assert await env.m.outbound.run_due(everything=True) == 1
    assert env.tg.texts()[before:] == [first, rest, *(text.replace(_secret(), R) for text in later)]


async def test_waited_on_and_guard_turned_on_part_way_the_error_is_told_and_the_rest_kept(
        env: Env, guard: GuardStore, wall: Wall, monkeypatch) -> None:
    _cuts_itself(env, monkeypatch)
    start = _words(3900, 9)
    first, rest = chunk_for("telegram", redact.redact_always(_near_the_limit()))
    guard.set_enabled(False)
    _turn_on_after(env, guard, monkeypatch, 1)
    before = len(env.tg.sent)
    env.tg.fail_sends_after = before + 2
    with pytest.raises(RuntimeError, match="send failed"):
        await env.m.mirror.send(GROUP, f"{start}\n{_near_the_limit()}", keep=60.0)
    [row] = env.store.due_outbound(float("inf"), 10)
    assert row["text"] == rest
    assert await env.m.outbound.run_due(everything=True) == 1
    assert env.tg.texts()[before:] == [start, first, rest]


async def test_waited_on_a_piece_that_cannot_be_masked_is_kept(
        env: Env, guard: GuardStore, wall: Wall, monkeypatch) -> None:
    real = secret_values.mask

    def mask(text: str, *args, **kwargs) -> str:
        if secret_values.on() and "cannot" in text:
            raise ValueError("no")
        return real(text, *args, **kwargs)

    monkeypatch.setattr(secret_values, "mask", mask)
    guard.set_enabled(False)
    _turn_on_after(env, guard, monkeypatch, 1)
    with pytest.raises(ValueError, match="no"):
        await env.m.mirror.send(GROUP, f"{_words(3990, 1)}\nthis one cannot be masked", keep=60.0)
    [row] = env.store.due_outbound(float("inf"), 10)
    assert row["text"] == "this one cannot be masked"


async def test_a_piece_whose_first_part_failed_goes_as_written_once_guard_is_off(
        env: Env, guard: GuardStore, wall: Wall, monkeypatch) -> None:
    _cuts_itself(env, monkeypatch)
    guard.set_enabled(False)
    env.m.outbound.keep(GROUP, _near_the_limit())
    guard.set_enabled(True)
    _fail_next(env.tg)
    before = len(env.tg.sent)
    assert await env.m.outbound.run_due(everything=True) == 0
    guard.set_enabled(False)
    assert await env.m.outbound.run_due(everything=True) == 1
    assert env.tg.texts()[before:] == [_near_the_limit()]


async def test_guard_turned_off_part_way_through_a_kept_message_leaves_the_rest_as_written(
        env: Env, guard: GuardStore, wall: Wall, monkeypatch) -> None:
    pieces = [f"P{i} {_secret()} {_words(3900, i)}" for i in range(3)]
    guard.set_enabled(False)
    env.m.outbound.keep(GROUP, "\n".join(pieces))
    guard.set_enabled(True)
    _turn_on_after(env, guard, monkeypatch, 1, on=False)
    before = len(env.tg.sent)
    assert await env.m.outbound.run_due(everything=True) == 1
    assert env.tg.texts()[before:] == [pieces[0].replace(_secret(), R), *pieces[1:]]


@pytest.mark.parametrize("which", ["a key", "a name before it", "a private key", "a private key with a password"])
async def test_known_limit_what_a_piece_does_not_show_to_be_a_key_goes_out_as_it_is(
        env: Env, guard: GuardStore, wall: Wall, which: str) -> None:
    """A KNOWN LIMIT, not what is wanted: kept while Guard was off, the pieces of a message
    go out one by one, so the last way out does not see a key the cut went through. The
    pieces are not put together: guessing which belong to one message lost others."""
    if which == "a key":
        text, _ = _cut_in_a_secret(which)
        shown = [_secret()[:20], _secret()[20:]]
    elif which == "a name before it":
        text = _words(3985, 1) + f"\nhttps://me:\n{BODY}@h.example/x"
        shown = ["https://me:", f"{BODY}@h.example/x"]
    else:
        text, body = _key_block()
        if which == "a private key with a password":
            head = "Proc-Type: 4," + "ENCRYPTED\nDEK-Info: AES-128-CBC,00\n\n"
            text = text.replace(body[0], head + body[0])
        shown = [body[len(body) // 2], body[-1]]
    pieces = chunk_for("telegram", text)
    assert len(pieces) == (3 if "private" in which else 2)
    guard.set_enabled(False)
    for piece in pieces:
        env.m.outbound.keep(GROUP, piece)
    guard.set_enabled(True)
    before = len(env.tg.sent)
    assert await env.m.outbound.run_due(everything=True) == len(pieces)
    sent = env.tg.texts()[before:]
    assert sent == pieces
    assert [part in "\n".join(sent) for part in shown] == [True, True]


async def test_a_kept_message_that_cannot_be_masked_is_a_failed_try_and_holds_up_no_other(
        env: Env, guard: GuardStore, wall: Wall, monkeypatch) -> None:
    real, told = secret_values.mask, []

    def mask(text: str, *args, **kwargs) -> str:
        if "cannot" in text:
            raise ValueError("no")
        return real(text, *args, **kwargs)

    guard.set_enabled(False)
    env.m.outbound.keep(GROUP, "this one cannot be masked")
    env.m.outbound.keep(GROUP, "this one can")
    guard.set_enabled(True)
    monkeypatch.setattr(secret_values, "mask", mask)  # as the last way out calls it
    monkeypatch.setattr(error_ledger, "record", lambda *args, **kwargs: told.append(args[2]))
    before = len(env.tg.sent)
    assert await env.m.outbound.run_due(everything=True) == 1
    assert env.tg.texts()[before:] == ["this one can"]
    [row] = env.store.due_outbound(float("inf"), 10)
    assert (row["text"], row["tries"]) == ("this one cannot be masked", 1)
    for _ in range(outbound.RETRY_MAX_TRIES - 1):
        await env.m.outbound.run_due(everything=True)
    assert env.store.outbound_count() == 0 and env.tg.texts()[before:] == ["this one can"]
    assert told == ["channels.outbound_lost"]  # the main bot's own chat: only the error ledger hears


#: redact.SEND_FAILURE_FOLLOWS_GUARD, Guard's switch, and whether what this computer keeps is masked then.
KEPT = pytest.mark.parametrize("follows, on, masked", [
    (True, True, True), (True, False, False), (False, True, True), (False, False, True)])


def test_why_a_send_failed_goes_by_the_switch_unless_told_otherwise() -> None:
    assert redact.SEND_FAILURE_FOLLOWS_GUARD is True


@KEPT
@pytest.mark.parametrize("method", outgoing.SENDS)
async def test_a_refusal_quoting_the_message_is_masked(
        guard: GuardStore, monkeypatch, method: str, follows: bool, on: bool, masked: bool) -> None:
    from agent_team_backend.channels.base import ChannelSendError
    from agent_team_backend.channels.telegram import TelegramApiError

    monkeypatch.setattr(redact, "SEND_FAILURE_FOLLOWS_GUARD", follows)
    guard.set_enabled(on)
    for text in _texts():
        async def refuse(*args, said: str = text, **kwargs):
            try:
                raise TelegramApiError(400, f"cannot read {said}")
            except TelegramApiError as exc:
                raise ChannelSendError(exc.description, retryable=False) from exc

        raw = Recorder()
        monkey = SimpleNamespace(platform="telegram", capabilities=raw.capabilities, **{method: refuse})
        args, kwargs = _calls("hello")[method]
        with pytest.raises(ChannelSendError) as caught:
            await getattr(outgoing.wrap(monkey), method)(*args, **kwargs)
        cause = caught.value.__cause__
        said = f"cannot read {text}"
        want = redact.redact_always(said) if masked else said
        assert str(caught.value) == want and (want != said) is masked
        assert not caught.value.retryable and cause.description == want and (text in str(cause)) is not masked
        assert redact.refusal(caught.value) == (redact.redact_always(said) if on else said)


@KEPT
async def test_a_refused_reply_in_the_log(
        env: Env, guard: GuardStore, monkeypatch, caplog, follows: bool, on: bool, masked: bool) -> None:
    async def refuse(*args, **kwargs):
        raise RuntimeError(f"cannot read: use {_secret()} now")

    monkeypatch.setattr(redact, "SEND_FAILURE_FOLLOWS_GUARD", follows)
    guard.set_enabled(on)
    monkeypatch.setattr(env.tg, "send_text", refuse)
    with caplog.at_level(logging.INFO):
        env.m.mirror.post(GROUP, f"use {_secret()} now")
        await _until(lambda: "mirrored message not sent" in caplog.text)
    assert f"cannot read: use {R if masked else _secret()} now" in caplog.text
    assert (_secret() in caplog.text) is not masked


@KEPT
async def test_why_a_send_failed_in_the_chat_and_on_disk(
        env: Env, guard: GuardStore, registered: str, monkeypatch, tmp_path: Path, caplog,
        follows: bool, on: bool, masked: bool) -> None:
    from agent_team_backend import error_ledger

    async def refuse(*args, **kwargs):
        raise RuntimeError(f"cannot read {_secret()} of {registered}")

    ledger = error_ledger.ErrorLedger(tmp_path / "errors.jsonl")
    monkeypatch.setattr(error_ledger, "_ledger", ledger)
    monkeypatch.setattr(redact, "SEND_FAILURE_FOLLOWS_GUARD", follows)
    guard.set_enabled(on)
    env.fake.settings = {"prompt-skills": [{"id": "p0", "name": "P0", "prompt": "do it"}]}
    monkeypatch.setattr(env.tg, "send_menu", refuse)
    with caplog.at_level(logging.INFO):
        await env.inbound("/prompts")
        told = f"cannot read {R if on else _secret()} of {R}"
        assert env.tg.texts()[-1] == quick_menu.text("zh-TW", "send_failed", error=told)
        monkeypatch.setattr(env.tg, "send_text", refuse)
        assert await env.m._post_reply(mgr_mod._Pending(loc=GROUP), "hello") is False
    [entry] = ledger.read()
    ledger.close()
    kept = f"cannot read {R if masked else _secret()} of {R}"
    assert kept in entry["message"] and caplog.text.count(kept) >= 2
    for text in (entry["message"], caplog.text):
        assert registered not in text and (_secret() in text) is not masked


@KEPT
async def test_why_a_topic_was_not_made_as_the_window_is_told(
        env: Env, guard: GuardStore, monkeypatch, follows: bool, on: bool, masked: bool) -> None:
    async def refuse(chat_id: str, title: str):
        raise RuntimeError(f"cannot name it {title}")

    monkeypatch.setattr(redact, "SEND_FAILURE_FOLLOWS_GUARD", follows)
    monkeypatch.setattr(env.tg, "create_location", refuse)
    guard.set_enabled(on)
    answer = await env.m.bind("pane-1", "a", "telegram", "new", GROUP.chat_id, title=f"use {_secret()} now")
    assert answer == {"ok": False, "error": f"cannot name it use {R if masked else _secret()} now"}


@KEPT
async def test_a_refused_videos_name_and_reason_in_the_log(
        guard: GuardStore, monkeypatch, tmp_path: Path, caplog, follows: bool, on: bool, masked: bool) -> None:
    monkeypatch.setattr(redact, "SEND_FAILURE_FOLLOWS_GUARD", follows)
    guard.set_enabled(on)
    name = f"clip {_secret()}.mp4"
    (tmp_path / "clip.mp4").write_bytes(b"MEDIA")
    refused = httpx.Response(400, json={"ok": False, "error_code": 400, "description": f"cannot read {_key()}"})
    ad = TelegramAdapter(TOKEN, base_url="https://tg.test")
    ad._media_transport = Transport({
        "/sendVideo": refused,
        "/sendDocument": httpx.Response(200, json={"ok": True, "result": {"message_id": 80}})}).transport()
    # The adapter itself: it writes this line before what wraps it sees the refusal.
    with caplog.at_level(logging.INFO):
        assert await _send_file(ad, Location("telegram", "default", "42"), tmp_path / "clip.mp4", name) == ["80"]
    [line] = [r.getMessage() for r in caplog.records if "sending it as a document" in r.getMessage()]
    assert (_secret() in line) is (_key() in line) is not masked and line.count(R) == (2 if masked else 0)


async def test_off_a_notices_words_kept_without_its_buttons_are_as_written(
        env: Env, guard: GuardStore, wall: Wall, monkeypatch) -> None:
    async def refuse(*args, **kwargs):
        raise RuntimeError("down")

    guard.set_enabled(False)
    monkeypatch.setattr(env.m.mirror, "send", refuse)
    chats = [b for b in env.store.bindings() if b.location().key() == GROUP.key()]
    assert len(chats) == 1
    for text in _texts():
        assert await env.m._send_notice(chats, "press it", [("OK", "nv1:a:1")], "a notice", kept_text=text) == 0
        [row] = env.store.due_outbound(float("inf"), 10)
        assert row["text"] == text
        env.store.drop_outbound(row["id"])


async def test_off_why_a_managed_bots_token_was_not_read_is_masked_for_the_window(
        env: Env, guard: GuardStore) -> None:
    async def refuse(bot_id: int) -> str:
        raise RuntimeError(f"cannot read {_secret()}")

    guard.set_enabled(False)
    await env.m._managed_handoff(SimpleNamespace(request_id="r1"), SimpleNamespace(managed_bot_token=refuse), 9)
    [event] = [payload for kind, payload in env.fake.events if kind == "channels.managed_created"]
    assert event["reason"] == "token_unavailable" and event["error"] == f"cannot read {R}"


# --- switched while it runs -------------------------------------------------------------------

async def test_a_switch_counts_from_the_next_message(env: Env, guard: GuardStore) -> None:
    files: list[str] = []

    async def send_file(loc, fh, filename, caption=None):
        files.append(fh.read().decode())
        return ["f"]

    env.tg.send_file = send_file  # type: ignore[attr-defined]
    loc, text = Location("telegram", "default", "-100", "50"), f"use {_secret()} now"
    ref = {"channel": "telegram", "chat_id": "-100", "thread_id": "50"}
    before = len(env.tg.sent)
    for on in (True, False, True):
        guard.set_enabled(on)
        await env.m.mirror.send(loc, text)
        await env.m.post_text_file(ref, text, "card.txt")
    masked = f"use {R} now"
    assert [said for _, said in env.tg.sent[before:]] == [masked, text, masked]
    assert files == [masked, text, masked]


# --- a name too long for its line ---------------------------------------------------------

#: The 80 characters a name has end before the value, in it, or after it.
CUTS = pytest.mark.parametrize("before", [50, 60, 66, 70, 78])


def _long_name(before: int, written: str) -> str:
    return ("Nightly build " * 6)[:before - 1] + " " + written + " tail" * 6


async def _card_and_summary(name: str) -> tuple[str, str]:
    """What a chat is sent of a change to an item of this name: the card, and what follows once it is done."""
    sent: list[str] = []

    async def post(ref, text, *args, **kwargs):
        sent.append(text)
        return []

    async def nothing(*args, **kwargs):
        return None

    chat = SimpleNamespace(_drop_card_buttons=nothing, _post_to_chat=post,
                           _one_message=lambda ref: ((lambda text: True), redact.redact_outgoing))
    items = [{"id": "job-1", "label": name}]
    request = {"kind": "scheduler.delete", "summary": "s", "requester": {"pane_name": "lead"}, "items": items}
    assert await mgr_mod.ChannelManager.post_change_request(chat, {"lang": "en"}, request)
    with change_gate_text.for_a_chat():
        summary = change_gate_text.summary_text(dict(request, count=1), "en")
    return sent[0], redact.redact_outgoing(summary)


@CUTS
@pytest.mark.parametrize("written", ["https://me:{}@h.example/x", '"password": "{}"'])
async def test_a_long_name_is_masked_before_it_is_cut_while_guard_is_on(
    guard: GuardStore, before: int, written: str,
) -> None:
    for text in await _card_and_summary(_long_name(before, written.format(BODY))):
        assert "Nightly" in text and not any(BODY[i:i + 3] in text for i in range(len(BODY) - 2)), text
        assert text.count("<") == text.count(R)  # no mask is cut in two


@CUTS
@BY_EITHER
async def test_a_long_name_is_cut_as_written_while_it_is_off(guard: GuardStore, before: int, by: str) -> None:
    _switch(guard, by, False)
    name = _long_name(before, f"https://me:{BODY}@h.example/x")
    for text in await _card_and_summary(name):
        assert name[:change_gate_text.NAME_MAX - 1] + "\u2026" in text


@CUTS
def test_a_window_still_cuts_a_long_name_as_written(guard: GuardStore, before: int) -> None:
    name = _long_name(before, f"https://me:{BODY}@h.example/x")
    assert change_gate_text.clean(name) == name[:change_gate_text.NAME_MAX - 1] + "\u2026"
