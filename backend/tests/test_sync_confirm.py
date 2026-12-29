"""An MCP server whose content may hold a key is not sent until the user
confirms it here; every other server syncs as before.

Every key-like value is put together at run time.
"""

from __future__ import annotations

import random
import string
import uuid

import pytest

from agent_team_backend import (
    app,
    server_link,
    sync_approvals,
    sync_confirm,
    sync_engine,
    sync_keyring,
    sync_scopes,
    ws_handlers,
)
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime
from agent_team_backend.guard.store import GuardStore
from tests.test_sync_mcp_install_only import _body, _dev, _named, _row
from tests.test_sync_scope_adapters import StrictServer, _mcp, account_key  # noqa: F401

_RND = random.Random(7)
#: Letters and digits mixed all the way through, whatever the seed gives.
OPAQUE = "".join(a + b for a, b in zip(_RND.choices(string.ascii_letters, k=12), _RND.choices(string.digits, k=12)))
UUID = str(uuid.UUID(int=_RND.getrandbits(128), version=4))
HEX40 = "".join(_RND.choices("0123456789abcdef", k=40))


@pytest.fixture(autouse=True)
def _approve_everything(monkeypatch):
    monkeypatch.setattr(sync_approvals, "is_approved", lambda *_a: True)


def _set(dev, store, *servers):
    dev.use()
    store.replace_servers(list(servers))


def _odd(**extra):
    return {**_mcp("odd"), "args": ["srv", OPAQUE], **extra}


def _confirm(dev, name="odd"):
    dev.use()
    server = dev.adapter.local_snapshot()[name]
    sync_scopes.confirm_item("mcp", name, sync_scopes._confirm_digest("mcp", server))


def _on(dev):
    dev.use()
    app.ui_settings_store.set({sync_scopes.SCOPES_SETTING: {"mcp": True}})


# ── what is asked about ──────────────────────────────────────────────────────
@pytest.mark.parametrize("record,field", [
    ({"args": ["srv", OPAQUE]}, "args"),
    ({"args": [f"--k={OPAQUE}"]}, "args"),
    ({"args": ["-k", "sunshine"]}, "args"),
    ({"args": ["--pass", "sunshine"]}, "args"),
    ({"args": ["-c", "API_KEY=sunshine node index.js"]}, "args"),
    ({"args": ["db", "admin:sunshine@db.example.test"]}, "args"),
    ({"args": ["--pass", "12345678"]}, "args"),
    ({"args": ["--pin=4821"]}, "args"),
    ({"args": ["--pass", "-sunshine"]}, "args"),
    ({"args": ["--db-pass", "sunshine"]}, "args"),
    ({"args": ["-p", "12345678"]}, "args"),
    ({"args": ["-e", "MYSQL_PWD=sunshine"]}, "args"),
    ({"args": ["-e", "dbPass: sunshine"]}, "args"),
    ({"args": ["-e", "PGPASSWORD=sunshine"]}, "args"),
    ({"args": ["DBPASS=sunshine"]}, "args"),
    ({"args": ["--dbpass", "sunshine"]}, "args"),
    ({"url": "https://mcp.example.test/mcp?mode=read&pwd=sunshine"}, "url"),
    ({"url": "https://mcp.example.test/mcp#session=sunshine"}, "url"),
    ({"args": ["AB12-CD34-EF56"]}, "args"),
    ({"args": ["A1B2C3-D4E5F6"]}, "args"),
    ({"args": ["-a", "sunshine"]}, "args"),
    ({"args": ["qwrtpsd1234"]}, "args"),
    ({"args": ["\u5bc6\u78bc\u662f\u6674\u5929"]}, "args"),
    ({"args": ["".join(chr(ord(c) + 0xFEE0) for c in OPAQUE)]}, "args"),
    ({"env": {"A-" * 1500: ""}}, "env"),
    ({"args": ["ABCD-12EF-GHIJ"]}, "args"),
    ({"args": ["abcd efgh ijkl mnop"]}, "args"),
    ({"args": [UUID]}, "args"),
    ({"url": f"https://mcp.example.test/{OPAQUE}/mcp"}, "url"),
    ({"url": f"https://mcp.example.test/gh{'p_'}{'A' * 36}/mcp"}, "url"),
    ({"url": f"https://mcp.example.test/mcp?k={OPAQUE}"}, "url"),
    ({"url": f"https://mcp.example.test/mcp#{OPAQUE}"}, "url"),
    ({"url": "https://mcp.example.test/" + "".join(f"%{ord(c):02x}" for c in OPAQUE)}, "url"),
    ({"command": f"/opt/{OPAQUE}/run"}, "command"),
    ({"command": "https://admin:sunshine@example.test/run"}, "command"),
    ({"env": {OPAQUE: ""}}, "env"),
    ({"headers": {OPAQUE: ""}}, "headers"),
    ({"name": HEX40}, "name"),
    ({"later_field": OPAQUE}, "later_field"),
    ({"later_field": {"a": [OPAQUE]}}, "later_field"),
])
def test_content_that_may_hold_a_key_is_asked_about(record, field):
    assert sync_confirm.mcp_fields({"name": "x", "transport": "stdio", **record}) == [field]


