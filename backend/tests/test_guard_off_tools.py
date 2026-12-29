"""Guard off, at the tools: one that writes over something runs at once, and the
record holds what was there or says that it does not; one that removes
something for good is asked."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import change_gate, change_log, guard_off, native_memory, settings_bundle
from agent_team_backend.mcp_server import gated_admin_tools, gated_system_tools, plugin_admin_tools

from .test_gated_admin_tools import _cases as admin_cases
from .test_gated_admin_tools import _pending, _receipt, env, gate  # noqa: F401 - fixtures
from .test_gated_system_tools import env as system_env  # noqa: F401 - a fixture
from .test_plugin_admin_tools import PACK, host  # noqa: F401 - a fixture
from .test_settings_bundle import _bundle, _prompt, home, mcp_store, settings, skills  # noqa: F401 - fixtures


@pytest.fixture(autouse=True)
def off(monkeypatch):
    async def is_off() -> bool:
        return True

    monkeypatch.setattr(guard_off, "is_off", is_off)


def _secret() -> str:
    # Built at run time: no credential-shaped literal in the repository.
    return "Authoriz" + "ation: Bearer " + "a1B2" * 10


def _before() -> Any:
    [row] = change_gate.audit().recent()
    assert row["status"] == "executed"
    return row["before"]


async def test_an_instruction_file_is_recorded_whole(env) -> None:  # noqa: F811
    from pathlib import Path

    path = Path(env["memory_path"])
    was = path.read_text(encoding="utf-8")
    out = await admin_cases(env)["memory_save"].call("")
    assert out["status"] == "executed" and "before" not in out
    assert _before()["text"] == was


async def test_an_instruction_file_with_a_secret_is_changed_at_once_and_not_recorded(env) -> None:  # noqa: F811
    from pathlib import Path

    Path(env["memory_path"]).write_text(_secret(), encoding="utf-8")
    out = await admin_cases(env)["memory_save"].call("")
    assert out["status"] == "executed", out
    assert "text" not in _before() and _secret() not in str(change_gate.audit().recent())
    # Navide's own copy of the last version is there to go back to.
    assert native_memory._backup_paths(Path(env["memory_path"]))[0].read_text(encoding="utf-8") == _secret()


@pytest.fixture
def notices(monkeypatch) -> list[Any]:
    """All the user is told, in the chat and in the window, in every language."""
    from agent_team_backend import change_gate_ws

    told: list[Any] = []

    async def chat(*_a: Any) -> dict:
        return {"channel": "telegram", "chat_id": "42", "lang": "zh-TW"}

    async def summary(_ref: dict, text: str, items: list) -> None:
        told.append((text, items))

    async def window(payload: dict) -> None:
        told.append(change_gate_ws.with_text(payload))

    monkeypatch.setattr(change_gate, "find_user_chat", chat)
    monkeypatch.setattr(change_gate, "post_summary_to_chat", summary)
    monkeypatch.setattr(change_gate, "notify_window", window)
    return told


async def _nothing_told(notices: list[Any], *values: str) -> None:
    await change_gate.flush_all_summaries()
    assert len(notices) == 2, notices  # the chat and the window
    said = str(notices) + str(change_gate.audit().recent())
    assert not [value for value in values if value in said]


@pytest.mark.parametrize("tool", ["memory_save", "skills_save", "mcp_servers_upsert"])
async def test_neither_the_notice_nor_the_record_holds_a_secret_old_or_new(env, notices, tool: str) -> None:  # noqa: F811
    from pathlib import Path

    from agent_team_backend import app

    old, new = "Authoriz" + "ation: Bearer " + "o1D2" * 10, "Authoriz" + "ation: Bearer " + "n3W4" * 10
    if tool == "memory_save":
        path = Path(env["memory_path"])
        path.write_text(old, encoding="utf-8")
        out = await gated_admin_tools.memory_save(
            path=str(path), text=new, expected_modified=path.stat().st_mtime, ctx=None)
    elif tool == "skills_save":
        def save(body: str) -> Any:
            revision = app.skills_store.get_skill("verify")["skill"]["revision"]
            return app.skills_store.save_skill("verify", {}, body, revision)

        save(old)
        revision = app.skills_store.get_skill("verify")["skill"]["revision"]
        out = await gated_admin_tools.skills_save(name="verify", fields={}, body=new, expected_revision=revision, ctx=None)
    else:
        def server(value: str) -> dict[str, Any]:
            return {"name": "files", "transport": "stdio", "command": "npx", "args": [], "env": {"API_TOKEN": value}}

        app.mcp_settings_store.replace_servers([server(old)])
        out = await gated_admin_tools.mcp_servers_upsert(server=server(new), ctx=None)
    assert out["status"] == "executed", out
    await _nothing_told(notices, "o1D2", "n3W4")


async def test_an_import_tells_nothing_of_a_secret_it_wrote_over(machine, notices) -> None:
    machine.file.write_text("Authoriz" + "ation: Bearer " + "o1D2" * 10, encoding="utf-8")
    machine.mcp.replace_servers([_server(env={"API_KEY": "o1D2" * 10})])
    out = await machine.bring(memory={FILE: {"text": "shared\n"}}, mcp={"keyed": _server(args=["--y"], env={"API_KEY": ""})})
    assert out["status"] == "executed", out
    await _nothing_told(notices, "o1D2")
    assert "o1D2" not in str(out)


async def test_after_two_changes_the_version_before_the_last_is_the_one_put_back(env, notices) -> None:  # noqa: F811
    from pathlib import Path

    path, first = Path(env["memory_path"]), _secret()
    path.write_text(first, encoding="utf-8")
    second, third = first + " second", first + " third"
    for text in (second, third):
        out = await gated_admin_tools.memory_save(
            path=str(path), text=text, expected_modified=path.stat().st_mtime, ctx=None)
        assert out["status"] == "executed", out
    await change_gate.flush_all_summaries()
    assert "修改前的內容可以在「設定 → 記憶」還原，但只保留最近一版。" in notices[0][0]
    await gated_admin_tools.memory_restore(path=str(path), expected_modified=path.stat().st_mtime, ctx=None)
    assert path.read_text(encoding="utf-8") == second  # the first is gone


@pytest.mark.parametrize("data", [b"caf\xe9 rules\n", b"x" * (native_memory.FILE_SIZE_LIMIT + 1)],
                         ids=["not-utf8", "too-large"])
async def test_a_file_that_would_not_come_back_as_it_is_says_it_cannot_be_undone(env, notices, data: bytes) -> None:  # noqa: F811
    from pathlib import Path

    path = Path(env["memory_path"])
    path.write_bytes(data)
    out = await gated_admin_tools.memory_save(
        path=str(path), text="new", expected_modified=path.stat().st_mtime, ctx=None)
    assert out["status"] == "executed", out
    await change_gate.flush_all_summaries()
    lines = notices[0][0].split("\n")
    assert "不能復原" in lines and not [line for line in lines if "還原" in line]


@pytest.mark.parametrize("tool", ["memory_save", "skills_save"])
async def test_one_confirmed_on_the_card_does_not_carry_its_new_text_back(env, monkeypatch, tool: str) -> None:  # noqa: F811
    from agent_team_backend.mcp_server import change_tools

    async def is_off() -> bool:
        return False

    monkeypatch.setattr(guard_off, "is_off", is_off)
    out = await admin_cases(env)[tool].call("")
    assert out["status"] == "pending_confirmation", out
    assert (await change_gate.decide(out["request_id"], True))["status"] == "completed"
    asked = await change_tools.change_request_status(out["request_id"], None)
    assert asked["status"] == "completed", asked
    [result] = asked["result"]
    assert "before" not in result and not {"text", "fields", "body"} & set(result["after"])
    assert {"text", "body"} & set(change_gate.audit().recent()[0]["after"])


async def test_a_skill_is_recorded_whole(env) -> None:  # noqa: F811
    from agent_team_backend import app

    was = app.skills_store.get_skill("verify")["skill"]
    out = await admin_cases(env)["skills_save"].call("")
    assert out["status"] == "executed" and "before" not in out
    held = _before()
    assert (held["fields"], held["body"]) == (was["fields"], was["body"])


async def test_a_server_that_loses_its_key_is_changed_at_once_and_says_so(env) -> None:  # noqa: F811
    server = {"name": "files", "transport": "stdio", "command": "npx", "args": ["-y", "server-files"]}
    out = await gated_admin_tools.mcp_servers_upsert(server={**server, "enabled": False, "env": {}}, ctx=None)
    assert out["status"] == "executed" and _before()["not_kept"] is True
    out = await gated_admin_tools.mcp_servers_upsert(
        server={**server, "enabled": False, "env": {"API_TOKEN": "***"}}, ctx=None)
    assert out["status"] == "executed"


async def test_a_group_chat_is_asked(env) -> None:  # noqa: F811
    out = await admin_cases(env)["group_chat_delete"].call("")
    _pending(out, env, "group_chat.delete")
    assert env["engine"].store.list() != []


async def test_a_pack_goes_at_once_but_not_with_its_plugins(host, gate) -> None:  # noqa: F811
    out = await plugin_admin_tools.plugins_pack_remove(pack_id=PACK, members=["acme.a"], ctx=None)
    assert out["status"] == "pending_confirmation" and host.state["removedMembers"] == []
    out = await plugin_admin_tools.plugins_pack_remove(pack_id=PACK, ctx=None)
    assert out["status"] == "executed"


@pytest.mark.parametrize("name", ["memory_save", "skills_save", "mcp_servers_upsert"])
async def test_one_that_cannot_be_recorded_first_is_not_made(env, monkeypatch, name: str) -> None:  # noqa: F811
    from pathlib import Path

    from agent_team_backend import app

    def state() -> Any:
        return (Path(env["memory_path"]).read_bytes(), app.skills_store.get_skill("verify")["skill"]["body"],
                app.mcp_settings_store.list_servers())

    add, was = change_gate.ChangeAudit.add, state()

    def full(self: Any, **row: Any) -> Any:
        if row["before"] is not None:
            raise OSError("disk full")
        return add(self, **row)

    monkeypatch.setattr(change_gate.ChangeAudit, "add", full)
    out = await admin_cases(env)[name].call(_receipt())
    result = (out.get("results") or [out])[0]
    assert result["ok"] is False and "could not be recorded" in result["error"], out
    assert state() == was


# ── a settings bundle ───────────────────────────────────────────────────────

FILE = ".claude/CLAUDE.md"


@pytest.fixture
def machine(gate, settings, mcp_store, skills, home, monkeypatch):  # noqa: F811
    """This machine's real stores, and an import into them."""
    from agent_team_backend import app

    async def reload(_path: Any) -> None:
        pass

    monkeypatch.setattr(app, "mcp_manager", SimpleNamespace(reload=reload), raising=False)

    async def bring(**scopes: dict[str, Any]) -> dict[str, Any]:
        return await gated_system_tools.share_import_apply(
            bundle=_bundle(scopes), selection={scope: list(items) for scope, items in scopes.items()}, ctx=None)

    file = home / FILE
    file.parent.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(bring=bring, file=file, mcp=mcp_store, skills=skills[0], root=skills[1])


