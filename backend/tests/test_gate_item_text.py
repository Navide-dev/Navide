"""How a change-gate card and summary word an item: settings in the chat's
language, and what tells same-named bots, chats, panes and plugins apart."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import change_gate_text, settings_changes, settings_registry
from agent_team_backend.mcp_server import channel_tools
from agent_team_backend.mcp_server import server as core


def _setting(key: str, old: Any, new: Any) -> dict[str, Any]:
    return {"id": key, "label": "English title", "detail": {"setting": key, "from": old, "to": new}}


def test_every_setting_an_instruction_may_change_has_both_names() -> None:
    gated = {s.key for s in settings_registry.specs() if s.tier == "b"} - set(settings_changes.MAIN_WINDOW_ONLY)
    assert gated <= set(settings_registry.NAMES), gated - set(settings_registry.NAMES)


@pytest.mark.parametrize("spec", [s for s in settings_registry.specs()
                                  if s.tier == "b" and s.key not in settings_changes.MAIN_WINDOW_ONLY],
                         ids=lambda s: s.key)
def test_each_settings_card_line_reads_in_the_chats_language(spec) -> None:
    new = {"bool": not spec.default, "limit": "unlimited", "enum": "manual"}.get(spec.type, 5)
    for lang, name in (("zh-TW", settings_registry.NAMES[spec.key][0]), ("en-US", settings_registry.NAMES[spec.key][1])):
        line = change_gate_text.item_text(_setting(spec.key, spec.default, new), lang)
        assert line.startswith(name) and "English title" not in line
        assert "True" not in line and "False" not in line and "None" not in line and "unlimited" not in line


@pytest.mark.parametrize(("key", "old", "new", "zh", "en"), [
    ("agentTeam.resources.autoReclaim", True, False, "開啟 → 關閉", "On → Off"),
    ("agentTeam.resources.idleMinutes", 10, 30, "10 分鐘 → 30 分鐘", "10 min → 30 min"),
    ("scheduler.settings.agent_min_every_ms", 60_000, 300_000, "1 分鐘 → 5 分鐘", "1 min → 5 min"),
    ("scheduler.settings.max_every_ms", 31_622_400_000, None, "366 天 → 不限", "366 days → No limit"),
    ("agentTeam.plugins.uploadTotalMb", 2048, "unlimited", "2048 MB → 不限", "2048 MB → No limit"),
    ("agentTeam.limits.focusedReclaimHours", 0, 6, "關閉 → 6 小時", "Off → 6 h"),
    ("agentTeam.resources.maxLiveClisMode", "auto", "manual", "自動 → 手動", "Automatic → Manual"),
])
def test_values_carry_their_words_and_units(key, old, new, zh, en) -> None:
    assert change_gate_text.item_text(_setting(key, old, new), "zh-TW").endswith(zh)
    assert change_gate_text.item_text(_setting(key, old, new), "en-US").endswith(en)


def test_a_settings_card_names_the_setting_once() -> None:
    req = {"kind": "setting.set", "items": [_setting("agentTeam.resources.idleMinutes", 10, 30)],
           "summary": "", "actor": "p"}
    card = change_gate_text.card_text(req, "zh-TW")
    assert "閒置多久才回收：10 分鐘 → 30 分鐘" in card and "English title" not in card and "setting" not in card


def test_a_qualifier_follows_the_label_in_each_language() -> None:
    item = {"id": "telegram/a", "label": "Helper", "detail": {"qualifier": "Telegram"}}
    assert change_gate_text.item_text(item, "zh-TW") == "Helper（Telegram）"
    assert change_gate_text.item_text(item, "en-US") == "Helper (Telegram)"


class _Bots:
    def __init__(self, bots: list[tuple[str, str, str, str]]) -> None:
        self.bots = bots

    def list(self) -> dict[str, Any]:
        platforms: dict[str, list] = {}
        for platform, account, name, identity in self.bots:
            platforms.setdefault(platform, []).append(
                {"account": account, "name": name, "status": {"identity": identity}})
        return {"platforms": [{"platform": p, "accounts": a} for p, a in platforms.items()]}


def test_a_bot_is_named_with_its_platform() -> None:
    m = _Bots([("telegram", "a", "Helper", "@helper_bot"), ("telegram", "b", "Other", "@other_bot")])
    assert channel_tools._bot_item(m, "telegram", "a") == ("Helper", {"qualifier": "Telegram"})


def test_same_named_bots_are_told_apart_by_their_handle() -> None:
    m = _Bots([("telegram", "a", "Helper", "@helper_bot"), ("telegram", "b", "Helper", "@helper2_bot"),
               ("discord", "c", "Helper", "")])
    assert channel_tools._bot_item(m, "telegram", "a")[1] == {"qualifier": "Telegram · @helper_bot"}
    assert channel_tools._bot_item(m, "telegram", "b")[1] == {"qualifier": "Telegram · @helper2_bot"}
    assert channel_tools._bot_item(m, "discord", "c")[1] == {"qualifier": "Discord", "same_name": True}


def test_a_same_named_bot_without_a_handle_never_shows_its_account_id() -> None:
    m = _Bots([("telegram", "acct-1", "Helper", ""), ("telegram", "acct-2", "Helper", "")])
    item = {"id": "telegram/acct-1", "label": "Helper", "detail": channel_tools._bot_item(m, "telegram", "acct-1")[1]}
    assert change_gate_text.item_text(item, "zh-TW") == "Helper（Telegram · 有同名項目）"
    assert change_gate_text.item_text(item, "en-US") == "Helper (Telegram · another has the same name)"
    assert "acct" not in change_gate_text.card_text({"kind": "channel_bot.remove", "items": [item]}, "zh-TW")


class _Chats(_Bots):
    def __init__(self, chats: dict[tuple[str, str], list[dict[str, Any]]]) -> None:
        super().__init__([(p, a, {"a": "Helper", "b": "Scout"}.get(a, a), "") for p, a in chats])
        self.chats = chats

    def locations(self, platform: str, account: str) -> dict[str, Any]:
        return {"locations": self.chats.get((platform, account), [])}

    def all_locations(self) -> dict[str, Any]:
        return {"bots": [{"platform": p, "account": a, "locations": c} for (p, a), c in self.chats.items()]}


def _bind_line(m, chat_id: str, account: str, lang: str) -> str:
    detail = {"pane": "Dev", **channel_tools._chat_item(m, "telegram", account, chat_id)}
    return change_gate_text.item_text({"id": "b", "label": "x", "detail": detail}, lang)


def test_same_titled_chats_are_told_apart_by_kind_and_bot_never_by_id() -> None:
    m = _Chats({("telegram", "a"): [{"chat_id": "-100123", "title": "Team", "kind": "supergroup"},
                                    {"chat_id": "555", "title": "Neil", "kind": "private"}],
                ("telegram", "b"): [{"chat_id": "777", "title": "Team", "kind": "private"}]})
    assert _bind_line(m, "-100123", "a", "zh-TW") == "Dev → Team（群組 · Helper）"
    assert _bind_line(m, "777", "b", "zh-TW") == "Dev → Team（私訊 · Scout）"
    assert _bind_line(m, "777", "b", "en-US") == "Dev → Team (DM · Scout)"
    assert _bind_line(m, "555", "a", "zh-TW") == "Dev → Neil"
    for chat_id, account in (("-100123", "a"), ("777", "b"), ("555", "a")):
        assert chat_id not in _bind_line(m, chat_id, account, "zh-TW")


def test_a_chat_without_a_title_says_so_rather_than_naming_its_id() -> None:
    m = _Chats({("telegram", "a"): [{"chat_id": "-100123", "kind": "group"}]})
    assert _bind_line(m, "-100123", "a", "zh-TW") == "Dev → 群組（Helper）"
    assert _bind_line(m, "-100123", "a", "en-US") == "Dev → group (Helper)"


def test_same_named_panes_are_told_apart_by_their_workspace(monkeypatch) -> None:
    from agent_team_backend import agent_messaging

    mine = SimpleNamespace(pane_id="p1", name="Dev", workspace_path="/w/alpha")
    panes = [mine, SimpleNamespace(pane_id="p2", name="Dev", workspace_path="/w/beta"),
             SimpleNamespace(pane_id="p3", name="Ops", workspace_path="/w/beta")]
    monkeypatch.setattr(agent_messaging, "list_panes", lambda workspace_path=None: panes)
    assert channel_tools._pane_label(mine) == "Dev · alpha"
    assert channel_tools._pane_label(panes[2]) == "Ops"


def _host(installed: list[str], listing: dict[str, Any], names: dict[str, str] | None = None):
    async def query(q: dict[str, Any], caller=None) -> dict[str, Any]:
        if q["kind"] == "installed":
            return {"ok": True, "result": {"kind": "installed", "items": [
                {"id": i, "version": "1.0.0", **({"name": names[i]} if names and i in names else {})}
                for i in installed]}}
        return {"ok": True, "result": {"kind": "detail", "item": listing, "versions": ["1.0.0"], "card": {}}}
    return query


async def test_a_plugin_is_named_by_its_display_name_and_version(monkeypatch) -> None:
    monkeypatch.setattr(core, "request_host_marketplace_query",
                        _host(["acme.notes"], {"name": "Notes", "publisher": {"name": "Acme Inc."}}))
    assert await core._plugin_shown(None, "acme.notes", "1.2.0") == ("Notes 1.2.0", "")


async def test_same_named_plugins_name_publisher_and_namespace(monkeypatch) -> None:
    monkeypatch.setattr(core, "request_host_marketplace_query",
                        _host(["acme.notes", "other.notes"], {"name": "Notes", "publisher": {"name": "Acme Inc."}}))
    assert await core._plugin_shown(None, "acme.notes", "1.2.0") == ("Notes 1.2.0", "Acme Inc. · acme")


async def test_a_local_file_shows_its_own_name_never_the_registrys(monkeypatch) -> None:
    monkeypatch.setattr(core, "request_host_marketplace_query",
                        _host(["acme.notes"], {"name": "Acme Notes", "publisher": {"name": "Acme Inc."}}))
    assert await core._plugin_shown(None, "acme.notes", "9.9.9", listing={"name": "Plan Board"}) == (
        "Plan Board 9.9.9", "")
    assert await core._plugin_shown(None, "acme.notes", "9.9.9", listing={}) == ("notes 9.9.9", "")


def test_a_package_chosen_name_is_one_clean_line_of_at_most_80() -> None:
    assert core._card_name("Plan\x1b[31m\u202e Board\n\tPro") == "Plan[31m Board Pro"
    assert len(core._card_name("x" * 200)) == 80 and core._card_name("x" * 200).endswith("…")
    assert core._card_name(None) == "" and core._card_name("\x00\x07") == ""


async def test_a_plugin_the_registry_does_not_list_falls_back_to_its_short_name(monkeypatch) -> None:
    monkeypatch.setattr(core, "request_host_marketplace_query", _host(["other.notes"], {}))
    assert await core._plugin_shown(None, "acme.notes", "0.1.0") == ("notes 0.1.0", "acme")


def test_chats_alike_in_title_kind_and_bot_say_another_has_the_same_name() -> None:
    m = _Chats({("telegram", "a"): [{"chat_id": "-1001", "title": "Team", "kind": "group"},
                                    {"chat_id": "-1002", "title": "Team", "kind": "group"}]})
    assert _bind_line(m, "-1001", "a", "zh-TW") == "Dev → Team（群組 · Helper · 有同名項目）"
    assert "-100" not in _bind_line(m, "-1002", "a", "en-US")


async def test_a_local_file_named_like_an_installed_plugin_shows_its_namespace(monkeypatch) -> None:
    monkeypatch.setattr(core, "request_host_marketplace_query",
                        _host(["acme.notes"], {}, names={"acme.notes": "Notes"}))
    label, qualifier = await core._plugin_shown(None, "acme-fake.helper", "1.2.0", listing={"name": "Notes"})
    item = {"id": "acme-fake.helper", "label": label, "detail": {"qualifier": qualifier}}
    assert change_gate_text.item_text(item, "zh-TW") == "Notes 1.2.0（acme-fake）"
    assert change_gate_text.item_text(item, "en-US") == "Notes 1.2.0 (acme-fake)"


async def test_full_width_and_case_do_not_hide_a_same_name(monkeypatch) -> None:
    monkeypatch.setattr(core, "request_host_marketplace_query",
                        _host(["acme.notes"], {}, names={"acme.notes": "Plan Board"}))
    assert await core._plugin_shown(None, "acme-fake.helper", "1.2.0", listing={"name": "ＰＬＡＮ ｂｏａｒｄ"}) == (
        "ＰＬＡＮ ｂｏａｒｄ 1.2.0", "acme-fake")  # shown as written; only the comparison folds


async def test_a_registry_plugin_named_like_an_installed_one_names_publisher_and_namespace(monkeypatch) -> None:
    monkeypatch.setattr(core, "request_host_marketplace_query",
                        _host(["other.board"], {"name": "Plan Board", "publisher": {"name": "Acme Inc."}},
                              names={"other.board": "plan board"}))
    assert await core._plugin_shown(None, "acme.planner", "2.0.0") == ("Plan Board 2.0.0", "Acme Inc. · acme")


async def test_differently_named_plugins_get_no_qualifier(monkeypatch) -> None:
    monkeypatch.setattr(core, "request_host_marketplace_query",
                        _host(["acme.notes"], {}, names={"acme.notes": "Notes"}))
    assert await core._plugin_shown(None, "acme-fake.helper", "1.2.0", listing={"name": "Helper"}) == (
        "Helper 1.2.0", "")
