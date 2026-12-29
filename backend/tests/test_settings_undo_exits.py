"""A setting's record holds what it was, a rule that reads as a secret included,
so that an agent can put it back after Navide starts again. It stays on this
computer: one test for each way out. The page is in test_change_record, a
phone's card in test_mobile_gate_cards, the log in test_change_log_undo_each."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import agent_team_backend
from agent_team_backend import change_gate, change_gate_text, settings_bundle, settings_registry, sync_scopes
from agent_team_backend import settings_changes as changes
from agent_team_backend.channels import redact
from agent_team_backend.guard import runtime as guard_runtime
from agent_team_backend.mcp_server import settings_tools as tools
from agent_team_backend.mcp_settings import MCPSettingsStore
from agent_team_backend.skills_store import SkillsStore

from .gate_hooks_support import button, gate_hooks, where  # noqa: F401 - gate_hooks is a fixture
from .test_settings_mcp_tools import Env, env  # noqa: F401 - env is a fixture
from .test_unasked_cards_to_chat import user_chat  # noqa: F401 - a fixture

ALLOW = "guard.allow_prefixes"
KEY = "a1B2" * 10  # put together here: no one's
RULE = "curl -H 'Authorization: " + f"Bearer {KEY}'"


@pytest.fixture
async def change_id(env: Env) -> str:  # noqa: F811
    """The rule was dropped, and Navide has started again since."""
    await settings_registry.lookup(ALLOW).store.write(["ls"])
    row = changes.audit().add(key=ALLOW, old=["ls", RULE], new=["ls"], tier="b", actor={"kind": "pane", "pane_id": "p-41"},
                              reason="r", status="applied")
    changes._set_audit_for_test(changes.SettingsAudit(env.db))
    return row["id"]


async def test_an_agent_is_told_what_it_was_and_puts_it_back(env: Env, user_chat, change_id: str) -> None:  # noqa: F811
    [told] = (await tools.settings_get(ALLOW, None))["recent_changes"]
    assert (told["id"], told["old"], told["new"]) == (change_id, ["ls", RULE], ["ls"])
    out = await tools.settings_reset("the user asked", None, change_id=change_id)
    assert out["status"] == "needs-user", out
    await change_gate.cards_sent()
    pressed = await change_gate.decide_by_button(button(user_chat), presser_is_allowed=True, pressed_in=where(user_chat))
    assert pressed["ok"] is True and pressed["status"] == "completed", pressed
    assert set(await settings_registry.read(settings_registry.lookup(ALLOW))) == {"ls", RULE}
    assert changes.audit().get(change_id)["reverted_by"]


@pytest.mark.parametrize("guard_on", [True, False])
@pytest.mark.parametrize("undo", [True, False])
async def test_what_a_chat_is_told_masks_the_rule_and_no_other(
        env: Env, user_chat, change_id: str, guard_on: bool, undo: bool) -> None:  # noqa: F811
    guard_runtime.store().set_enabled(guard_on)
    if undo:
        await tools.settings_reset("the user asked", None, change_id=change_id)
    else:  # asked for the first time
        await tools.settings_set(ALLOW, ["ls", "git status", RULE], "the user asked", None)
    await change_gate.cards_sent()
    [(_ref, card)] = user_chat["chat"]
    with change_gate_text.for_a_chat():  # as channels.manager puts it together
        text = "\n".join(change_gate_text.card_parts(card, "en-US", shown=redact.redact_outgoing))
    assert "ls" in text and "Added: " in text and KEY not in text
    assert undo or "git status" in text
    assert KEY in change_gate_text.card_text(card, "en-US")  # the window's card is as it was
    with change_gate_text.for_a_chat():  # what is said once it is carried out
        done = redact.redact_outgoing(
            change_gate_text.summary_text({"kind": card["kind"], "items": card["items"]}, "en-US"))
    assert "ls" in done and KEY not in done


async def test_neither_sync_nor_an_export_holds_it(env: Env, change_id: str, tmp_path, monkeypatch) -> None:  # noqa: F811
    from agent_team_backend import app

    monkeypatch.setattr(app, "mcp_settings_store", MCPSettingsStore(path=tmp_path / "mcp_servers.json"))
    monkeypatch.setattr(app, "skills_store", SkillsStore(
        root=tmp_path / "skills", state_path=tmp_path / "skills.json", runtime_root=tmp_path / "runtime",
        native_roots=[tmp_path / "native"]))
    env.ui.set({sync_scopes.PROMPT_SKILLS_KEY: [{"id": "mine", "name": "mine", "prompt": "do the thing"}]})
    synced = [scope().local_snapshot() for scope in (
        sync_scopes.PromptsScope, sync_scopes.McpScope, sync_scopes.SkillsStateScope, sync_scopes.MemoryScope)]
    assert "do the thing" in str(synced) and KEY not in str(synced)
    given = json.dumps(settings_bundle.export_bundle({"prompts": ["mine"]}, name="kit"))
    assert "do the thing" in given and KEY not in given


def test_nothing_else_reads_the_record() -> None:
    """A new reader is a new way out: give it a test here before it is listed."""
    root = Path(agent_team_backend.__file__).parent
    source = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8") for path in root.rglob("*.py")}
    assert {name for name, text in source.items() if re.search(r"(?:FROM|INTO|UPDATE) settings_audit\b", text)} == {
        "settings_changes.py"}
    assert {name for name, text in source.items()
            if re.search(r"\b(?:settings_changes|changes)\.audit\(", text)} == {
        "change_log.py", "mcp_server/settings_tools.py"}