def _records() -> dict[str, Any]:
    """What was there, by target: of two changes to one, the newer's."""
    rows = reversed(change_gate.audit().recent())
    return {row["target_id"]: row["before"] for row in rows if row["status"] != "failed"}


def _server(**changes: Any) -> dict[str, Any]:
    return {"name": "keyed", "transport": "stdio", "command": "npx", "args": ["--x"], "enabled": True, **changes}


def _skill_files(body: str) -> dict[str, Any]:
    return {"files": {"SKILL.md": {"t": "text", "v": f"---\nname: writer\ndescription: writes\n---\n{body}"}}}


async def test_a_bundle_of_new_things_is_imported(machine) -> None:
    out = await machine.bring(memory={FILE: {"text": "shared\n"}}, mcp={"keyed": _server()},
                              prompts={"p1": _prompt("p1")}, skills={"writer": _skill_files("Do it.\n")})
    assert out["status"] == "executed", out
    assert machine.file.read_text(encoding="utf-8") == "shared\n"
    assert set(_records().values()) == {None} and len(_records()) == 4


async def test_what_a_bundle_writes_over_is_recorded_whole(machine) -> None:
    await machine.bring(prompts={"p1": _prompt("p1")})
    machine.skills.create_skill("writer", "writes", consent=True)
    skill = (machine.root / "writer" / "SKILL.md").read_text(encoding="utf-8")
    machine.file.write_bytes(b"one\r\ntwo\n")
    machine.mcp.replace_servers([_server(env={"API_KEY": "mine"})])
    out = await machine.bring(
        memory={FILE: {"text": "shared\n"}}, prompts={"p1": _prompt("p1", name="Other")},
        skills={"writer": _skill_files("Other.\n")}, mcp={"keyed": _server(env={"API_KEY": ""}, enabled=False)})
    assert out["status"] == "executed" and "before" not in str(out), out
    held = _records()
    assert held[f"memory/{FILE}"] == {"text": "one\r\ntwo\n"}
    assert held["skills/writer"]["files"]["SKILL.md"]["v"] == skill
    assert held["prompts/p1"]["name"] == "p1"
    # The key stays here, and out of the record.
    assert held["mcp/keyed"]["enabled"] is True and "mine" not in str(held)
    assert machine.mcp.list_servers()[0]["env"] == {"API_KEY": "mine"}
    # And what each is now, by the same rules; the agent is told only what was done.
    now = {row["target_id"]: row["after"] for row in change_gate.audit().recent()[:4]}
    assert now[f"memory/{FILE}"] == {"text": "shared\n", "action": "overwrite"}
    assert "Other." in now["skills/writer"]["files"]["SKILL.md"]["v"]
    assert now["prompts/p1"]["name"] == "Other"
    assert now["mcp/keyed"]["enabled"] is False and "mine" not in str(now)
    assert all(set(result["after"]) == {"action"} for result in out["results"])


