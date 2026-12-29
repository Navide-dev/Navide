"""The one way out to a chat (channels/outgoing): every message, button, topic name
and file name is masked, whoever sends it, and nothing else about it changes.

Every fake value is put together at run time."""

from __future__ import annotations

import ast
import asyncio
import inspect
import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend.channels import media, outgoing, plugin_bridge, registry, relay, report, secret_values
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels.base import Capabilities, Location
from agent_team_backend.channels.text import TEXT_LIMITS

from .test_manager import (  # noqa: F401 — fixtures
    Env, _awaiting, _prompt_message, _relay_id, _until, _until_relay_prompt, clocked, env, fast_timers)
from .test_mirror import _pane, _row, _use_directory

R = secret_values.REDACTED
BODY = "Ab3xY7qLm2Zp9Wd4"
#: What is no secret, and what an older rule would hide though it runs: shown as written here.
KEPT = ["跑測試，然後看 README.md", "git push -u origin a:b", "https://git@github.com/a/b.git", "x --password=$(run-me a)",
        "curl https://h.example/?token=abc;run-me a", '{"password": "$(run-me)"}']
LOC = Location("telegram", "default", "-100", "50")
CHANNELS = Path(outgoing.__file__).parent


def _secret() -> str:
    return "gh" + "p_" + BODY * 2 + BODY[:4]


def _key() -> str:
    return "gl" + "pat-" + BODY + BODY[:4]


# --- the layer itself -------------------------------------------------------------------


class Recorder:
    """An adapter that keeps what it is handed."""

    platform, account = "telegram", "default"
    capabilities = Capabilities(threads=True, create_location=True, edit=True, typing=True, buttons=True, text_limit=4000)

    def __init__(self) -> None:
        self.got: list[tuple[str, tuple, dict]] = []

    def __getattr__(self, name: str) -> Any:
        if name not in outgoing.SENDS:
            raise AttributeError(name)

        async def send(*args: Any, **kwargs: Any) -> Any:
            self.got.append((name, args, kwargs))
            return Location("telegram", "default", "-1", "2", args[1]) if name == "create_location" else ["1"]

        return send


def _calls(text: str) -> dict[str, tuple[tuple, dict]]:
    """Each way out, carrying ``text`` in every place a person reads."""
    rows = [(text, "nv1:abcde:1"), ("OK", "nv1:abcde:2")]
    card = report.Caption(text, text, text)
    return {
        "send_text": ((LOC, text), {"buttons": rows}), "edit_text": ((LOC, "7", text), {}),
        "send_menu": ((LOC, text, [rows]), {}), "edit_menu": ((LOC, "7", text, [rows]), {}),
        "edit_buttons": ((LOC, "7", rows), {}), "create_location": (("-1", text), {}),
        "send_file": ((LOC, io.BytesIO(text.encode()), text + ".pdf"), {"caption": card}),
        "send_photo": ((LOC, io.BytesIO(b"png"), text + ".png"), {}),
    }


def _said(value: Any) -> str:
    """All the words in what was handed on (a file's bytes aside)."""
    return " ".join(str(v) for v in value if not isinstance(v, io.BytesIO))


@pytest.mark.parametrize("method", outgoing.SENDS)
async def test_every_way_out_masks(method: str) -> None:
    raw, secret = Recorder(), _secret()
    args, kwargs = _calls(f"use {secret} now")[method]
    await getattr(outgoing.wrap(raw), method)(*args, **kwargs)
    (_, got, named), = raw.got
    said = _said([*got, *named.values()])
    assert secret not in said and ("redacted" in said)
    # A press answers what it did before; ids, places and a file's bytes are as they were.
    assert said.count("nv1:abcde:1") == str(_calls("x")[method]).count("nv1:abcde:1")
    assert all(a is b for a, b in zip(args, got) if not isinstance(a, (str, list)))
    if method == "send_file":
        assert got[1].getvalue().decode() == f"use {secret} now" and got[2].endswith(".pdf")


