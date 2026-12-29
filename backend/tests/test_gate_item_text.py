"""How a change-gate card and summary word an item: settings in the chat's
language, and what tells same-named bots, chats, panes and plugins apart."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import change_gate_text, settings_registry
from agent_team_backend.mcp_server import channel_tools
from agent_team_backend.mcp_server import server as core


def _setting(key: str, old: Any, new: Any) -> dict[str, Any]:
    return {"id": key, "label": "English title", "detail": {"setting": key, "from": old, "to": new}}


def test_every_setting_an_instruction_may_change_has_both_names() -> None:
    gated = {s.key for s in settings_registry.specs() if s.tier == "b"}
    assert gated <= set(settings_registry.NAMES), gated - set(settings_registry.NAMES)


@pytest.mark.parametrize("spec", [s for s in settings_registry.specs() if s.tier == "b"],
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
    assert change_gate_text.item_text(item, "en-US") == "Helper (Telegram · another has this name)"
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


async def test_a_package_chosen_name_is_one_clean_line_of_at_most_80(monkeypatch) -> None:
    monkeypatch.setattr(core, "request_host_marketplace_query", _host([], {}))
    assert (await core._plugin_shown(None, "a.b", "1.0.0", listing={"name": "Plan\x1b[31m\u202e Board\n\tPro"}))[0] == (
        "Plan [31m Board Pro 1.0.0")
    long = (await core._plugin_shown(None, "a.b", "1.0.0", listing={"name": "x" * 200}))[0]
    assert long == "x" * 79 + "\u2026 1.0.0"
    assert await core._plugin_shown(None, "a.b", "1.0.0", listing={"name": "\x00\x07"}) == ("b 1.0.0", "")


#: Blank-looking fillers and invisible characters around a made-up question.
FAKE = "Notes\u3164\u2800\u115f\u1160\uffa0\u200b\u00ad\n\nlead 想修改設定，要執行嗎？\u2028✅ 執行"


@pytest.mark.parametrize("lang", ["zh-TW", "en-US"])
async def test_fillers_and_a_fake_question_in_a_name_stay_inside_its_line(monkeypatch, lang) -> None:
    monkeypatch.setattr(core, "request_host_marketplace_query", _host([], {}))
    label, qualifier = await core._plugin_shown(None, "acme.notes", "1.0.0", listing={"name": FAKE})
    assert label == "Notes lead 想修改設定，要執行嗎？ ✅ 執行 1.0.0"
    bot = {"id": "telegram/a", "label": FAKE, "detail": {"qualifier": "Telegram"}}
    chat = {"id": "b", "label": "x", "detail": {"pane": "Dev", "chat": FAKE, "chat_kind": "group", "bot": FAKE}}
    for kind, item in (("plugin.install", {"id": "acme.notes", "label": label, "detail": {"qualifier": qualifier}}),
                       ("channel_bot.remove", bot), ("channel.bind", chat)):
        card = change_gate_text.card_text({"kind": kind, "items": [item], "requester": {"pane_name": "lead"}}, lang)
        lines = card.split("\n")
        assert lines[0].startswith("lead ") and "Notes" not in lines[0]
        assert lines[1].startswith("\u2022 ") and "Notes lead" in lines[1]
        assert not any(ch in card for ch in "\u3164\u2800\u115f\u1160\uffa0\u200b\u00ad\u2028")
        assert not any(line.startswith(("lead 想", "✅")) for line in lines[1:])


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


#: (kind, one item zh, three items zh, one item en, three items en)
ASKS = [
    ("channel_bot.remove", "lead 想刪除機器人，要執行嗎？", "lead 想刪除 3 個機器人，要執行嗎？",
     "lead wants to remove a bot. Go ahead?", "lead wants to remove 3 bots. Go ahead?"),
    ("channel.bind", "lead 想綁定聊天室，要執行嗎？", "lead 想綁定 3 個聊天室，要執行嗎？",
     "lead wants to bind a chat. Go ahead?", "lead wants to bind 3 chats. Go ahead?"),
    ("skill.install", "lead 想安裝技能，要執行嗎？", "lead 想安裝 3 個技能，要執行嗎？",
     "lead wants to install a skill. Go ahead?", "lead wants to install 3 skills. Go ahead?"),
    ("skill.delivery", "lead 想把技能提供給更多 CLI，要執行嗎？", "lead 想把 3 個技能提供給更多 CLI，要執行嗎？",
     "lead wants to give a skill to more CLIs. Go ahead?", "lead wants to give 3 skills to more CLIs. Go ahead?"),
    ("plugin.install", "lead 想安裝外掛，要執行嗎？", "lead 想安裝 3 個外掛，要執行嗎？",
     "lead wants to install a plugin. Go ahead?", "lead wants to install 3 plugins. Go ahead?"),
    ("plugin.update", "lead 想更新外掛，要執行嗎？", "lead 想更新 3 個外掛，要執行嗎？",
     "lead wants to update a plugin. Go ahead?", "lead wants to update 3 plugins. Go ahead?"),
    ("plugin.rollback", "lead 想把外掛退回舊版，要執行嗎？", "lead 想把 3 個外掛退回舊版，要執行嗎？",
     "lead wants to roll back a plugin. Go ahead?", "lead wants to roll back 3 plugins. Go ahead?"),
    ("plugin.remove", "lead 想移除外掛，保留資料，要執行嗎？", "lead 想移除 3 個外掛，保留資料，要執行嗎？",
     "lead wants to remove a plugin, keeping the data. Go ahead?",
     "lead wants to remove 3 plugins, keeping the data. Go ahead?"),
    ("plugin.purge", "lead 想移除外掛，並刪除資料，要執行嗎？", "lead 想移除 3 個外掛，並刪除資料，要執行嗎？",
     "lead wants to remove a plugin and delete the data. Go ahead?",
     "lead wants to remove 3 plugins and delete the data. Go ahead?"),
    ("plugin.enable", "lead 想啟用外掛，要執行嗎？", "lead 想啟用 3 個外掛，要執行嗎？",
     "lead wants to turn on a plugin. Go ahead?", "lead wants to turn on 3 plugins. Go ahead?"),
    ("plugin.install_file", "lead 想從本機檔案安裝外掛，要執行嗎？", "lead 想從本機檔案安裝 3 個外掛，要執行嗎？",
     "lead wants to install a plugin from a local file. Go ahead?",
     "lead wants to install 3 plugins from a local file. Go ahead?"),
    ("setting.set", "lead 想修改設定，要執行嗎？", "lead 想修改 3 項設定，要執行嗎？",
     "lead wants to change a setting. Go ahead?", "lead wants to change 3 settings. Go ahead?"),
]


@pytest.mark.parametrize(("kind", "zh1", "zh3", "en1", "en3"), ASKS, ids=[a[0] for a in ASKS])
def test_each_converged_kind_has_its_first_line(kind, zh1, zh3, en1, en3) -> None:
    def first(n: int, lang: str) -> str:
        items = [{"id": f"i{i}", "label": f"Item {i}"} for i in range(n)]
        return change_gate_text.card_text({"kind": kind, "items": items, "requester": {"pane_name": "lead"}},
                                          lang).split("\n")[0]

    assert (first(1, "zh-TW"), first(3, "zh-TW"), first(1, "en-US"), first(3, "en-US")) == (zh1, zh3, en1, en3)


@pytest.mark.parametrize(("error", "reason"), [
    ("not-applied", "cancelled"), ("interrupted", "interrupted"),
    ("the request names no version", "incomplete"),
    ("consent-required: going back to a kept file version needs ...", "consent-required"),
    ("the version kept for rollback is 1.0.0, not the approved 0.9.0", "version-gone"),
    ("fetch failed", "download-failed"), ("SIGNATURE_INVALID: ‮anything", "unknown"),
    ("Error invoking remote method 'plugins:prepareInstall': PluginVerifyError: package digest x", "signature"),
    ("Error invoking remote method 'plugins:prepareInstall': RegistryTrustError: bad", "signature"),
    # A revoked file is only warned of on the card: no request finishes with it.
    ("signature-revoked", "unknown"),
])
def test_a_plugin_failure_reads_as_the_windows_own_reason(error: str, reason: str) -> None:
    assert change_gate_text.failure_reason(error) == reason


def test_a_done_plugin_summary_drops_the_note_that_only_held_before() -> None:
    item = {"id": "acme.notes", "label": "Notes"}
    for lang in ("zh-TW", "en"):
        text = change_gate_text.summary_text({"kind": "plugin.install", "items": [item]}, lang)
        assert text.split("\n") == [change_gate_text._VERBS[lang]["plugin.install"], "• Notes"]


def test_a_plugin_failure_reason_reads_as_the_windows_own_notice() -> None:
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    # Whole paths: CI's path filter (scripts/ci-changed-scopes.mjs) reads them.
    for code, file in (("zh-TW", "src/renderer/src/i18n/locales/zh-TW.json"),
                       ("en", "src/renderer/src/i18n/locales/en-US.json")):
        shown = json.loads((root / file).read_text(encoding="utf-8"))["plugin-request"]["auto"]["reason"]
        assert change_gate_text._FAILURE_REASONS[code] == shown


@pytest.mark.parametrize("key", ["telemetry.usage_enabled", "telemetry.crash_enabled"])
def test_turning_statistics_on_says_that_nothing_is_sent_yet(monkeypatch, key: str) -> None:
    import json
    from pathlib import Path

    from agent_team_backend import telemetry

    locales = Path(__file__).resolve().parents[2] / "src" / "renderer" / "src" / "i18n" / "locales"
    for code in change_gate_text.LOCALES:
        name = "en-US" if code == "en" else code
        note = json.loads((locales / f"{name}.json").read_text(encoding="utf-8"))["settings"]["privacy"]["not-sent-yet"]
        for new, ready, said in ((True, False, True), (False, False, False), (True, True, False)):
            monkeypatch.setattr(telemetry, "SERVICE_READY", ready)
            card = {"kind": "setting.set", "items": [_setting(key, not new, new)], "summary": "", "actor": "p"}
            assert (note in change_gate_text.card_text(card, name)) is said, (code, new, ready)


def test_widening_the_permission_bypass_says_what_it_means_and_when() -> None:
    yolo = {"kind": "setting.set", "items": [_setting("agentTeam.yolo", False, True)], "summary": "", "actor": "p"}
    text = change_gate_text.card_text(yolo, "zh-TW")
    assert "開啟後，所有 CLI 都不再詢問權限。" in text and "已開著的分格要重開才會生效。" in text, text
    one = {"kind": "setting.set", "items": [_setting("agentTeam.cliPermission.claude", "inherit", "force-on")],
           "summary": "", "actor": "p"}
    text = change_gate_text.card_text(one, "zh-TW")
    assert "claude" in text and "跟隨全域 → 一律略過" in text and "已開著的分格要重開才會生效。" in text, text
    assert "force-on" not in text and "inherit" not in text


def test_widening_guard_allow_prefixes_lists_the_added_ones() -> None:
    req = {"kind": "setting.set", "items": [_setting("guard.allow_prefixes", ["git log"], ["git log", "git push"])],
           "summary": "", "actor": "p"}
    zh = change_gate_text.card_text(req, "zh-TW")
    assert "新增：git push" in zh and "新增：git log" not in zh, zh
    assert "Added: git push" in change_gate_text.card_text(req, "en-US")


@pytest.mark.parametrize(("lang", "line"), [
    ("zh-TW", "已開啟 YOLO，所有 CLI 之後都不會再詢問權限。"),
    ("en", "YOLO is on; no CLI will ask for permission from now on."),
])
def test_the_summary_after_turning_yolo_on_says_what_it_means(lang: str, line: str) -> None:
    def summary(old: bool, new: bool) -> list[str]:
        item = {"id": "agentTeam.yolo", "name": "YOLO", "detail": {"setting": "agentTeam.yolo", "from": old, "to": new}}
        return change_gate_text.summary_text({"kind": "setting.set", "items": [item]}, lang).splitlines()
    assert line in summary(False, True)
    assert line not in summary(True, False)


@pytest.mark.parametrize(("lang", "line"), [
    ("zh-TW", "已讓 claude 一律略過權限詢問，之後不會再詢問。"),
    ("en", "claude now skips permission prompts."),
])
def test_the_summary_after_one_clis_bypass_is_turned_on_says_what_it_means(lang: str, line: str) -> None:
    def summary(old: str, new: str) -> list[str]:
        key = "agentTeam.cliPermission.claude"
        item = {"id": key, "name": "claude", "detail": {"setting": key, "from": old, "to": new}}
        return change_gate_text.summary_text({"kind": "setting.set", "items": [item]}, lang).splitlines()
    assert line in summary("inherit", "force-on")
    assert line not in summary("force-on", "inherit")
    assert line not in summary("inherit", "force-off")