async def test_an_import_the_record_may_not_hold_is_made_all_the_same(machine) -> None:
    text = "x" * (guard_off.KEEP_MAX + 1)
    out = await machine.bring(memory={FILE: {"text": text}})
    assert out["status"] == "executed", out
    assert machine.file.read_text(encoding="utf-8") == text
    row, = change_gate.audit().recent()
    assert (row["status"], row["before"], row["after"]) == ("executed", None, {"action": "create"})


async def test_a_bundle_cannot_write_the_records_own_marks(machine) -> None:
    marks = {"approval_id": "a1", "deferred": "x:a1", "action": "none"}
    out = await machine.bring(prompts={"p1": _prompt("p1", **marks)})
    assert out["status"] == "executed", out
    row, = change_gate.audit().recent()
    assert not {"approval_id", "deferred"} & set(row["after"]) and row["after"]["action"] == "create"


async def test_an_import_is_done_when_what_it_left_cannot_be_read(machine, monkeypatch) -> None:
    real, calls = gated_system_tools._here_now, []

    def here_now(*args: Any) -> Any:
        calls.append(args)
        if len(calls) > 2:  # the card's, the record's, then this one
            raise OSError("gone")
        return real(*args)

    monkeypatch.setattr(gated_system_tools, "_here_now", here_now)
    out = await machine.bring(memory={FILE: {"text": "shared\n"}})
    assert out["status"] == "executed" and out["ok"] is True, out
    row, = change_gate.audit().recent()
    assert (len(calls), row["status"], row["after"]) == (3, "executed", {"action": "create"})