@pytest.mark.parametrize("method", outgoing.SENDS)
async def test_every_way_out_leaves_ordinary_text_alone(method: str) -> None:
    for text in KEPT:
        raw = Recorder()
        args, kwargs = _calls(text)[method]
        await getattr(outgoing.wrap(raw), method)(*args, **kwargs)
        assert raw.got == [(method, args, kwargs)], text


async def test_the_name_kept_here_is_the_one_the_user_gave() -> None:
    title = f"↳ fix {_secret()}"
    raw = Recorder()
    loc = await outgoing.wrap(raw).create_location("-1", title)
    assert loc.title == title and raw.got[0][1] == ("-1", f"↳ fix {R}")


@pytest.mark.parametrize("platform", ["telegram", "discord", "slack"])
@pytest.mark.parametrize("method", ["edit_text", "send_menu", "edit_menu"])
@pytest.mark.parametrize("value", ["a", "ab", "b" * 9])
async def test_a_mask_never_pushes_the_end_out(platform: str, method: str, value: str) -> None:
    raw = Recorder()
    raw.platform, limit = platform, {"telegram": 4000, "discord": 2000, "slack": 4000 if method == "edit_text" else 3000}[platform]
    raw.capabilities = Capabilities(threads=True, create_location=True, edit=True, typing=True, buttons=True, text_limit=TEXT_LIMITS[platform])
    for size in (limit, limit - 1, limit - 40, limit // 2):
        said = f"https://me:{value}@h.example " * 30
        text = said + "x" * (size - len(said) - 8) + "; run-me"
        args, kwargs = _calls(text)[method]
        await getattr(outgoing.wrap(raw), method)(*args, **kwargs)
        got = next(a for a in raw.got[-1][1] if isinstance(a, str) and "h.example" in a)
        assert len(got) <= limit and got.endswith("; run-me") and f":{value}@" not in got
        assert got.count(f":{R}@") + got.count(":\u2026@") == 30
        # Only as many are cut short as it takes.
        assert ":\u2026@" not in got or len(got) > limit - 200
        assert secret_values.mask(got) == got


async def test_a_mask_never_makes_a_button_longer() -> None:
    raw = Recorder()
    label = "x https://me:ab@h; run-me"
    await outgoing.wrap(raw).edit_buttons(LOC, "7", [(label, "nv1:a:1"), (f"x --password={_key()}; run-me", "nv1:a:2")])
    assert raw.got[0][1][2] == [("x https://me:\u2026@h; run-me", "nv1:a:1"), (f"x --password={R}; run-me", "nv1:a:2")]


def test_what_an_adapter_can_do_reads_the_same() -> None:
    class Plain:
        capabilities = Recorder.capabilities

        async def send_text(self, loc: Location, text: str, *, buttons=None, plain=False) -> list[str]:
            return []

    raw = Plain()
    wrapped = outgoing.wrap(raw)
    assert not hasattr(wrapped, "send_menu") and not hasattr(wrapped, "send_file")
    assert "plain" in inspect.signature(wrapped.send_text).parameters
    wrapped.on_managed_bot = 1
    assert raw.on_managed_bot == 1


# --- nothing goes round it ----------------------------------------------------------------


def _adapter_classes() -> list[type]:
    found = [plugin_bridge.PluginChannelAdapter] if hasattr(plugin_bridge, "PluginChannelAdapter") else []
    for name in [*registry.PLATFORMS, "plugin_bridge"]:
        module = __import__(f"agent_team_backend.channels.{name}", fromlist=["x"])
        found += [c for c in vars(module).values() if inspect.isclass(c) and c.__module__ == module.__name__
                  and hasattr(c, "send_text") and hasattr(c, "start")]
    return list(dict.fromkeys(found))


def test_every_public_adapter_method_is_masked_or_carries_no_words() -> None:
    """A new way to put words in a chat goes into outgoing.SENDS; anything else into NOT_WORDS."""
    classes = _adapter_classes()
    assert len(classes) >= len(registry.PLATFORMS) + 1
    for cls in classes:
        for name, member in inspect.getmembers(cls, callable):
            if not name.startswith("_"):
                assert name in outgoing.SENDS or name in outgoing.NOT_WORDS, f"{cls.__name__}.{name}"
            if name in outgoing.SENDS:
                taken = [p for p in inspect.signature(member).parameters if p != "self"]
                # "wait" carries no words: only whether to wait out a rate limit.
                known = {*outgoing._ARGS[name], "buttons", "reply_to", "plain", "caption", "wait"}  # noqa: SLF001
                assert set(taken) <= known, f"{cls.__name__}.{name} takes {taken}"
                assert taken[: len(outgoing._ARGS[name])] == [*outgoing._ARGS[name]][: len(taken)]  # noqa: SLF001


def test_an_adapter_is_built_in_one_place_and_wrapped_there() -> None:
    tree = ast.parse((CHANNELS / "manager.py").read_text(encoding="utf-8"))
    builders = [f.name for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                for n in ast.walk(f) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "_factory_for"]
    assert builders == ["_build"]
    build = next(f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == "_build")
    returned = [ast.unparse(n.value) for n in ast.walk(build) if isinstance(n, ast.Return)]
    assert len(returned) == 1 and returned[0].startswith("outgoing.wrap(adapter")
    # And only what _build made is ever kept as a bot's adapter.
    kept = [ast.unparse(n.value) for n in ast.walk(tree) if isinstance(n, ast.Assign)
            for t in n.targets if ast.unparse(t).startswith("self._adapters[")]
    assert kept == ["adapter"]


def test_nothing_outside_an_adapter_reaches_into_one() -> None:
    adapters = {*registry.PLATFORMS, "plugin_bridge", "_template", "outgoing"}
    for path in CHANNELS.glob("*.py"):
        if path.stem in adapters:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                    and node.value.id in ("adapter", "live", "ad") and node.attr.startswith("_"):
                raise AssertionError(f"{path.name}:{node.lineno} uses {ast.unparse(node)}")


async def test_the_managers_adapter_is_the_wrapped_one(env: Env) -> None:
    assert isinstance(env.m._adapters[("telegram", "default")], outgoing.MaskedAdapter)
    assert isinstance(env.m.adapter_for("telegram"), outgoing.MaskedAdapter)


# --- a prompt's message, written again ------------------------------------------------------


def _all(env: Env) -> str:
    return json.dumps([env.tg.texts(), env.tg.edits, env.tg.menus, env.tg.menu_edits, env.tg.button_edits,
                       list(env.tg.buttons.values())], default=str, ensure_ascii=False)


def _ask(env: Env) -> str:
    secret = _key()
    env.fake.prompt = f"Allow Bash(deploy --password {secret} now)?"
    return secret


async def _edited(env: Env, mid: str) -> str:
    await _until(lambda: any(m == mid for m, _ in env.tg.edits))
    return next(t for m, t in env.tg.edits if m == mid)


def _clean(env: Env, secret: str, edited: str, note: str) -> None:
    assert secret not in _all(env)
    assert f"--password {R} now" in edited and note in edited


async def test_answered_in_the_chat(env: Env) -> None:
    secret = _ask(env)
    await _awaiting(env)
    await _until_relay_prompt(env)
    mid, _ = _prompt_message(env)
    await env.inbound(f"yes {_relay_id(env)}")
    _clean(env, secret, await _edited(env, mid), mgr_mod.MSG_RELAY_ANSWERED_IN_CHAT)
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_answered_at_the_computer(clocked) -> None:
    env, clock = clocked
    secret = _ask(env)
    await _awaiting(env)
    clock.t += 1
    await _until_relay_prompt(env)
    mid, _ = _prompt_message(env)
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    clock.t += 1
    _clean(env, secret, await _edited(env, mid), mgr_mod.MSG_RELAY_DONE_LOCALLY)


async def test_replaced_by_the_next_prompt(clocked) -> None:
    env, clock = clocked
    secret = _ask(env)
    await _awaiting(env)
    clock.t += 1
    await _until_relay_prompt(env)
    mid, _ = _prompt_message(env)
    env.fake.prompt = "Allow Bash(npm publish)?"
    clock.t += mgr_mod.AWAITING_PROBE_EVERY_S + 1
    _clean(env, secret, await _edited(env, mid), mgr_mod.MSG_RELAY_SUPERSEDED)


async def test_the_turn_ends_over_it(env: Env) -> None:
    secret = _ask(env)
    await _awaiting(env)
    await _until_relay_prompt(env)
    mid, _ = _prompt_message(env)
    env.turn_complete("pane-1", "done")
    _clean(env, secret, await _edited(env, mid), mgr_mod.MSG_RELAY_TURN_ENDED)


async def test_it_runs_out_of_time(clocked) -> None:
    env, clock = clocked
    secret = _ask(env)
    req = env.m.relay.create("pane-1", "permission", [], LOC)
    req.message_id, req.message_text = "77", f"⏸ {env.fake.prompt}"
    clock.t += relay.REQUEST_TTL_S + 1
    assert env.m.relay.get(req.id) is None
    _clean(env, secret, await _edited(env, "77"), mgr_mod.MSG_RELAY_EXPIRED)


async def test_a_held_messages_warning_is_settled_masked(env: Env) -> None:
    secret = _ask(env)
    await _awaiting(env)
    await _until_relay_prompt(env)
    await env.inbound("hello?")
    held_id = str(len(env.tg.sent))
    assert f"--password {R} now" in env.tg.texts()[-1]
    await env.inbound(f"yes {_relay_id(env)}")
    assert f"--password {R} now" in await _edited(env, held_id)
    assert secret not in _all(env)


async def test_a_prompt_already_shown_is_not_sent_again_for_being_masked(clocked) -> None:
    """The next look at the screen compares the screen with the screen, not with what the chat saw."""
    env, clock = clocked
    secret = _ask(env)
    await _awaiting(env)
    clock.t += 1
    await _until_relay_prompt(env)
    for _ in range(3):
        clock.t += mgr_mod.AWAITING_PROBE_EVERY_S + 1
        await asyncio.sleep(0.05)
    assert sum("--password" in t for t in env.tg.texts()) == 1 and env.tg.edits == [
        e for e in env.tg.edits if "--password" not in e[1]]
    assert secret not in _all(env)


async def test_a_buttons_words_are_masked_before_they_are_cut(env: Env) -> None:
    secret = _secret()
    env.fake.kind, env.fake.prompt = "question", "Which?"
    # The cut at 40 characters falls inside the key.
    env.fake.options = [f"Use the key from the vault {secret}", "Skip"]
    await _awaiting(env)
    await _until_relay_prompt(env)
    rid = _relay_id(env)
    (label, data), skip = next(iter(env.tg.buttons.values()))[:2]
    assert secret[:6] not in label and label.endswith(R)
    assert (data, skip) == (f"nv1:{rid}:1", ("2. Skip", f"nv1:{rid}:2"))
    await env.inbound(f"1 {rid}")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]
    assert secret not in _all(env)


