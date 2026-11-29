"""commander.memory_write: the drawer's memory editor writes the local file
(0600, masked) from a main window only. Fake tokens are assembled at run time."""

from __future__ import annotations

import os
import stat

from agent_team_backend import osplat

from .test_commander_ws import call, env  # noqa: F401 - env is a fixture


def fake_token() -> str:
    return "gh" + "p_" + "Ab1" * 12


async def test_refused_outside_a_main_window(env):  # noqa: F811
    world, svc, events = env
    c = svc.store.create(name="Cmd")
    answer = await call("commander.memory_write", main=False, id=c.id, text="note")
    assert answer["error"]["code"] == "FORBIDDEN"
    assert svc.store.read_memory(c.id) == "" and events == []


async def test_writes_the_file_masked_and_0600(env):  # noqa: F811
    world, svc, events = env
    c = svc.store.create(name="Cmd")
    token = fake_token()
    answer = await call("commander.memory_write", id=c.id, text=f"first\nkey {token}\n")
    payload = answer["payload"]
    assert token not in payload["memory"] and payload["memory"].startswith("first\nkey ")
    assert payload["masked"] is True
    assert payload["commander"]["memory_lines"] == 2
    assert svc.store.read_memory(c.id) == payload["memory"]
    path = svc.store.memory_path(c.id)
    # NTFS ignores mode bits; privacy there is the user-profile ACL.
    if osplat.paths.enforces_posix_modes():
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert events[-1]["type"] == "commander.changed" and events[-1]["payload"]["id"] == c.id


async def test_plain_text_is_not_reported_as_masked(env):  # noqa: F811
    world, svc, events = env
    c = svc.store.create(name="Cmd")
    answer = await call("commander.memory_write", id=c.id, text="just a note\n")
    assert answer["payload"]["masked"] is False and answer["payload"]["memory"] == "just a note\n"


async def test_errors(env):  # noqa: F811
    world, svc, events = env
    assert (await call("commander.memory_write", id="nope", text="x"))["error"]["code"] == "NOT_FOUND"
    c = svc.store.create(name="Cmd")
    assert (await call("commander.memory_write", id=c.id))["error"]["code"] == "BAD_REQUEST"
    svc.store.archive(c.id)
    assert (await call("commander.memory_write", id=c.id, text="x"))["error"]["code"] == "BAD_REQUEST"