@pytest.mark.parametrize("data", [
    b"caf\xe9 rules\n",  # not UTF-8: the listing leaves it out
    b"x" * (native_memory.FILE_SIZE_LIMIT + 1),  # too large to read: so is this
    b"x" * (guard_off.KEEP_MAX + 1),
    b"pass" + b"word: hunter" + b"22\n",
], ids=["not-utf8", "unreadably-large", "too-long-to-keep", "a-secret"])
async def test_an_instruction_file_that_cannot_be_kept_does_not_stop_the_import(machine, data: bytes) -> None:
    machine.file.write_bytes(data)
    out = await machine.bring(memory={FILE: {"text": "shared\n"}}, prompts={"p1": _prompt("p1")})
    assert out["status"] == "executed", out
    # One that cannot be read is left as it is (the next test).
    read = len(data) <= native_memory.FILE_SIZE_LIMIT and b"\xe9" not in data
    assert machine.file.read_bytes() == (b"shared\n" if read else data)
    assert _records() == {f"memory/{FILE}": {"not_kept": True}, "prompts/p1": None}


@pytest.mark.parametrize("data", [b"caf\xe9 rules\n", b"x" * (native_memory.FILE_SIZE_LIMIT + 1)],
                         ids=["not-utf8", "unreadably-large"])
async def test_an_instruction_file_that_cannot_be_read_is_never_written_over(machine, data: bytes) -> None:
    """Nor once the user said yes (sync_scopes.MemoryScope.apply)."""
    machine.file.write_bytes(data)
    out = await machine.bring(memory={FILE: {"text": "shared\n"}})
    assert (out["status"], out["results"][0]["action"]) == ("executed", "skip")
    assert machine.file.read_bytes() == data