# --- text sent in pieces ----------------------------------------------------------------


@pytest.mark.parametrize("before", range(3960, 4004, 4))
async def test_a_key_across_two_pieces_of_a_reply(env: Env, before: int) -> None:
    secret = _secret()
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: mgr_mod.MSG_WORKING in env.tg.texts())
    body = "x" * before + f" {secret} " + "y" * 200
    env.turn_complete("pane-1", f"---MSG-START--- to: telegram:alice\n{body}\n---MSG-END---")
    await _until(lambda: any("y" * 200 in t for t in env.tg.texts()))
    joined = "".join(env.tg.texts())
    assert not any(secret[i:i + 10] in joined for i in range(len(secret) - 9))


async def test_a_key_where_a_long_local_prompt_is_cut(env: Env) -> None:
    from agent_team_backend.channels.mirror import LOCAL_PROMPT_MAX

    secret = _secret()
    env.m.mirror.on_local_prompt("pane-1", "x" * (LOCAL_PROMPT_MAX - 12) + f" {secret} " + "y" * 50)
    await _until(lambda: any("🖥" in t for t in env.tg.texts()))
    await env.m.wait_idle()
    joined = "".join(env.tg.texts())
    assert secret[:10] not in joined


async def test_a_pane_to_pane_message_is_masked_and_a_plain_one_is_as_written(env: Env) -> None:
    _use_directory(env, [_pane("pane-1", "main"), _pane("pane-9", "planner")])
    secret = _secret()
    env.m.mirror.on_message_rows([_row("u1", "planner", "main", f"key {secret}"), _row("u2", "planner", "main", "跑測試")])
    await _until(lambda: any("跑測試" in t for t in env.tg.texts()))
    said = "\n\n".join(t for t in env.tg.texts() if t != mgr_mod.MSG_WORKING)
    assert said == f"🤖 planner → main：key {R}\n\n🤖 planner → main：跑測試"


