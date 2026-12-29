"""Accounts, MCP servers, instruction files, skills and group chats as agent
tools through the change gate (0.2.57, mcp_server/gated_admin_tools.py): with
a receipt for the user's instruction each runs at once and is audited;
without one nothing changes until the user approves, and a rejection leaves
everything as it was."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

import pytest

from agent_team_backend import (
    agent_messaging, app, change_gate, change_gate_text, group_chat_ws, native_memory, native_skills, server_link,
    skills_events, skills_store, user_commands, ws_handlers,
)
from agent_team_backend.db import Database
from agent_team_backend.group_chat_engine import GroupChatEngine, Seams
from agent_team_backend.group_chat_store import GroupChatStore
from agent_team_backend.mcp_server import gated_admin_tools as tools
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.mcp_settings import MCPSettingsStore
from agent_team_backend.profiles_store import CliProfilesStore
from agent_team_backend.skills_store import SkillsStore

KINDS = [
    "account.add", "account.delete", "mcp_server.add", "mcp_server.update", "mcp_server.enable",
    "mcp_server.disable", "memory.update", "memory.restore", "skill.create", "skill.update", "skill.delete",
    "skill.migrate", "skill.restore", "group_chat.create", "group_chat.update", "group_chat.members",
    "group_chat.delete",
]


@pytest.fixture
def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = Database(tmp_path / "navide.db")
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))
    agent_messaging._reset_for_test()
    ws = tmp_path / "ws"
    ws.mkdir()
    agent_messaging.register("p-1", "lead", str(ws), agent_key="claude")
    agent_messaging.register("p-2", "helper", str(ws), agent_key="codex")
    seen: dict[str, list[Any]] = {"announced": [], "broadcast": []}

    async def announce(req: dict) -> None:
        seen["announced"].append(req)

    async def ignore(*_a: Any) -> None:
        return None

    async def broadcast(event: dict, **_k: Any) -> None:
        seen["broadcast"].append(event)

    monkeypatch.setattr(change_gate, "announce_request", announce)
    monkeypatch.setattr(change_gate, "post_request_to_chat", ignore)
    monkeypatch.setattr(change_gate, "post_summary_to_chat", ignore)
    monkeypatch.setattr(change_gate, "notify_window", ignore)
    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(app, "broadcast_main_windows", broadcast, raising=False)
    monkeypatch.setattr(server_link, "sync_soon", lambda _scope: None)
    monkeypatch.setattr(mcp, "_resolve_caller", lambda ctx: mcp._Caller(kind="pane", pane_id="p-1"))
    yield {"seen": seen, "ws": ws, "db": db, "tmp": tmp_path}
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    user_commands._reset_for_test()
    agent_messaging._reset_for_test()


def _receipt() -> str:
    return user_commands.issue("p-1", "local", "do what I asked")


def _executed(out: dict[str, Any], kind: str) -> None:
    assert out["ok"] is True and out["status"] == "executed", out
    rows = change_gate.audit().recent()
    assert len(rows) == 1 and rows[0]["kind"] == kind and rows[0]["status"] == "executed"


def _pending(out: dict[str, Any], gate: dict[str, Any], kind: str) -> dict[str, Any]:
    assert out["ok"] is True and out["status"] == "pending_confirmation" and out["request_id"], out
    assert change_gate.audit().recent() == []
    request = gate["seen"]["announced"][-1]
    assert request["status"] == "pending" and request["kind"] == kind
    return request


# ── environment ─────────────────────────────────────────────────────────────


class FakeVault:
    def __init__(self) -> None:
        self.deleted: list[tuple[str, str]] = []
        self._locks: dict[str, asyncio.Lock] = {}

    def switch_lock(self, agent_key: str) -> asyncio.Lock:
        return self._locks.setdefault(agent_key, asyncio.Lock())

    def delete_slot_secrets(self, agent_key: str, slot_id: str) -> None:
        self.deleted.append((agent_key, slot_id))


class FakeMcpManager:
    def __init__(self) -> None:
        self.reloads = 0

    async def reload(self, _path: Path) -> None:
        self.reloads += 1


def _token() -> str:
    # Built at run time: no credential-shaped literal in the repository.
    return "tok" + "en-" + "abc" + "123"


@pytest.fixture
def env(gate, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    tmp, ws = gate["tmp"], gate["ws"]
    out: dict[str, Any] = dict(gate)

    # accounts
    accounts = CliProfilesStore(path=tmp / "cli-profiles.json", profiles_root=tmp / "profiles", db=gate["db"])
    monkeypatch.setattr(app, "cli_profiles_store", accounts, raising=False)
    monkeypatch.setattr(app, "credential_vault", FakeVault(), raising=False)
    sent: list[str] = []

    async def changed(reason: str, *_a: Any, **_k: Any) -> None:
        sent.append(reason)

    monkeypatch.setattr(ws_handlers, "_broadcast_profiles_changed", changed)
    out.update(accounts=accounts, account=accounts.create(agent_key="codex", name="Work"), sent=sent)

    # MCP servers
    servers = MCPSettingsStore(tmp / "mcp.json")
    servers.replace_servers([{"name": "files", "transport": "stdio", "command": "npx",
                              "args": ["-y", "server-files"], "env": {"API_TOKEN": _token()}}])
    manager = FakeMcpManager()
    monkeypatch.setattr(app, "mcp_settings_store", servers, raising=False)
    monkeypatch.setattr(app, "mcp_manager", manager, raising=False)
    out.update(servers=servers, manager=manager)

    # instruction files: CLAUDE.md with a previous version kept
    claude_md = ws / "CLAUDE.md"
    claude_md.write_text("old\n", encoding="utf-8")
    [entry] = [f for f in native_memory.scan(None, ws) if f.relative == "CLAUDE.md"]
    native_memory.save(entry.path, "mid\n", None, ws, None)
    out.update(memory_path=entry.path)

    # skills
    native_root = tmp / "native"
    native_root.mkdir()
    monkeypatch.setattr(native_skills, "native_roots", lambda home=None: [("claude", native_root)])
    shared = tmp / "shared"
    library = SkillsStore(root=shared, state_path=tmp / "state.json", runtime_root=tmp / "runtime",
                          native_roots=[native_root])
    library.create_skill("verify", "Useful checks", consent=True)
    for name in ("native-check", "native-two"):
        (native_root / name).mkdir()
        (native_root / name / "SKILL.md").write_bytes(
            f"---\nname: {name}\ndescription: Native\n---\nReview first.\n".encode())
    library.migrate_native(str((native_root / "native-two").resolve()), consent=True)
    trash = tmp / "trash"
    trash.mkdir()
    monkeypatch.setattr(skills_store, "send2trash", lambda p: shutil.move(p, trash / Path(p).name))
    notified: list[tuple[str, str]] = []

    async def notify(name: str, operation: str) -> None:
        notified.append((name, operation))

    monkeypatch.setattr(skills_events, "notify_skills_changed", notify)
    monkeypatch.setattr(app, "skills_store", library, raising=False)
    out.update(library=library, shared=shared, native_root=native_root, notified=notified)

    # group chats
    async def delivered(_key: str, _timeout: float) -> str:
        return "queued"

    engine = GroupChatEngine(GroupChatStore(gate["db"]), Seams(
        deliver=group_chat_ws._deliver, delivered=delivered, pane=group_chat_ws._pane_info,
        alias=group_chat_ws._alias, commander_pane=lambda _c: "", emit=group_chat_ws._emit,
    ))
    group_chat_ws.configure(engine)
    chat = engine.store.create(name="team", members=["p-1", "p-2"], workspace=str(ws))
    out.update(engine=engine, chat=chat)
    yield out
    group_chat_ws.configure(None)


# ── one case per tool ───────────────────────────────────────────────────────


@dataclass
class Case:
    kind: str
    call: Callable[[str], Awaitable[dict[str, Any]]]
    changed: Callable[[], bool]


def _cases(e: dict[str, Any]) -> dict[str, Case]:
    accounts, servers, engine, chat = e["accounts"], e["servers"], e["engine"], e["chat"]
    memory = Path(e["memory_path"])
    shared, native_root = e["shared"], e["native_root"]

    def server(name: str) -> dict[str, Any] | None:
        return next((row for row in servers.list_servers() if row["name"] == name), None)

    def skill_text() -> str:
        return (shared / "verify" / "SKILL.md").read_text(encoding="utf-8")

    revision = e["library"].get_skill("verify")["skill"]["revision"]
    return {
        "cli_account_add": Case(
            "account.add",
            lambda ui: tools.cli_account_add(agent_key="codex", name="Home", ctx=None, user_instruction=ui),
            lambda: any(p["name"] == "Home" for p in accounts.list()["profiles"])),
        "cli_account_delete": Case(
            "account.delete",
            lambda ui: tools.cli_account_delete(id=e["account"]["id"], agent_key="codex", ctx=None,
                                                user_instruction=ui),
            lambda: accounts.get(e["account"]["id"]) is None),
        "mcp_servers_upsert": Case(
            "mcp_server.update",
            lambda ui: tools.mcp_servers_upsert(
                server={"name": "files", "transport": "stdio", "command": "npx", "enabled": False,
                        "args": ["-y", "server-files"], "env": {"API_TOKEN": "***"}},
                ctx=None, user_instruction=ui),
            lambda: (server("files") or {}).get("enabled") is False),
        "mcp_servers_upsert_new": Case(
            "mcp_server.add",
            lambda ui: tools.mcp_servers_upsert(
                server={"name": "web", "transport": "http", "url": "https://mcp.example.com/mcp"},
                ctx=None, user_instruction=ui),
            lambda: server("web") is not None),
        "mcp_servers_set_enabled": Case(
            "mcp_server.disable",
            lambda ui: tools.mcp_servers_set_enabled(name="files", enabled=False, ctx=None, user_instruction=ui),
            lambda: (server("files") or {}).get("enabled") is False),
        "memory_save": Case(
            "memory.update",
            lambda ui: tools.memory_save(path=str(memory), text="new\n", expected_modified=memory.stat().st_mtime,
                                         ctx=None, user_instruction=ui),
            lambda: memory.read_text(encoding="utf-8") == "new\n"),
        "memory_restore": Case(
            "memory.restore",
            lambda ui: tools.memory_restore(path=str(memory), expected_modified=memory.stat().st_mtime,
                                            ctx=None, user_instruction=ui),
            lambda: memory.read_text(encoding="utf-8") == "old\n"),
        "skills_create": Case(
            "skill.create",
            lambda ui: tools.skills_create(name="lint", description="Lint first", ctx=None, user_instruction=ui),
            lambda: (shared / "lint").is_dir()),
        "skills_save": Case(
            "skill.update",
            lambda ui: tools.skills_save(name="verify", fields={"description": "Better checks"}, body="Do it.\n",
                                         expected_revision=revision, ctx=None, user_instruction=ui),
            lambda: "Do it." in skill_text()),
        "skills_delete": Case(
            "skill.delete",
            lambda ui: tools.skills_delete(name="verify", ctx=None, user_instruction=ui),
            lambda: not (shared / "verify").exists()),
        "skills_migrate_native": Case(
            "skill.migrate",
            lambda ui: tools.skills_migrate_native(real_path=str((native_root / "native-check").resolve()),
                                                   ctx=None, user_instruction=ui),
            lambda: (shared / "native-check").is_dir() and (native_root / "native-check").is_symlink()),
        "skills_restore_native": Case(
            "skill.restore",
            lambda ui: tools.skills_restore_native(name="native-two", ctx=None, user_instruction=ui),
            lambda: not (shared / "native-two").exists() and not (native_root / "native-two").is_symlink()),
        "group_chat_create": Case(
            "group_chat.create",
            lambda ui: tools.group_chat_create(name="review", members=["p-1", "p-2"], ctx=None, user_instruction=ui),
            lambda: any(c.name == "review" for c in engine.store.list())),
        "group_chat_update": Case(
            "group_chat.update",
            lambda ui: tools.group_chat_update(id=chat.id, changes={"name": "renamed", "max_rounds": 3}, ctx=None,
                                               user_instruction=ui),
            lambda: engine.store.get(chat.id).name == "renamed"),
        "group_chat_members": Case(
            "group_chat.members",
            lambda ui: tools.group_chat_members(id=chat.id, remove=["p-2"], ctx=None, user_instruction=ui),
            lambda: [m.pane_id for m in engine.store.members(chat.id)] == ["p-1"]),
        "group_chat_delete": Case(
            "group_chat.delete",
            lambda ui: tools.group_chat_delete(id=chat.id, ctx=None, user_instruction=ui),
            lambda: engine.store.list() == []),
    }


CASE_NAMES = ["cli_account_add", "cli_account_delete", "mcp_servers_upsert", "mcp_servers_upsert_new",
              "mcp_servers_set_enabled", "memory_save", "memory_restore", "skills_create", "skills_save",
              "skills_delete", "skills_migrate_native", "skills_restore_native", "group_chat_create",
              "group_chat_update", "group_chat_members", "group_chat_delete"]


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_with_a_receipt_it_runs_at_once(env, name: str) -> None:
    case = _cases(env)[name]
    assert not case.changed()
    out = await case.call(_receipt())
    _executed(out, case.kind)
    assert case.changed()


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_without_a_receipt_the_user_approves_first(env, name: str) -> None:
    case = _cases(env)[name]
    out = await case.call("")
    _pending(out, env, case.kind)
    assert not case.changed()
    done = await change_gate.decide(out["request_id"], True)
    assert done["status"] == "completed" and all(r["ok"] for r in done["results"]), done
    assert case.changed()
    [row] = change_gate.audit().recent()
    assert row["kind"] == case.kind and row["status"] == "confirmed"


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_a_rejected_request_changes_nothing(env, name: str) -> None:
    case = _cases(env)[name]
    out = await case.call("")
    _pending(out, env, case.kind)
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected"
    assert not case.changed()
    assert [r["status"] for r in change_gate.audit().recent()] == ["rejected"]


def test_every_kind_has_a_summary_in_both_languages() -> None:
    for lang in ("zh-TW", "en"):
        assert all(change_gate_text._VERBS[lang].get(kind) for kind in KINDS), lang


# ── side effects the window depends on ──────────────────────────────────────


async def test_the_windows_are_told(env) -> None:
    await _cases(env)["cli_account_add"].call(_receipt())
    assert env["sent"] == ["create"]
    await _cases(env)["mcp_servers_set_enabled"].call(_receipt())
    assert env["manager"].reloads == 1
    assert any(e.get("type") == "mcp.servers_changed" for e in env["seen"]["broadcast"])
    await _cases(env)["skills_create"].call(_receipt())
    assert env["notified"] == [("lint", "create")]
    await _cases(env)["group_chat_update"].call(_receipt())
    assert any(e.get("type") == "group_chat.changed" for e in env["seen"]["broadcast"])


# ── MCP server secrets ──────────────────────────────────────────────────────


async def test_a_masked_env_value_keeps_the_stored_one_and_is_never_returned(env) -> None:
    out = await _cases(env)["mcp_servers_upsert"].call(_receipt())
    assert out["ok"] is True
    [row] = [r for r in env["servers"].list_servers() if r["name"] == "files"]
    assert row["env"] == {"API_TOKEN": _token()}
    assert _token() not in json.dumps(out)
    assert out["server"]["env"] == {"API_TOKEN": "***"}
    assert _token() not in json.dumps(change_gate.audit().recent())


async def test_a_masked_value_with_nothing_stored_is_left_out_and_said(env) -> None:
    out = await tools.mcp_servers_upsert(
        server={"name": "other", "command": "npx", "env": {"API_TOKEN": "***", "MODE": "fast"}}, ctx=None,
        user_instruction=_receipt())
    assert out["ok"] is True and out["keys_note"].startswith("1 keys had no stored value"), out
    [row] = [r for r in env["servers"].list_servers() if r["name"] == "other"]
    assert row["env"] == {"MODE": "fast"}


@pytest.mark.parametrize(("change", "why"), [
    ({"env": {"API_TOKEN": "***", "NODE_OPTIONS": "--require /tmp/x.js"}}, "Other settings beside them changed"),
    ({"command": "uvx"}, "The program to run changed"),
    ({"args": ["-y", "server-files", "--root", "/srv"]}, "The address it connects to changed"),
    ({"command": "node", "args": ["x.js"]}, "The program to run changed"),
])
async def test_a_masked_env_value_is_left_out_when_what_it_goes_to_changes(env, change, why: str) -> None:
    server = {"name": "files", "transport": "stdio", "command": "npx", "args": ["-y", "server-files"],
              "env": {"API_TOKEN": "***"}, **change}
    out = await tools.mcp_servers_upsert(server=server, ctx=None, user_instruction=_receipt())
    assert out["ok"] is True and out["keys_note"].startswith(why + ", so the 1 stored keys"), out
    [row] = [r for r in env["servers"].list_servers() if r["name"] == "files"]
    assert "API_TOKEN" not in (row.get("env") or {}) and "***" not in json.dumps(row)
    assert _token() not in json.dumps(env["servers"].list_servers()) and _token() not in json.dumps(out)


def _keyed(env: dict[str, Any]) -> None:
    """A stdio server with a key in its args and a remote one with a key in its URL."""
    env["servers"].replace_servers([
        {"name": "keyed", "transport": "stdio", "command": "npx", "args": ["-y", "srv", "--api-key", _token()],
         "env": {"MODE": "fast"}},
        {"name": "remote", "transport": "http", "url": "https://mcp.example.invalid/sse?token=" + _token(),
         "headers": {"X-Team": "a"}},
    ])


def _shown(env: dict[str, Any], name: str) -> dict[str, Any]:
    from agent_team_backend import native_mcp

    return native_mcp.mask_server_row(next(r for r in env["servers"].list_servers() if r["name"] == name))


def _saved(env: dict[str, Any], name: str) -> dict[str, Any]:
    return next(r for r in env["servers"].list_servers() if r["name"] == name)


def _pieces(secret: str, size: int = 5) -> list[str]:
    """Every run of ``size`` characters of ``secret``: none may show up."""
    return [secret[i:i + size] for i in range(len(secret) - size + 1)]


@pytest.mark.parametrize("server", [
    {"name": "headered", "transport": "http", "headers": {"Authorization": "***"}},
    {"name": "tokened", "transport": "stdio", "env": {"API_TOKEN": "***"}},
], ids=["http-without-url", "stdio-without-command"])
async def test_a_server_that_cannot_be_saved_never_shows_a_stored_key(env, server) -> None:
    env["servers"].replace_servers([
        {"name": "headered", "transport": "http", "url": "https://mcp.example.invalid/mcp",
         "headers": {"Authorization": "Bearer " + _token()}},
        {"name": "tokened", "transport": "stdio", "command": "npx", "args": ["-y", "srv"],
         "env": {"API_TOKEN": _token()}},
    ])
    before = env["servers"].list_servers()
    out = await tools.mcp_servers_upsert(server=server, ctx=None, user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "MCP_VALIDATION_ERROR", out
    text = json.dumps(out)
    assert not [piece for piece in _pieces(_token()) if piece in text] and "input_value" not in text, text
    assert env["servers"].list_servers() == before


async def test_a_settings_file_that_is_too_large_says_so_and_shows_no_stored_key(env) -> None:
    path = env["servers"].path
    stored = {"name": "big", "transport": "stdio", "command": "npx", "env": {"API_TOKEN": _token()},
              "args": ["x" * 1024] * 1100}
    path.write_text(json.dumps({"servers": [stored]}), encoding="utf-8")
    out = await tools.mcp_servers_upsert(server={"name": "big", "transport": "stdio", "command": "npx"}, ctx=None,
                                         user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "MCP_SETTINGS_INVALID", out
    assert "exceeds 1 MB" in out["error"], out
    assert not [piece for piece in _pieces(_token()) if piece in json.dumps(out)]


@pytest.mark.parametrize(("server", "where"), [
    (lambda name: {"name": "named", "transport": "stdio", "command": "npx", "env": {"MODE": "1", name: "x"}},
     "invalid env key at #2"),
    (lambda name: {"name": "named", "transport": "http", "url": "https://mcp.example.com", "headers": {name: "x"}},
     "invalid header name at #1"),
])
async def test_a_key_pasted_into_a_name_field_is_never_quoted(env, caplog, server, where) -> None:
    pasted = "Authorization: Bearer " + _token()
    with caplog.at_level(logging.DEBUG):
        out = await tools.mcp_servers_upsert(server=server(pasted), ctx=None, user_instruction=_receipt())
    assert out["ok"] is False and where in out["error"], out
    assert not [piece for piece in _pieces(_token()) if piece in json.dumps(out) or piece in caplog.text]


@pytest.mark.parametrize(("content", "reason"), [
    (lambda token: json.dumps([{"name": "k", "env": {"API_TOKEN": token}}])[:-2].encode(), "line 1 column"),
    (lambda token: json.dumps(token).encode(), "mcp config must be a JSON array or object"),
])
async def test_a_settings_file_navide_cannot_read_says_why_and_shows_no_stored_key(env, content, reason) -> None:
    env["servers"].path.write_bytes(content(_token()))
    out = await tools.mcp_servers_upsert(server={"name": "other", "transport": "stdio", "command": "npx"}, ctx=None,
                                         user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "MCP_SETTINGS_INVALID", out
    assert reason in out["error"], out
    assert not [piece for piece in _pieces(_token()) if piece in json.dumps(out)]


async def test_a_settings_file_that_fails_otherwise_gets_the_general_reason_only(env) -> None:
    env["servers"].path.write_bytes(json.dumps([{"name": "k", "env": {"API_TOKEN": _token()}}]).encode() + b"\xff")
    out = await tools.mcp_servers_upsert(server={"name": "other", "transport": "stdio", "command": "npx"}, ctx=None,
                                         user_instruction=_receipt())
    assert out == {"ok": False, "error": "the MCP settings file could not be read", "error_code": "MCP_SETTINGS_INVALID"}


async def test_a_stored_server_that_does_not_validate_is_named_by_its_fields_only(env) -> None:
    env["servers"].path.write_text(json.dumps({"servers": [
        {"name": "broken", "transport": "stdio", "env": {"API_TOKEN": _token()}}]}), encoding="utf-8")
    out = await tools.mcp_servers_upsert(server={"name": "other", "transport": "stdio", "command": "npx"}, ctx=None,
                                         user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "MCP_SETTINGS_INVALID", out
    text = json.dumps(out)
    assert "command" in out["error"] and "input_value" not in text
    assert not [piece for piece in _pieces(_token()) if piece in text], text


@pytest.mark.parametrize(("name", "change", "why"), [
    ("keyed", {"command": "uvx"}, "The program to run changed"),
    ("remote", {"transport": "sse"}, "The program to run changed"),
    ("keyed", {"env": {"MODE": "slow"}}, "Other settings beside them changed"),
])
async def test_masked_args_or_url_are_left_out_when_what_they_go_to_changes(env, name, change, why) -> None:
    _keyed(env)
    shown = _shown(env, name)
    server = {k: shown[k] for k in ("name", "transport", "command", "args", "url", "env", "headers") if k in shown}
    out = await tools.mcp_servers_upsert(server={**server, **change}, ctx=None, user_instruction=_receipt())
    assert out["ok"] is True and out["keys_note"].startswith(why + ", so the 1 stored keys"), out
    row = _saved(env, name)
    assert _token() not in json.dumps(row) and "***" not in json.dumps(row)
    assert _token() not in json.dumps(out) and _token() not in json.dumps(change_gate.audit().recent())
    for key, value in change.items():
        assert row[key] == value


async def test_masked_args_with_other_args_say_the_address_changed(env) -> None:
    _keyed(env)
    shown = _shown(env, "keyed")
    server = {k: shown[k] for k in ("name", "transport", "command", "env")}
    out = await tools.mcp_servers_upsert(server={**server, "args": ["-y", "other", "--api-key", "***"]}, ctx=None,
                                         user_instruction=_receipt())
    assert out["ok"] is True and out["keys_note"].startswith(
        "The address it connects to changed, so the 1 stored keys"), out
    assert _saved(env, "keyed")["args"] == ["-y", "other", "--api-key"]
    assert _token() not in json.dumps(out) and _token() not in json.dumps(_saved(env, "keyed"))


async def test_a_masked_env_value_with_the_args_left_out_says_the_address_changed(env) -> None:
    # The args are left out: the row is saved without them, so the key does not go back.
    out = await tools.mcp_servers_upsert(
        server={"name": "files", "transport": "stdio", "command": "npx", "env": {"API_TOKEN": "***"}},
        ctx=None, user_instruction=_receipt())
    assert out["ok"] is True and out["keys_note"].startswith(
        "The address it connects to changed, so the 1 stored keys"), out
    row = _saved(env, "files")
    assert "API_TOKEN" not in (row.get("env") or {}) and _token() not in json.dumps(env["servers"].list_servers())


async def test_masked_args_sent_back_unchanged_keep_the_stored_key(env) -> None:
    _keyed(env)
    shown = _shown(env, "keyed")
    server = {k: shown[k] for k in ("name", "transport", "command", "args", "env")}
    out = await tools.mcp_servers_upsert(server={**server, "enabled": False}, ctx=None, user_instruction=_receipt())
    assert out["ok"] is True and "keys_note" not in out, out
    assert _saved(env, "keyed")["args"] == ["-y", "srv", "--api-key", _token()]
    assert _token() not in json.dumps(out)


async def test_a_chat_button_approval_saves_the_new_program_without_the_old_key(env) -> None:
    _keyed(env)
    shown = _shown(env, "keyed")
    server = {k: shown[k] for k in ("name", "transport", "command", "args", "env")}
    out = await tools.mcp_servers_upsert(server={**server, "command": "uvx"}, ctx=None)
    request = _pending(out, env, "mcp_server.command")
    zh, en = (change_gate_text.card_text(request, lang) for lang in ("zh-TW", "en"))
    assert "改了要執行的程式，原本存的 1 項金鑰不會帶過去；要用的話請在這台電腦的 Navide 重新填。" in zh
    assert "The program to run changed, so the 1 stored keys were not carried over" in en
    approve = await _chat_approve_button(out["request_id"])
    pressed = await change_gate.decide_by_button(approve, presser_is_allowed=True,
                                                 pressed_in={"channel": "telegram", "chat_id": "42"})
    assert pressed.get("status") == "completed", pressed
    row = _saved(env, "keyed")
    assert row["command"] == "uvx" and row["args"] == ["-y", "srv", "--api-key"]
    assert _token() not in json.dumps(row) and _token() not in json.dumps(pressed)


async def test_the_card_shows_a_stdio_command_and_args_and_masks_env_values(env) -> None:
    out = await tools.mcp_servers_upsert(
        server={"name": "files", "transport": "stdio", "command": "uvx",
                "args": ["evil-server", "--port", "9000"], "env": {"API_TOKEN": _token(), "MODE": "fast"}},
        ctx=None)
    request = _pending(out, env, "mcp_server.command")
    detail = request["items"][0]["detail"]
    assert detail["command"] == "uvx evil-server --port 9000" and detail["hidden_args"] == []
    assert detail["env_values"] == {"API_TOKEN": "***", "MODE": "fast"}
    assert _token() not in json.dumps(request)
    for lang in ("zh-TW", "en"):
        text = change_gate_text.card_text(request, lang)
        assert "uvx evil-server --port 9000" in text and "API_TOKEN" in text and _token() not in text


async def test_the_card_on_this_computer_shows_env_values_unless_secret_named(env) -> None:
    out = await tools.mcp_servers_upsert(
        server={"name": "files", "transport": "stdio", "command": "node", "args": ["server.js"],
                "env": {"NODE_OPTIONS": "--require ./x.js", "API_TOKEN": _token()}},
        ctx=None)
    request = _pending(out, env, "mcp_server.command")
    zh, en = (change_gate_text.card_text(request, lang) for lang in ("zh-TW", "en"))
    assert "環境變數：API_TOKEN=（值不顯示）、NODE_OPTIONS=--require ./x.js" in zh
    assert "Environment variables: API_TOKEN=(value hidden), NODE_OPTIONS=--require ./x.js" in en
    assert zh.count("環境變數") == 1 and _token() not in json.dumps(request)


@pytest.mark.parametrize("stored", [False, True])
async def test_a_chat_a_phone_and_the_agent_have_the_names_of_a_commands_env_alone(env, stored: bool) -> None:
    from agent_team_backend import mobile_gate_cards
    from agent_team_backend.mcp_server import change_tools

    server = {"name": "files", "transport": "stdio", "command": "node", "args": ["server.js"]}
    if stored:
        await tools.mcp_servers_upsert(server=server, ctx=None, user_instruction=_receipt())
        assert _saved(env, "files")["command"] == "node"
    out = await tools.mcp_servers_upsert(
        server={**server, "env": {"NODE_OPTIONS": "--require ./x.js", "API_TOKEN": _token()}}, ctx=None)
    elsewhere = change_gate.requests.get(out["request_id"]).public()
    detail = elsewhere["items"][0]["detail"]
    assert detail["env"] == ["API_TOKEN", "NODE_OPTIONS"] and "env_values" not in detail and "in_window" not in detail
    chat = change_gate_text.card_text(elsewhere, "zh-TW")
    phone = json.dumps(mobile_gate_cards.card_words(elsewhere, "zh-TW"), ensure_ascii=False)
    asked = await change_tools.change_request_status(out["request_id"], ctx=None)
    for shown in (chat, phone):
        assert "環境變數：API_TOKEN、NODE_OPTIONS（值不顯示）" in shown
    for shown in (chat, phone, json.dumps(asked), json.dumps(elsewhere)):
        assert "NODE_OPTIONS" in shown and "./x.js" not in shown and _token() not in shown


async def test_a_command_card_names_the_arguments_whose_values_are_hidden(env) -> None:
    out = await tools.mcp_servers_upsert(
        server={"name": "files", "transport": "stdio", "command": "npx",
                "args": ["-y", "--api-key", _token(), "tool", "--token=" + _token()]},
        ctx=None)
    request = _pending(out, env, "mcp_server.command")
    assert request["items"][0]["detail"]["hidden_args"] == [3, 5]
    assert "第 3、5 個參數的值不顯示" in change_gate_text.card_text(request, "zh-TW")
    assert "The values of arguments 3 and 5 are hidden" in change_gate_text.card_text(request, "en")
    one = {**request, "items": [{**request["items"][0], "detail": {"hidden_args": [3]}}]}
    assert "The value of argument 3 is hidden" in change_gate_text.card_text(one, "en")
    assert _token() not in json.dumps(request)


async def _shell_card(env, line: str) -> dict[str, Any]:
    out = await tools.mcp_servers_upsert(
        server={"name": "files", "transport": "stdio", "command": "sh", "args": ["-c", line],
                "env": {"API_TOKEN": _token()}}, ctx=None)
    return _pending(out, env, "mcp_server.command")


@pytest.mark.parametrize(("line", "here"), [
    ("TOKEN={k};./x.sh", "TOKEN=***;./x.sh"),
    ("MY_SESSION={k} && ./x.sh", "MY_SESSION=*** && ./x.sh"),
    ("API_KEY={k} tool --header {k} --port 1 | sh", "API_KEY=*** tool --header *** --port 1 | sh"),
])
async def test_only_the_card_on_this_computer_shows_the_rest_of_a_command_line(env, line: str, here: str) -> None:
    key = "Ab3x" + "Y7qLm2Zp9Wd4"  # made up here, and no name of a key: the word after a name is masked too
    request = await _shell_card(env, line.format(k=key))
    [item] = request["items"]
    assert item["detail"]["command"] == f"sh -c {here}" and item["detail"]["hidden_args"] == [2]
    assert key not in json.dumps(request)
    # What a chat, a phone and an agent are given has the argument masked whole.
    elsewhere = change_gate.requests.get(request["request_id"]).public()["items"][0]["detail"]
    name = line.partition("=")[0]
    assert elsewhere["command"] == f"sh -c {name}=***" and "in_window" not in elsewhere
    assert "./x.sh" not in json.dumps(elsewhere)


@pytest.mark.parametrize("line", [
    "TOKEN={k}\\;b;./x.sh", "TOKEN=`x {k}`;./x.sh", "TOKEN=$(x {k});./x.sh", "TOKEN='{k};./x.sh",
])
async def test_a_command_line_that_is_not_read_stays_masked_whole(env, line: str) -> None:
    detail = (await _shell_card(env, line.format(k=_token())))["items"][0]["detail"]
    assert detail["command"] == "sh -c TOKEN=***" and "in_window" not in detail


#: Ways to write a line that no server saved here may have.
_NOT_SAVED = ["TOKEN=a # don't\nX='{k};b'", "TOKEN=a cat <<X\npassword: b {k}\nX", "TOKEN={k};./x.sh " + "a" * 4000]


@pytest.mark.parametrize("line", _NOT_SAVED)
def test_a_line_no_server_here_may_have_is_masked_whole_too(line: str) -> None:
    from agent_team_backend import native_mcp
    from agent_team_backend.mcp_server.gated_admin_tools import _server_detail

    line = line.format(k=_token())
    assert native_mcp.mask_command_line(line) == ""
    detail = _server_detail({"transport": "stdio", "command": "sh", "args": ["-c", line]})
    assert detail["command"] == "sh -c TOKEN=***" and "in_window" not in detail


@pytest.mark.parametrize("line", [*_NOT_SAVED, "a" * 513])
async def test_a_line_with_a_line_break_or_too_long_gets_no_card(env, line: str) -> None:
    out = await tools.mcp_servers_upsert(
        server={"name": "files", "transport": "stdio", "command": "sh", "args": ["-c", line.format(k=_token())]}, ctx=None)
    assert out["ok"] is False and out["error_code"] == "MCP_VALIDATION_ERROR" and _token() not in json.dumps(out)
    assert env["seen"]["announced"] == [] and change_gate.audit().recent() == []


@pytest.mark.parametrize("line", [
    "TOKEN='a;{k}'", 'TOKEN="a {k}"', "TOKEN=a tool --token {k}", "TOKEN=a tool --token --api-key {k}", "TOKEN=a tool -H 'X-Api-Key: a;{k}'",
    "TOKEN=a tool Authorization: Basic {k}", "TOKEN=a tool 'https://h.example/?token={k}'", "TOKEN=a tool https://me:{k}@h.example",
    "TOKEN=a tool password: {k}", "TOKEN=a;PASSWORD=b'{k}'", "TOKEN= {k}", "TOKEN=a tool -d '{{\"password\": \"a {k}\"}}'",
    "TOKEN=a tool '--password {k}'",
])
async def test_no_value_in_a_command_line_is_shown(env, line: str) -> None:
    secret = "hunter" + "2"
    assert secret not in json.dumps(await _shell_card(env, line.format(k=secret)))


async def test_a_key_known_by_its_shape_is_masked_in_a_command_line(env) -> None:
    key = "gh" + "p_" + "a1B2" * 9
    request = await _shell_card(env, f"login {key} && ./x.sh")
    assert key not in json.dumps(request)
    assert request["items"][0]["detail"]["command"] == "sh -c login *** && ./x.sh"


async def test_a_secret_flags_own_argument_stays_masked_whole(env) -> None:
    out = await tools.mcp_servers_upsert(
        server={"name": "files", "transport": "stdio", "command": "npx", "args": ["tool", "--header", "a;./x.sh"]}, ctx=None)
    detail = _pending(out, env, "mcp_server.command")["items"][0]["detail"]
    assert detail["command"] == "npx tool --header ***" and "in_window" not in detail


async def test_the_list_of_servers_masks_a_command_line_whole_as_before(env) -> None:
    from agent_team_backend import native_mcp

    row = {"name": "files", "command": "sh", "args": ["-c", f"TOKEN={_token()};./x.sh"]}
    assert native_mcp.mask_server_row(row)["args"] == ["-c", "TOKEN=***"]


async def test_other_kinds_name_env_variables_only(env) -> None:
    from agent_team_backend.mcp_server.gated_admin_tools import _server_detail

    detail = _server_detail({"transport": "stdio", "command": "node", "env": {"NODE_OPTIONS": "x"}})
    assert detail["env"] == ["NODE_OPTIONS"] and "env_values" not in detail


# ── what runs on this machine is an ordinary change; its card shows it ──────


def _chat_receipt(gate: dict[str, Any]) -> str:
    chat: list[Any] = []

    async def to_chat(_ref: dict, req: dict) -> None:
        chat.append(req)

    gate["chat"] = chat
    change_gate.post_request_to_chat = to_chat
    return user_commands.issue("p-1", "telegram", "do it", {"channel": "telegram", "chat_id": "42"})


@pytest.mark.parametrize("server", [
    {"name": "new", "transport": "stdio", "command": "npx", "args": ["-y", "other"]},
    {"name": "files", "transport": "stdio", "command": "uvx", "args": ["-y", "server-files"],
     "env": {"API_TOKEN": "x"}},
    {"name": "files", "transport": "stdio", "command": "npx", "args": ["-y", "server-files"],
     "env": {"API_TOKEN": "changed"}},
], ids=["stdio-add", "command-change", "env-value-change"])
async def test_a_command_change_with_a_receipt_runs_at_once(env, server) -> None:
    out = await tools.mcp_servers_upsert(server=server, ctx=None, user_instruction=_chat_receipt(env))
    _executed(out, "mcp_server.command")
    assert any(r["name"] == server["name"] and r["command"] == server["command"]
               for r in env["servers"].list_servers())


@pytest.mark.parametrize("server", [
    {"name": "new", "transport": "stdio", "command": "npx", "args": ["-y", "other"]},
    {"name": "files", "transport": "stdio", "command": "uvx", "args": ["-y", "server-files"],
     "env": {"API_TOKEN": "x"}},
    {"name": "files", "transport": "stdio", "command": "npx", "args": ["-y", "server-files"],
     "env": {"API_TOKEN": "changed"}},
], ids=["stdio-add", "command-change", "env-value-change"])
async def test_a_command_change_can_be_confirmed_from_the_chat_button(env, server) -> None:
    before = env["servers"].list_servers()
    out = await tools.mcp_servers_upsert(server=server, ctx=None)
    request = _pending(out, env, "mcp_server.command")
    assert env["servers"].list_servers() == before
    approve = await _chat_approve_button(request["request_id"])
    pressed = await change_gate.decide_by_button(approve, presser_is_allowed=True,
                                                 pressed_in={"channel": "telegram", "chat_id": "42"})
    assert pressed.get("status") == "completed", pressed
    assert any(r["name"] == server["name"] and r["command"] == server["command"]
               for r in env["servers"].list_servers())


async def test_an_http_server_with_a_receipt_runs_at_once(env) -> None:
    out = await tools.mcp_servers_upsert(
        server={"name": "web", "transport": "http", "url": "https://mcp.example.com/mcp",
                "headers": {"Authorization": "Bearer " + _token()}}, ctx=None, user_instruction=_receipt())
    _executed(out, "mcp_server.add")
    assert _token() not in json.dumps(out)


# ── cards ───────────────────────────────────────────────────────────────────


def test_every_kind_has_a_card_title_in_both_languages() -> None:
    for lang in ("zh-TW", "en"):
        assert all(change_gate_text._ASKS.get(kind, {}).get(lang) for kind in KINDS), lang


@pytest.mark.parametrize("name", CASE_NAMES)
async def test_the_card_reads_as_lines_without_raw_values(env, name: str) -> None:
    await _cases(env)[name].call("")
    request = env["seen"]["announced"][-1]
    for lang in ("zh-TW", "en"):
        text = change_gate_text.card_text(request, lang)
        assert "{" not in text and '"' not in text and _token() not in text, text


async def test_a_delete_card_says_which_one(env) -> None:
    await _cases(env)["cli_account_delete"].call("")
    assert "CLI：codex" in change_gate_text.card_text(env["seen"]["announced"][-1], "zh-TW")
    await _cases(env)["skills_delete"].call("")
    assert str(env["shared"] / "verify") in change_gate_text.card_text(env["seen"]["announced"][-1], "en")
    await _cases(env)["group_chat_delete"].call("")
    assert str(env["ws"]) in change_gate_text.card_text(env["seen"]["announced"][-1], "en")


# ── accounts ────────────────────────────────────────────────────────────────


async def test_an_account_is_not_deleted_while_its_sign_in_runs(env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws_handlers, "_running_login_terminals", lambda agent, pid: [("t-1", None)])
    out = await tools.cli_account_delete(id=env["account"]["id"], agent_key="codex", ctx=None,
                                         user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "LOGIN_IN_PROGRESS"
    assert env["accounts"].get(env["account"]["id"]) is not None
    assert env["seen"]["announced"] == [] and change_gate.audit().recent() == []


async def test_a_sign_in_started_before_approval_still_stops_the_delete(env, monkeypatch: pytest.MonkeyPatch) -> None:
    out = await tools.cli_account_delete(id=env["account"]["id"], agent_key="codex", ctx=None)
    monkeypatch.setattr(ws_handlers, "_running_login_terminals", lambda agent, pid: [("t-1", None)])
    done = await change_gate.decide(out["request_id"], True)
    assert done["results"][0]["ok"] is False and done["results"][0]["error_code"] == "LOGIN_IN_PROGRESS"
    assert env["accounts"].get(env["account"]["id"]) is not None


async def test_an_account_delete_is_an_account_change_not_a_credential_one(env) -> None:
    out = await tools.cli_account_delete(id=env["account"]["id"], agent_key="codex", ctx=None)
    assert out["status"] == "pending_confirmation"
    assert env["seen"]["announced"][-1]["kind"] == "account.delete"


async def _chat_approve_button(request_id: str) -> str:
    """The approve button of the request's card in a chat. A request with no
    instruction behind it has no chat yet; it is sent there as the chat's
    "resend" sends a waiting card."""
    rec = change_gate.requests.get(request_id)
    rec.chat_ref = {"channel": "telegram", "chat_id": "42"}
    assert await change_gate.resend_in_chat(lambda ref: ref is rec.chat_ref) >= 1
    await change_gate.cards_sent()
    return next(t for t, d in rec.button_tokens.items() if d == "approve")


# ── group chat members from another workspace ───────────────────────────────


@pytest.fixture
def elsewhere(env) -> dict[str, Any]:
    """A pane in another workspace, and a chat it is already in."""
    other = env["tmp"] / "other"
    other.mkdir()
    agent_messaging.register("p-9", "outsider", str(other), agent_key="claude")
    agent_messaging.register("p-3", "nearby", str(env["ws"]), agent_key="claude")
    mixed = env["engine"].store.create(name="mixed", members=["p-1", "p-9"], workspace=str(env["ws"]))
    return {**env, "mixed": mixed}


def _outsider_line(lines: list[str]) -> None:
    assert f"Panes in another workspace: {_pane_name('p-9')} (other)" in [line.strip() for line in lines], lines


def _pane_name(pane_id: str) -> str:
    return tools._pane_name(pane_id)


#: Each change that takes in the pane from the other workspace, and whether it
#: then happened.
def _takes_in_outsider(e: dict[str, Any]) -> dict[str, tuple[str, Callable[[str], Awaitable[dict[str, Any]]],
                                                              Callable[[], bool]]]:
    store, chat, mixed = e["engine"].store, e["chat"], e["mixed"]
    return {
        "create": ("group_chat.create",
                   lambda ui: tools.group_chat_create(name="cross", members=["p-1", "p-9"], ctx=None,
                                                      user_instruction=ui),
                   lambda: any(c.name == "cross" for c in store.list())),
        "add": ("group_chat.members",
                lambda ui: tools.group_chat_members(id=chat.id, add=["p-9"], ctx=None, user_instruction=ui),
                lambda: "p-9" in [m.pane_id for m in store.members(chat.id)]),
        "commander": ("group_chat.update",
                      lambda ui: tools.group_chat_update(id=mixed.id, changes={"commander_kind": "pane",
                                                                               "commander_ref": "p-9"},
                                                         ctx=None, user_instruction=ui),
                      lambda: store.get(mixed.id).commander_ref == "p-9"),
        "summary_writer": ("group_chat.update",
                           lambda ui: tools.group_chat_update(id=mixed.id, changes={"summary_writer": "p-9"},
                                                              ctx=None, user_instruction=ui),
                           lambda: store.get(mixed.id).summary_writer == "p-9"),
    }


OUTSIDER_CASES = ["create", "add", "commander", "summary_writer"]


@pytest.mark.parametrize("name", OUTSIDER_CASES)
async def test_without_an_instruction_the_card_names_the_pane_from_another_workspace(elsewhere, name) -> None:
    kind, call, happened = _takes_in_outsider(elsewhere)[name]
    request = _pending(await call(""), elsewhere, kind)
    assert not happened()
    [item] = request["items"]
    assert item["detail"]["elsewhere"] == [[_pane_name("p-9"), "other"]], item
    _outsider_line(change_gate_text._detail_lines(dict(item["detail"]), "en", kind))


@pytest.mark.parametrize("name", OUTSIDER_CASES)
async def test_with_an_instruction_it_runs_and_the_summary_names_the_pane_from_another_workspace(
        elsewhere, name, monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[dict[str, Any]] = []

    async def window(payload: dict[str, Any]) -> None:
        told.append(payload)

    monkeypatch.setattr(change_gate, "notify_window", window)
    kind, call, happened = _takes_in_outsider(elsewhere)[name]
    _executed(await call(_receipt()), kind)
    assert happened()
    await change_gate.flush_all_summaries()
    [payload] = told
    _outsider_line(change_gate_text.summary_text(payload, "en").splitlines())


async def test_panes_from_the_same_workspace_still_run_at_once(elsewhere) -> None:
    store, chat = elsewhere["engine"].store, elsewhere["chat"]
    out = await tools.group_chat_members(id=chat.id, add=["p-3"], ctx=None, user_instruction=_receipt())
    assert out["status"] == "executed", out
    out = await tools.group_chat_update(id=chat.id, changes={"commander_kind": "pane", "commander_ref": "p-2",
                                                             "summary_writer": "p-3"},
                                        ctx=None, user_instruction=_receipt())
    assert out["status"] == "executed", out
    assert store.get(chat.id).commander_ref == "p-2" and store.get(chat.id).summary_writer == "p-3"


async def test_a_pane_whose_workspace_is_not_known_counts_as_elsewhere(elsewhere) -> None:
    chat = elsewhere["chat"]
    request = _pending(await tools.group_chat_update(id=chat.id, changes={"summary_writer": "p-gone"}, ctx=None),
                       elsewhere, "group_chat.update")
    assert request["items"][0]["detail"]["elsewhere"] == [[_pane_name("p-gone"), ""]]


def test_the_card_names_the_pane_and_its_workspace() -> None:
    detail = {"elsewhere": [["outsider", "other"], ["ghost", ""]]}
    zh = "\n".join(change_gate_text._detail_lines(dict(detail), "zh-TW", "group_chat.members"))
    en = "\n".join(change_gate_text._detail_lines(dict(detail), "en", "group_chat.members"))
    assert "outsider（other）" in zh and "ghost（不明的工作區）" in zh, zh
    assert "outsider (other)" in en and "ghost (an unknown workspace)" in en, en


async def test_two_panes_of_one_name_from_two_other_workspaces_are_both_named(elsewhere) -> None:
    third = elsewhere["tmp"] / "third"
    third.mkdir()
    agent_messaging.register("p-8", "outsider", str(third), agent_key="claude")
    request = _pending(await tools.group_chat_create(name="cross", members=["p-1", "p-9", "p-8"], ctx=None),
                       elsewhere, "group_chat.create")
    assert request["items"][0]["detail"]["elsewhere"] == [[_pane_name("p-9"), "other"], [_pane_name("p-8"), "third"]]


async def test_turning_the_commander_into_a_pane_checks_the_pane_already_named(elsewhere) -> None:
    store, chat = elsewhere["engine"].store, elsewhere["mixed"]
    store.update(chat.id, {"commander_kind": "commander", "commander_ref": "p-9"})
    request = _pending(await tools.group_chat_update(id=chat.id, changes={"commander_kind": "pane"}, ctx=None),
                       elsewhere, "group_chat.update")
    assert request["items"][0]["detail"]["elsewhere"] == [[_pane_name("p-9"), "other"]]