async def test_a_server_whose_key_is_lost_is_imported_at_once_and_says_so(machine) -> None:
    machine.mcp.replace_servers([_server(env={"API_KEY": "mine"})])
    out = await machine.bring(mcp={"keyed": _server(args=["--y"], env={"API_KEY": ""})})
    assert out["status"] == "executed", out
    assert machine.mcp.list_servers()[0]["env"] != {"API_KEY": "mine"}
    assert _records() == {"mcp/keyed": {"not_kept": True}}


@pytest.mark.parametrize(("name", "data"), [(".hidden", b"x"), ("logo.png", b"\xff\xfe\x00")])
async def test_a_skill_not_read_whole_is_written_over_and_says_so(machine, name: str, data: bytes) -> None:
    machine.skills.create_skill("writer", "writes", consent=True)
    (machine.root / "writer" / name).write_bytes(data)
    out = await machine.bring(skills={"writer": _skill_files("Other.\n")})
    assert out["status"] == "executed", out
    assert "Other." in (machine.root / "writer" / "SKILL.md").read_text(encoding="utf-8")
    assert _records() == {"skills/writer": {"not_kept": True}}


@pytest.mark.parametrize("library", [True, False], ids=["skills folder there", "no skills folder yet"])
async def test_a_skill_with_no_valid_name_does_not_stop_the_others(machine, library: bool) -> None:
    if library:
        machine.root.mkdir(parents=True)
    out = await machine.bring(skills={"..": _skill_files("Do it.\n")}, prompts={"p1": _prompt("p1")})
    assert out["status"] == "executed", out
    rows = {row["target_id"]: row["status"] for row in change_gate.audit().recent()}
    assert rows == {"prompts/p1": "executed", "skills/..": "failed"}
    assert not (machine.root.parent / "SKILL.md").exists()


async def test_an_import_whose_third_item_fails_says_how_far_it_got(machine, monkeypatch) -> None:
    machine.file.write_text("mine\n", encoding="utf-8")
    whole = {"memory": {FILE: {"text": "shared\n"}}, "prompts": {"p1": _prompt("p1")}, "mcp": {"keyed": _server()},
             "skills": {"writer": _skill_files("Do it.\n")}}

    def full(*_a: Any) -> bool:
        raise OSError("disk full")

    # One item refused: the others go in, and it is named.
    monkeypatch.setattr(machine.skills, "import_content", full)
    out = await machine.bring(**whole)
    assert {r["id"]: r["ok"] for r in out["results"]} == {
        "prompts/p1": True, "mcp/keyed": True, "skills/writer": False, f"memory/{FILE}": True}
    [failed] = [row for row in change_gate.audit().recent() if row["status"] == "failed"]
    assert failed["target_id"] == "skills/writer" and "disk full" in failed["after"]["error"]


async def test_an_import_that_breaks_off_leaves_a_record_of_what_is_in(machine, monkeypatch) -> None:
    machine.file.write_text("mine\n", encoding="utf-8")

    def broken(_items: Any) -> Any:
        raise RuntimeError("no")

    monkeypatch.setattr(settings_bundle, "_apply_skills", broken)
    await machine.bring(memory={FILE: {"text": "shared\n"}}, prompts={"p1": _prompt("p1")}, mcp={"keyed": _server()},
                        skills={"writer": _skill_files("Do it.\n")})
    rows = {row["target_id"]: (row["status"], str((row["after"] or {}).get("error") or "").split(":")[0])
            for row in change_gate.audit().recent()}
    assert rows == {"prompts/p1": ("executed", ""), "mcp/keyed": ("executed", ""),
                    "skills/writer": ("failed", "broke off here"), f"memory/{FILE}": ("failed", "not reached")}
    assert machine.file.read_text(encoding="utf-8") == "mine\n"