@pytest.mark.parametrize("record", [
    {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github@2024.10.22"]},
    {"command": "npx", "args": ["-y", "@upstash/context7-mcp"]},
    {"command": "/Users/someone/.nvm/versions/node/v20.11.1/bin/node", "args": ["dist/index.js", "--port", "8080"]},
    {"command": "/opt/homebrew/Cellar/python@3.12/3.12.4/bin/python3.12", "args": ["-m", "mcp_server_fetch"]},
    {"command": "docker", "args": ["run", "-i", "--rm", "-p", "8080:80", "-u", "1000:1000", "mcp/server:1.2.3"]},
    {"command": "docker", "args": ["run", "mcp/server@sha256:" + "0a" * 32]},
    {"command": "uvx", "args": ["--from", "git+https://example.test/org/repo.git", "tool"]},
    {"command": "npx", "args": ["alias@npm:react@18.2.0"]},
    {"command": "docker", "args": ["run", "-w", "/work", "mcp/server"]},
    {"command": "uv", "args": ["--directory", "/Users/someone/\u5c08\u6848/mcp", "run", "main.py"]},
    {"command": "/home/user/work/repo/main.sh", "args": ["read-only-mode", "--key", "--session", "--verbose"]},
    {"command": "node", "args": ["--port=3000", "--host=localhost", "monkey=banana", "compass=north"]},
    {"url": "https://mcp.example.test/v1/mcp?mode=read&limit=100"},
    {"url": "http://192.168.100.200:50051/sse"},
    {"command": "npx", "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "", "NODE_OPTIONS": ""}},
    {"url": "https://mcp.example.test", "headers": {"Authorization": "", "X-Api-Key": ""}},
    {"command": "npx", "args": ["srv", "--token", "", "--api-key=", "X-Api-Key:"]},
])
def test_ordinary_content_is_not_asked_about(record):
    assert sync_confirm.mcp_fields({"name": "api", "transport": "stdio", "enabled": True, **record}) == []


def test_random_keys_are_asked_about():
    rnd = random.Random(11)
    for alphabet, length in ((string.ascii_letters + string.digits, 24), (string.hexdigits.lower()[:16], 32),
                             (string.ascii_letters + string.digits + "-_", 32)):
        for _ in range(500):
            value = "".join(rnd.choices(alphabet, k=length))
            assert sync_confirm.unclear(value), f"{length} characters over {len(alphabet)}"


# ── what syncs ───────────────────────────────────────────────────────────────
async def test_only_the_server_in_question_waits(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, a_store = _dev(tmp_path, monkeypatch, server, "A")
    b, b_store = _dev(tmp_path, monkeypatch, server, "B")
    _set(a, a_store, _odd(), _mcp("plain"))
    result = await a.sync()
    assert _row(server, "i:odd") is None and _row(server, "i:plain") is not None
    assert result["held"] == []  # it waits here; nothing arrived to be applied
    await b.sync()
    assert _named(b_store, "odd") is None and _named(b_store, "plain") is not None
    _confirm(a)
    await a.sync(); await b.sync()
    assert _body(server, "i:odd")["args"] == ["srv", OPAQUE]
    assert _named(b_store, "odd")["args"] == ["srv", OPAQUE]


async def test_a_confirmation_holds_until_what_is_sent_changes(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, a_store = _dev(tmp_path, monkeypatch, server, "A")
    _set(a, a_store, _odd())
    _confirm(a)
    await a.sync()
    _set(a, a_store, _odd(enabled=False, env={}))
    await a.sync()
    assert _body(server, "i:odd")["enabled"] is False  # the switch asks nothing
    _set(a, a_store, _odd(args=["srv", OPAQUE + "Z9"]))
    await a.sync()
    assert _body(server, "i:odd")["args"] == ["srv", OPAQUE]  # the last confirmed copy stays


async def test_an_earlier_dismissal_is_not_a_confirmation(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, a_store = _dev(tmp_path, monkeypatch, server, "A")
    _set(a, a_store, _odd())
    app.ui_settings_store.set({sync_scopes.SECRET_DISMISSED_KEY: {
        "mcp": {"odd": sync_engine.digest(a.adapter.local_snapshot()["odd"])}}})
    await a.sync()
    assert _row(server, "i:odd") is None


async def test_choosing_the_item_or_a_new_key_does_not_send_it(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, a_store = _dev(tmp_path, monkeypatch, server, "A")
    _set(a, a_store, _odd())
    (row,) = await a.engine.push_items("mcp", ["i:odd"])
    assert row["result"] == "conflict" and _row(server, "i:odd") is None
    _confirm(a)
    await a.sync()
    pushes = server.pushes
    _set(a, a_store, _odd(args=["srv", OPAQUE + "Z9"]))
    sync_keyring.rotate_account_key()
    await a.sync()
    assert server.pushes == pushes


async def test_a_copy_the_cloud_already_has_is_sealed_again_under_a_new_key(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, a_store = _dev(tmp_path, monkeypatch, server, "A")
    _set(a, a_store, _odd())
    _confirm(a)
    await a.sync()
    app.ui_settings_store.set({sync_scopes.CONFIRMED_KEY: {}})  # as after an update: synced, never asked
    assert a.adapter.unconfirmed(a.adapter.snapshot()) == {"i:odd"}
    before = _row(server, "i:odd")["body"]
    sync_keyring.rotate_account_key()
    await a.sync()
    assert _row(server, "i:odd")["body"] != before
    assert not sync_keyring.needs_reseal(_row(server, "i:odd")["body"])


async def test_a_deleted_server_is_still_deleted_everywhere(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, a_store = _dev(tmp_path, monkeypatch, server, "A")
    _set(a, a_store, _odd())
    _confirm(a)
    await a.sync()
    _set(a, a_store, _odd(args=["srv", OPAQUE + "Z9"]))
    await a.sync()
    assert not _row(server, "i:odd")["deleted"]  # waiting is not a delete
    _set(a, a_store)
    await a.sync()
    assert _row(server, "i:odd")["deleted"]


async def test_keeping_this_side_of_a_conflict_still_asks(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, a_store = _dev(tmp_path, monkeypatch, server, "A")
    b, b_store = _dev(tmp_path, monkeypatch, server, "B")
    _set(a, a_store, _mcp("odd"))
    await a.sync(); await b.sync()
    _set(b, b_store, {**_mcp("odd"), "args": ["b"]})
    await b.sync()
    _set(a, a_store, _odd())
    await a.sync()
    a.engine.resolve("mcp", "i:odd", sync_engine.KEEP_LOCAL)
    await a.sync()
    assert _body(server, "i:odd")["args"] == ["b"]
    _confirm(a)
    await a.sync()
    assert _body(server, "i:odd")["args"] == ["srv", OPAQUE]


async def test_what_came_from_the_cloud_is_not_asked_about_again(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, a_store = _dev(tmp_path, monkeypatch, server, "A")
    b, b_store = _dev(tmp_path, monkeypatch, server, "B")
    _set(a, a_store, _odd())
    _confirm(a)
    await a.sync(); await b.sync()
    _set(b, b_store, _odd(enabled=False))
    await b.sync()
    assert _body(server, "i:odd")["enabled"] is False
    _set(b, b_store, _odd(args=["srv", OPAQUE + "Z9"]))
    await b.sync()
    assert _body(server, "i:odd")["args"] == ["srv", OPAQUE]


def test_an_import_does_not_count_as_coming_from_the_cloud(tmp_path, monkeypatch):
    dev, store = _dev(tmp_path, monkeypatch, StrictServer(), "A")
    _set(dev, store)
    assert sync_scopes.McpScope(gate=False, keep_local_values=False).apply("odd", _odd())
    snapshot = dev.adapter.snapshot()
    assert dev.adapter.unconfirmed(snapshot) == {"i:odd"}


async def test_not_knowing_fails_the_round_instead_of_sending(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, a_store = _dev(tmp_path, monkeypatch, server, "A")
    _set(a, a_store, _mcp("plain"))

    def broken(_record):
        raise RuntimeError("no answer")

    monkeypatch.setattr(sync_confirm, "mcp_fields", broken)
    with pytest.raises(RuntimeError, match="no answer"):
        await a.sync()
    assert _row(server, "i:plain") is None
    # The failure is kept as the scope's last result, which Settings shows.
    last = a.engine.last_results()[a.adapter.scope]
    assert last["ok"] is False and last["error"]


@pytest.mark.parametrize("guard_on", [True, False])
async def test_the_guard_switch_changes_nothing(tmp_path, account_key, monkeypatch, guard_on):
    guard_store = GuardStore(Database(tmp_path / "guard.db"))
    guard_store.set_enabled(guard_on)
    monkeypatch.setattr(runtime, "store", lambda: guard_store)
    assert runtime.store().enabled() is guard_on
    server = StrictServer()
    a, a_store = _dev(tmp_path, monkeypatch, server, "A")
    _set(a, a_store, _odd(), _mcp("plain"))
    await a.sync()
    assert _row(server, "i:odd") is None and _row(server, "i:plain") is not None


# ── the list and the answer ──────────────────────────────────────────────────
async def test_the_list_says_where_and_never_what(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, a_store = _dev(tmp_path, monkeypatch, server, "A")
    monkeypatch.setattr(app, "sync_store", a.store)
    _set(a, a_store, _odd(), _mcp("plain"))
    assert sync_scopes.confirmations() == []  # the section is off
    _on(a)
    (row,) = sync_scopes.confirmations()
    assert (row["itemId"], row["fields"], row["uploaded"]) == ("odd", ["args"], False)
    assert OPAQUE not in repr(row)
    _confirm(a)
    await a.sync()
    _set(a, a_store, _odd(args=["srv", OPAQUE + "Z9"]))
    (row,) = sync_scopes.confirmations()
    assert row["uploaded"] is True


class _Session:
    def __init__(self, main):
        self.sent = []
        self.navide_window = self.ui_bus_ready = main

    async def send_json(self, frame):
        self.sent.append(frame)


async def _ask(session, digest):
    await ws_handlers.sync_confirm_item(
        session, "m", "sync.confirm", {"scope": "mcp", "itemId": "odd", "digest": digest})
    return session.sent[-1]


async def test_only_the_main_window_confirms_and_only_what_it_showed(tmp_path, account_key, monkeypatch):
    a, a_store = _dev(tmp_path, monkeypatch, StrictServer(), "A")
    monkeypatch.setattr(app, "sync_store", a.store)
    asked = []
    monkeypatch.setattr(server_link, "sync_soon", asked.append)
    _set(a, a_store, _odd())
    _on(a)
    (row,) = sync_scopes.confirmations()
    assert (await _ask(_Session(False), row["digest"]))["ok"] is False
    _set(a, a_store, _odd(args=["srv", OPAQUE + "Z9"]))
    assert (await _ask(_Session(True), row["digest"]))["ok"] is False
    assert asked == [] and len(sync_scopes.confirmations()) == 1
    (row,) = sync_scopes.confirmations()
    answer = await _ask(_Session(True), row["digest"])
    assert answer["ok"] is True and answer["payload"]["confirmations"] == [] and asked == ["mcp"]


def test_a_window_cannot_write_the_record_of_answers():
    assert sync_scopes.CONFIRMED_KEY in ws_handlers.UI_SETTINGS_BACKEND_ONLY_KEYS