# --- menus, files, topics ------------------------------------------------------------------


async def test_a_menus_choice_answers_as_before(env: Env) -> None:
    secret = _secret()
    env.fake.settings = {"prompt-skills": [{"id": "fix", "name": f"Fix {secret}", "prompt": "fix the tests", "isDefault": True}]}
    await env.inbound("/prompts")
    (label, data), = [b for row in env.tg.menus[-1][2] for b in row]
    assert secret not in label and "Fix" in label
    await env.inbound("", callback=data)
    assert any("fix the tests" in text for _, text, _ in env.fake.delivered)
    assert secret not in _all(env)


async def test_a_card_file_is_masked(env: Env) -> None:
    files: list[tuple[str, str]] = []

    async def send_file(loc, fh, filename, caption=None):
        files.append((filename, fh.read().decode()))
        return ["f"]

    env.tg.send_file = send_file
    secret, ref = _secret(), {"channel": "telegram", "chat_id": "-100", "thread_id": "50"}
    await env.m.post_text_file(ref, f"card {secret}", "card.txt")
    await env.m.post_text_file(ref, "card as it is", "card.txt")
    assert secret not in files[0][1] and files[0][1] == f"card {R}"
    assert files[1] == ("card.txt", "card as it is")


async def test_a_topic_is_named_without_the_key(env: Env) -> None:
    titles: list[str] = []

    async def create_location(chat_id: str, title: str) -> Location:
        titles.append(title)
        return Location("telegram", "default", chat_id, "101", title)

    env.tg.create_location = create_location
    secret = _secret()
    _use_directory(env, [_pane("pane-1", "main"), _pane("pane-2", f"t {secret}", "pane-1")])
    await env.m.set_binding_options("pane-1", "standard")
    await env.m.mirror.sync_lineage()
    assert titles == [f"↳ t {R}"]
    assert next(b for b in env.store.bindings() if b.pane_id == "pane-2").title == f"↳ t {secret}"
    await _until(lambda: len(env.tg.texts()) >= 2)
    assert secret not in _all(env)


