"""A prompt whose text may hold a key waits for the user's word like an MCP
server does (test_sync_confirm)."""

from __future__ import annotations

import pytest

from agent_team_backend import app, sync_confirm, sync_engine, sync_scopes
from tests.test_sync_confirm import OPAQUE, UUID, _approve_everything  # noqa: F401
from tests.test_sync_engine import FakeSettingsStore
from tests.test_sync_scope_adapters import Dev, StrictServer, account_key  # noqa: F401

FIELDS = sync_scopes._PROMPT_TEXT_FIELDS


def _prompt(text, item_id="p1", **extra):
    return {"id": item_id, "name": "Review", "prompt": text, "isDefault": item_id == "p1", "enabled": True, **extra}


def _dev(tmp_path, monkeypatch, server, name, *prompts):
    settings = FakeSettingsStore({
        sync_scopes.PROMPT_SKILLS_KEY: list(prompts), sync_scopes.SCOPES_SETTING: {"prompts": True}})
    dev = Dev(tmp_path, server, name, monkeypatch, sync_scopes.PromptsScope(), ui_settings_store=settings)
    return dev, settings


@pytest.mark.parametrize("text", [
    f"use {OPAQUE} to sign in", f"\u5bc6\u78bc\u662f{OPAQUE}\u3002", f"see https://example.test/{UUID}",
    "api_key=sunshine", "log in with --pass sunshine",
])
def test_a_text_that_may_hold_a_key_is_asked_about(text):
    assert sync_confirm.text_fields(_prompt(text), FIELDS) == ["prompt"]


@pytest.mark.parametrize("text", [
    "Read the open issues, fix one, run the tests, then stop.",
    "Support python3.12, node20 and es2022. Released 2024-10-22, 2025-01-15 and 2026-03-01.",
    "\u5148\u8b80 README.md\uff0c\u518d\u8dd1 pnpm test:run\u3002\u7b2c 1 \u6b65\u5230\u7b2c 3 \u6b65\u3002",
])
def test_ordinary_prose_is_not_asked_about(text):
    assert sync_confirm.text_fields(_prompt(text), FIELDS) == []


async def test_only_the_prompt_in_question_waits(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, settings = _dev(tmp_path, monkeypatch, server, "A", _prompt("tidy up"), _prompt(f"use {OPAQUE}", "p2"))
    await a.sync()
    assert ("prompts", "p1") in server.rows and ("prompts", "p2") not in server.rows
    monkeypatch.setattr(app, "sync_store", a.store)
    (row,) = sync_scopes.confirmations()
    assert (row["scope"], row["itemId"], row["label"], row["uploaded"]) == ("prompts", "p2", "Review", False)
    assert OPAQUE not in repr(row)
    sync_scopes.confirm_item("prompts", "p2", row["digest"])
    await a.sync()
    assert ("prompts", "p2") in server.rows
    # Switching it off asks nothing; changing the text does.
    settings.doc[sync_scopes.PROMPT_SKILLS_KEY] = [
        _prompt("tidy up"), _prompt(f"use {OPAQUE}", "p2", enabled=False)]
    assert sync_scopes.confirmations() == []
    settings.doc[sync_scopes.PROMPT_SKILLS_KEY] = [_prompt("tidy up"), _prompt(f"use {OPAQUE}Z9", "p2")]
    (row,) = sync_scopes.confirmations()
    assert row["uploaded"] is True


async def test_what_came_from_the_cloud_is_not_asked_about_again(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, _ = _dev(tmp_path, monkeypatch, server, "A", _prompt(f"use {OPAQUE}"))
    a.use()
    (item,) = a.adapter.local_snapshot().values()
    sync_scopes.confirm_item("prompts", "p1", sync_scopes._confirm_digest("prompts", item))
    await a.sync()
    b, _ = _dev(tmp_path, monkeypatch, server, "B")
    await b.sync()
    assert b.adapter.local_snapshot()["p1"]["prompt"] == f"use {OPAQUE}"
    assert b.adapter.unconfirmed(b.adapter.snapshot()) == set()


async def test_an_earlier_dismissal_is_not_a_confirmation(tmp_path, account_key, monkeypatch):
    server = StrictServer()
    a, settings = _dev(tmp_path, monkeypatch, server, "A", _prompt(f"use {OPAQUE}"))
    a.use()
    settings.doc[sync_scopes.SECRET_DISMISSED_KEY] = {
        "prompts": {"p1": sync_engine.digest(a.adapter.local_snapshot()["p1"])}}
    await a.sync()
    assert ("prompts", "p1") not in server.rows
