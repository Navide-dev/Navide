"""Account switching changes agents make directly (agent_account_changes, 0.2.59):
the quota switch policy, the two switching settings, the record and what the
user is told. The API key switches: test_api_key_switch_tool.py; the account
order: test_ui_parity_tools.py."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import agent_account_changes as direct
from agent_team_backend import app, change_gate, settings_changes, user_commands
from agent_team_backend import settings_registry as reg
from agent_team_backend.channels import notices
from agent_team_backend.db import Database
from agent_team_backend.mcp_server import gated_system_tools as system_tools
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.mcp_server import settings_tools

from .test_gated_system_tools import Failover
from .test_settings_mcp_tools import Env, env  # noqa: F401 - env is a fixture
from .test_ui_parity_tools import _pending, _receipt, gate, told  # noqa: F401 - fixtures

LOOP = "agentTeam.loopFailoverResume"
FOLLOW = "agentTeam.accounts.followSwitch"


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def _change(field: str = "autoSwitch", before: Any = False, after: Any = True) -> direct.Change:
    return direct.Change("api-key", "claude", "p-key", "Backup", field, before, after,
                         "api_key_auto_switch_on", {"name": "Backup"})


# ── the record ──────────────────────────────────────────────────────────────


def test_the_record_keeps_who_what_and_before_after_for_90_days(tmp_path) -> None:
    clock = Clock()
    log = direct.ChangeLog(Database(tmp_path / "navide.db"), clock=clock)
    log.record({"source": "telegram", "requester": "lead", "pane_id": "p-1"}, [_change()])
    [row] = log.recent()
    assert (row["source"], row["requester"], row["pane_id"], row["kind"], row["agent_key"], row["target_id"],
            row["target_name"], row["field"], row["before"], row["after"]) == (
        "telegram", "lead", "p-1", "api-key", "claude", "p-key", "Backup", "autoSwitch", False, True)
    clock.now += direct.RETENTION_S + 1
    assert log.recent() == []
    log.record({"source": "agent", "requester": "lead"}, [_change(after=False, before=True)])
    assert len(log.recent()) == 1  # the old row went with this write


def test_who_names_the_pane_and_where_the_instruction_came_from(gate) -> None:
    pane = {"kind": "pane", "pane_id": "p-1", "pane_name": "lead"}
    assert direct.who(pane) == {"source": "agent", "requester": "lead", "pane_id": "p-1"}
    assert direct.who(pane, _receipt())["source"] == "local"
    assert direct.who(pane, user_commands.issue("p-1", "discord", "go"))["source"] == "discord"
    assert direct.who(pane, "not-a-receipt")["source"] == "agent"
    assert direct.who({"kind": "external"}) == {"source": "external", "requester": "", "pane_id": ""}


# ── what the chat is told ──────────────────────────────────────────────────

NOTICES = ["api_key_auto_switch_on", "api_key_auto_switch_off", "api_key_allow_agents_on", "api_key_allow_agents_off",
           "api_key_reminder_set", "api_key_reminder_clear", "failover_policy", "account_order_set",
           "account_order_clear", "setting_on", "setting_off"]


@pytest.mark.parametrize("lang", list(notices.STRINGS))
@pytest.mark.parametrize("notice", NOTICES)
def test_every_chat_sentence_reads_whole_in_every_language(lang: str, notice: str) -> None:
    payload = {"notice": notice, "pane": "lead", "name": "Backup", "amount": "50", "cli": "Claude Code",
               "mode": "auto", "setting": LOOP}
    text = notices.text(lang, f"account_change_{notice}", **direct.chat_words(lang, payload))
    assert "{" not in text and "lead" in text, text
    for raw in ("agentTeam", "autoSwitch", "allowAgents", "auto_switch", "api_key", "failover"):
        assert raw not in text, (lang, text)
    if lang != "en-US":
        assert text != notices.text("en-US", f"account_change_{notice}", **direct.chat_words("en-US", payload))


def test_the_chat_sentence_words_the_mode_and_the_setting() -> None:
    zh = direct.chat_words("zh-TW", {"pane": "", "mode": "auto", "setting": FOLLOW})
    assert zh["who"] == "外部工具" and zh["mode"] == "自動切換" and zh["setting"] == reg.display_name(FOLLOW, "zh-TW")
    assert notices.text("zh-TW", "account_change_api_key_auto_switch_on",
                        **direct.chat_words("zh-TW", {"pane": "X", "name": "Y"})) == \
        "分格「X」把 API 金鑰「Y」設為額度用完時可自動切換"


# ── the quota switch policy ────────────────────────────────────────────────


@pytest.fixture
def failover(monkeypatch: pytest.MonkeyPatch) -> Failover:
    fake = Failover()
    monkeypatch.setattr(app, "quota_failover", fake, raising=False)
    return fake


async def test_the_policy_is_set_at_once_recorded_and_told(gate, told, failover) -> None:
    out = await system_tools.cli_failover_set_policy(mode="auto", ctx=None)
    assert out["ok"] is True and out["status"] == "executed" and failover.mode == "auto", out
    assert gate["seen"]["announced"] == [] and change_gate.audit().recent() == []
    [row] = direct.change_log().recent()
    assert (row["source"], row["requester"], row["kind"], row["field"], row["before"], row["after"]) == (
        "agent", "lead", "failover-policy", "mode", "notify", "auto")
    assert told == [{"notice": "failover_policy", "pane": "lead", "mode": "auto"}]
    # A receipt still works; it is recorded as where the instruction came from.
    out = await system_tools.cli_failover_set_policy(mode="off", ctx=None, user_instruction=_receipt())
    assert out["status"] == "executed" and direct.change_log().recent()[0]["source"] == "local"


async def test_setting_the_policy_it_already_has_records_and_tells_nothing(gate, told, failover) -> None:
    out = await system_tools.cli_failover_set_policy(mode="notify", ctx=None)
    assert out["ok"] is True and out["status"] == "executed" and failover.mode == "notify", out
    assert direct.change_log().recent() == [] and told == []
    # A real change after it is still recorded and told.
    await system_tools.cli_failover_set_policy(mode="auto", ctx=None)
    assert len(direct.change_log().recent()) == 1 and told == [{"notice": "failover_policy", "pane": "lead", "mode": "auto"}]


async def test_an_unknown_mode_changes_and_tells_nothing(gate, told, failover) -> None:
    out = await system_tools.cli_failover_set_policy(mode="sometimes", ctx=None)
    assert out["ok"] is False and failover.mode == "notify" and told == []


async def test_the_policy_asks_when_direct_changes_are_off(gate, told, failover, monkeypatch) -> None:
    monkeypatch.setattr(direct, "DIRECT_APPLY", False)
    out = await system_tools.cli_failover_set_policy(mode="auto", ctx=None)
    _pending(out, gate)
    assert failover.mode == "notify" and told == []


# ── the two switching settings ─────────────────────────────────────────────


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    async def tell(payload: dict[str, Any]) -> None:
        sent.append(payload)

    monkeypatch.setattr(direct, "_tell_chats", tell)
    yield sent
    direct._reset_for_test()


@pytest.mark.parametrize("key", [LOOP, FOLLOW])
async def test_the_two_settings_are_written_at_once_recorded_and_told(env: Env, chat, key: str) -> None:
    assert reg.lookup(key).tier == "b"
    out = await settings_tools.settings_set(key, True, "loops should go on", None)
    assert out["ok"] is True and out["status"] == "applied" and out["value"] is True, out
    assert env.ui.get()[key] is True
    # The window's own change notice (with undo) shows it; no request, no card.
    assert [ev["type"] for ev in env.events] == [settings_changes.CHANGED_EVENT]
    [row] = settings_changes.audit().recent(key)
    assert (row["old"], row["new"], row["status"]) == (False, True, "applied")
    out = await settings_tools.settings_set(key, False, "back", None)
    assert out["status"] == "applied" and env.ui.get()[key] is False
    assert [(r["source"], r["requester"], r["kind"], r["field"], r["before"], r["after"])
            for r in direct.change_log().recent()] == [("agent", "lead", "setting", key, True, False),
                                                       ("agent", "lead", "setting", key, False, True)]
    assert chat == [{"notice": "setting_on", "pane": "lead", "setting": key},
                    {"notice": "setting_off", "pane": "lead", "setting": key}]


async def test_other_tier_b_settings_still_ask(env: Env, chat) -> None:
    out = await settings_tools.settings_set("agentTeam.resources.autoReclaim", False, "keep panes", None)
    assert out["status"] == "needs-user" and chat == []


async def test_the_two_settings_ask_when_direct_changes_are_off(env: Env, chat, monkeypatch) -> None:
    monkeypatch.setattr(direct, "DIRECT_APPLY", False)
    out = await settings_tools.settings_set(LOOP, True, "loops should go on", None)
    assert out["status"] == "needs-user" and chat == [] and LOOP not in env.ui.get()


# ── cli_failover_state shows the record ────────────────────────────────────


async def test_failover_state_lists_the_latest_changes(gate, told, failover, monkeypatch) -> None:
    monkeypatch.setattr(failover, "state", lambda: {"policy": failover.mode}, raising=False)
    await system_tools.cli_failover_set_policy(mode="auto", ctx=None)
    direct.change_log().record({"source": "agent", "requester": "lead"}, [_change()])
    state = await mcp.cli_failover_state(ctx=None)
    assert [(c["kind"], c["field"], c["after"]) for c in state["agentChanges"]] == [
        ("api-key", "autoSwitch", True), ("failover-policy", "mode", "auto")]
    assert set(state["agentChanges"][0]) == {"at", "source", "pane", "kind", "agentKey", "targetId", "field",
                                             "before", "after"}
    narrowed = await mcp.cli_failover_state(ctx=None, agent="codex")
    assert [c["kind"] for c in narrowed["agentChanges"]] == ["failover-policy"]