async def test_only_the_chat_gets_a_files_masked_name(env: Env, tmp_path: Path) -> None:
    names = [f"notes {_secret()}.txt", f"notes {_secret()[::-1]} {_secret()}.txt"]
    folder = tmp_path / "out"
    folder.mkdir()
    for name in names:
        (folder / name).write_text(name)
    sent: list[tuple[str, str]] = []

    async def send_file(loc, fh, filename, caption=None):
        sent.append((filename, fh.read().decode()))
        return [f"f{len(sent)}"]

    env.tg.send_file = send_file
    pending = SimpleNamespace(loc=LOC, owner="pane-1")
    for _ in range(2):  # the same two again: neither is taken for the other, or for one already sent
        await env.m._send_attachments(pending, [str(folder / name) for name in names])
    assert [body for _, body in sent] == names * 2
    assert not any(_secret() in name for name, _ in sent)
    assert sorted(p.name for p in folder.iterdir()) == sorted(names)
    kept = [env.m.mirror.reports.get(SimpleNamespace(platform=LOC.platform, account=LOC.account, chat_id=LOC.chat_id, reply_to_id=f"f{i}"))
            for i in (1, 2, 3, 4)]
    assert [Path(k[1]).name for k in kept] == names * 2


def test_a_file_name_keeps_its_extension() -> None:
    assert outgoing.file_name(f"notes {_secret()}.pdf") == "notes redacted.pdf"
    for name in ("report 2026-12-22.pdf", "a.tar.gz", "token.json", "未命名.txt", "x"):
        assert outgoing.file_name(name) == name
    assert media  # the names a pane may not send at all are media.DENIED_NAMES