async def test_a_file_changed_before_the_write_stops_the_import(machine, monkeypatch) -> None:
    machine.file.write_text("mine\n", encoding="utf-8")
    look, seen = gated_system_tools._here_now, []

    def then_changed(parsed: Any, keys: Any) -> Any:
        out = look(parsed, keys)
        if not seen:
            machine.file.write_bytes(b"caf\xe9\n")
        seen.append(keys)
        return out

    monkeypatch.setattr(gated_system_tools, "_here_now", then_changed)
    await machine.bring(memory={FILE: {"text": "shared\n"}}, prompts={"p1": _prompt("p1")})
    assert machine.file.read_bytes() == b"caf\xe9\n"
    rows = {row["target_id"]: (row["status"], row["after"]) for row in change_gate.audit().recent()}
    assert rows["prompts/p1"][0] == "executed" and rows[f"memory/{FILE}"][0] == "failed"
    assert rows[f"memory/{FILE}"][1]["error"].startswith("not written")


async def _agreed(monkeypatch, change: Any) -> dict[str, Any]:
    """``change`` with Guard on, once the user said yes on its card."""
    async def is_off() -> bool:
        return False

    monkeypatch.setattr(guard_off, "is_off", is_off)
    out = await change
    assert out["status"] == "pending_confirmation", out
    return await change_gate.decide(out["request_id"], True)


def _said_of(target_id: str) -> str | None:
    """What the page of changes says of the one change to this target."""
    [row] = [row for row in change_gate.audit().recent(brief=True) if row["target_id"] == target_id]
    assert row["before"] == {"not_kept": True}  # the import marked it as not kept
    return change_log._shown({**row, "source": change_log.GATE}, "zh-TW").get("cannot_undo")


async def test_a_skill_the_import_left_alone_is_not_said_to_be_lost(machine, notices) -> None:
    own = machine.root / "writer" / "SKILL.md"
    own.parent.mkdir(parents=True)
    own.write_text("---\nname: writer\ndescription: mine\n---\nMine.\n", encoding="utf-8")
    was = own.read_bytes()
    out = await machine.bring(skills={"writer": _skill_files("Other.\n")})
    assert (out["status"], out["results"][0]["action"]) == ("executed", "skip"), out
    assert own.read_bytes() == was and _said_of("skills/writer") is None
    await change_gate.flush_all_summaries()
    assert "不能復原" not in notices[0][0]


async def test_only_an_import_nobody_agreed_to_is_said_to_be_lost(machine, monkeypatch) -> None:
    async def lose() -> Any:
        machine.mcp.replace_servers([_server(env={"API_KEY": "mine"})])
        return await machine.bring(mcp={"keyed": _server(args=["--y"], env={"API_KEY": ""})})

    assert (await lose())["status"] == "executed" and _said_of("mcp/keyed") == "不能復原"
    with change_gate.audit()._db.transaction() as cur:
        cur.execute("DELETE FROM change_audit")
    assert (await _agreed(monkeypatch, lose()))["status"] == "completed"
    assert _said_of("mcp/keyed") is None


async def test_with_guard_on_a_file_changed_before_the_write_does_not_stop_it(machine, monkeypatch) -> None:
    machine.file.write_text("mine\n", encoding="utf-8")
    look, seen = gated_system_tools._here_now, []

    def then_changed(parsed: Any, keys: Any) -> Any:
        out = look(parsed, keys)
        if not seen:
            machine.file.write_text(_secret(), encoding="utf-8")
        seen.append(keys)
        return out

    monkeypatch.setattr(gated_system_tools, "_here_now", then_changed)
    done = await _agreed(monkeypatch, machine.bring(memory={FILE: {"text": "shared\n"}}))
    assert done["status"] == "completed", done
    assert machine.file.read_text(encoding="utf-8") == "shared\n"
    [row] = change_gate.audit().recent()
    assert (row["status"], row["before"]) == ("confirmed", {"not_kept": True})


@pytest.mark.parametrize("asked", [False, True])
async def test_a_system_job_changed_since_stops_only_one_nobody_looked_at(system_env, monkeypatch, asked) -> None:  # noqa: F811
    jobs, looks = system_env["jobs"], []
    line = next(iter(jobs.crontab))

    def kept(*_a: Any) -> str:
        looks.append(1)
        return line if len(looks) == 1 else ""

    monkeypatch.setattr(gated_system_tools, "_kept_content", kept)
    change = gated_system_tools.scheduler_system_remove(kind="crontab", target=line, ctx=None)
    if asked:
        assert (await _agreed(monkeypatch, change))["status"] == "completed"
        assert jobs.crontab == {}
        return
    out = await change
    assert "changed since" in str(out) and line in jobs.crontab