def test_only_the_rules_that_hide_nothing_that_runs_work_on_the_way_out() -> None:
    """What passes here may never have gone through the older rules, which can hide a command."""
    tree = ast.parse(Path(outgoing.__file__).read_text(encoding="utf-8"))
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not names & {"redact", "redact_text", "redact_outgoing", "redact_always", "redact_secret_strict"}
    # Of the older rules' module, only what masks a platform's refusal, which does not go out.
    taken = {(n.module, a.name) for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert {name for module, name in taken if module == "redact" or name == "redact"} == {"mask_error"}


#: Who still masks with the released functions, and why: none of it goes to a chat as it stands,
#: or it does and is masked again on the way out.
OLDER = {"redact.py": 1, "agent_requests.py": 1, "plugin_bridge.py": 2, "shipped_cmds.py": 1}


def test_a_chat_text_is_masked_by_the_one_function() -> None:
    """A new use of an older function in the chat code turns this red: use redact_outgoing."""
    calls = {}
    for path in CHANNELS.glob("*.py"):
        n = sum(isinstance(c, (ast.Attribute, ast.Name)) and getattr(c, "attr", getattr(c, "id", "")) in
                ("redact_text", "redact_secret_strict") for c in ast.walk(ast.parse(path.read_text(encoding="utf-8"))))
        if n:
            calls[path.name] = n
    assert calls == OLDER


# --- what is approved is what was asked ----------------------------------------------------


async def test_a_prompts_card_is_masked_and_what_is_approved_is_the_command_as_it_was(env: Env) -> None:
    secret = _key()
    command = f"deploy --password {secret} && run-me 'a b'"
    env.fake.prompt = f"Allow Bash({command})?"
    await _awaiting(env)
    await _until_relay_prompt(env)
    rid = _relay_id(env)
    asked = env.m.relay.get(rid)
    assert command in f"{asked.command} {asked.prompt}"  # what a rule and an answer are judged on
    (_, shown) = _prompt_message(env)
    assert f"--password {R} && run-me 'a b'" in shown and secret not in _all(env)
    pressed = [data for rows in env.tg.buttons.values() for _, data in rows]
    assert f"nv1:{rid}:y" in pressed and not any("redacted" in data for data in pressed)
    await env.inbound("", callback=f"nv1:{rid}:y")
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_a_change_card_is_masked_and_what_is_carried_out_is_the_change_as_asked(env: Env) -> None:
    from agent_team_backend import change_gate

    secret = _key()
    text = f"deploy --password {secret} && run-me 'a b'"
    item = {"id": "j1", "label": "nightly", "detail": {"action": {
        "kind": "message", "workspace": "/w", "pane_id": "p", "pane_name": "worker", "text": text}}}
    done: list[dict] = []

    async def apply(items: list[dict]) -> list[dict]:
        done.extend(items)
        return [{"id": i["id"], "ok": True} for i in items]

    change_gate._reset_for_test()
    change_gate.post_request_to_chat = env.m.post_change_request
    try:
        await change_gate.authorize({"kind": "pane", "pane_id": "p", "pane_name": "lead", "workspace": "/w"},
                                    "scheduler.update", "", [item], "/w", apply=apply,
                                    chat_ref={"channel": "telegram", "account": "default", "chat_id": "7", "lang": "zh-TW"})
        await change_gate.cards_sent()
        card = env.tg.sent[-1][1]
        assert f"--password {R} && run-me 'a b'" in card and secret not in _all(env)
        (_, approve), _ = env.tg.buttons[card]
        assert approve.startswith("nv4:cg:") and "redacted" not in approve
        await env.inbound("", callback=approve, direct=True, chat="7", thread="")
        assert [i["id"] for i in done] == ["j1"] and done[0]["detail"]["action"]["text"] == text
    finally:
        change_gate._reset_for_test()