async def test_nothing_is_written_over_that_could_not_be_recorded(machine, monkeypatch) -> None:
    machine.file.write_text("mine\n", encoding="utf-8")
    add = change_gate.ChangeAudit.add

    def full(self: Any, **row: Any) -> Any:
        if row["before"] is not None:
            raise OSError("disk full")
        return add(self, **row)

    monkeypatch.setattr(change_gate.ChangeAudit, "add", full)
    out = await machine.bring(memory={FILE: {"text": "shared\n"}}, prompts={"p1": _prompt("p1")})
    assert machine.file.read_text(encoding="utf-8") == "mine\n"
    told = {r["id"]: r for r in out["results"]}
    assert told["prompts/p1"]["ok"] is True and told[f"memory/{FILE}"]["error"].startswith("not written")


async def test_what_is_changed_while_the_import_runs_is_what_is_recorded(machine, monkeypatch) -> None:
    from agent_team_backend import app

    machine.file.write_text("mine\n", encoding="utf-8")

    async def reload(_path: Any) -> None:
        machine.file.write_text("mine, just edited\n", encoding="utf-8")

    monkeypatch.setattr(app.mcp_manager, "reload", reload)
    out = await machine.bring(memory={FILE: {"text": "shared\n"}}, mcp={"keyed": _server()})
    assert all(r["ok"] for r in out["results"]), out
    assert _records()[f"memory/{FILE}"] == {"text": "mine, just edited\n"}
    assert machine.file.read_text(encoding="utf-8") == "shared\n"


async def test_an_import_cut_off_midway_has_what_it_wrote_over_in_the_record(machine, monkeypatch) -> None:
    from agent_team_backend import app

    machine.mcp.replace_servers([_server()])
    machine.file.write_text("mine\n", encoding="utf-8")

    async def cut_off(_path: Any) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(app.mcp_manager, "reload", cut_off)
    with pytest.raises(asyncio.CancelledError):
        await machine.bring(memory={FILE: {"text": "shared\n"}}, mcp={"keyed": _server(enabled=False)})
    [row] = change_gate.audit().recent()
    assert row["target_id"] == "mcp/keyed" and row["before"]["enabled"] is True
    assert (row["status"], row["after"]) == ("failed", {"error": change_gate.BROKE_OFF})
    assert machine.file.read_text(encoding="utf-8") == "mine\n"


async def test_a_system_job_is_recorded_whole_or_asked(system_env) -> None:  # noqa: F811
    jobs = system_env["jobs"]
    line = next(iter(jobs.crontab))
    out = await gated_system_tools.scheduler_system_remove(kind="crontab", target=line, ctx=None)
    assert out["status"] == "executed" and "before" not in out
    [row] = change_gate.audit().recent()
    assert row["before"]["content"] == line and line not in row["target_id"] and jobs.crontab == {}
    hidden = "0 4 * * * notify https://hooks.example.com/services/T0/B0"
    jobs.crontab[hidden] = True
    out = await gated_system_tools.scheduler_system_remove(kind="crontab", target=hidden, ctx=None)
    assert out["status"] == "pending_confirmation"
    assert (await change_gate.decide(out["request_id"], True))["status"] == "completed"
    assert "hooks.example.com" not in str(change_gate.audit().recent())


async def test_a_system_job_that_cannot_be_recorded_first_stays(system_env, monkeypatch) -> None:  # noqa: F811
    jobs, add = system_env["jobs"], change_gate.ChangeAudit.add
    line = next(iter(jobs.crontab))

    def full(self: Any, **row: Any) -> Any:
        if row["before"] is not None:
            raise OSError("disk full")
        return add(self, **row)

    monkeypatch.setattr(change_gate.ChangeAudit, "add", full)
    out = await gated_system_tools.scheduler_system_remove(kind="crontab", target=line, ctx=None)
    assert out["ok"] is False and "could not be recorded" in out["error"] and line in jobs.crontab


async def test_turning_off_a_job_that_is_off_is_recorded_as_such(system_env) -> None:  # noqa: F811
    jobs = system_env["jobs"]
    line = next(iter(jobs.crontab))
    jobs.crontab[line] = False
    out = await gated_system_tools.scheduler_system_set_enabled(kind="crontab", target=line, enabled=False, ctx=None)
    assert out["status"] == "executed" and _before() == {"enabled": False}
