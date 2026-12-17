"""Errors the app shows reach the main bot's direct chats, the same one once per 10 minutes
(channels.manager.notify_app_error)."""

from __future__ import annotations

import pytest

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels.base import Location

from .test_manager import Env, FakeClock, _make_env


@pytest.fixture
async def clocked(tmp_path):
    clock = FakeClock()
    e = await _make_env(tmp_path, clock)
    e.clock_ = clock
    e.store.remember_chat("telegram", mgr_mod._bot_key(e.tg), "7", "me", "direct", False, 1)  # noqa: SLF001
    e.store.bind("pane-dm", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    yield e
    await e.m.stop()
    e.db.close()


KEY = {"report_key": "pane.plans.delete-item-failed", "locale": "zh-TW"}


async def test_an_error_is_told_once_per_ten_minutes(clocked: Env) -> None:
    env = clocked
    assert await env.m.notify_app_error("toast.error", "Could not save the plan", **KEY)
    loc, text = env.tg.sent[-1]
    assert loc.chat_id == "7" and "Could not save the plan" in text and "錯誤" in text
    assert not await env.m.notify_app_error("toast.error", "Could not save the plan", **KEY)
    assert await env.m.notify_app_error("toast.error", "Another one", **KEY)
    env.clock_.t += mgr_mod.APP_ERROR_REPEAT_S + 1
    assert await env.m.notify_app_error("toast.error", "Could not save the plan", **KEY)
    assert sum("Could not save the plan" in t for _, t in env.tg.sent) == 2


async def test_a_window_left_crashed_says_to_reopen(clocked: Env) -> None:
    env = clocked
    assert await env.m.notify_app_error("renderer.reload_limit", "[main] renderer gone kind=main")
    text = env.tg.sent[-1][1]
    assert "重新開啟" in text and "[main]" not in text


async def test_a_toast_is_cleaned_before_it_reaches_the_chat(clocked: Env) -> None:
    env = clocked
    assert await env.m.notify_app_error("toast.error", "Could not\nsave\u202e the [plan](https://x.test)", **KEY)
    text = env.tg.sent[-1][1]
    assert "\n" not in text.split("：", 1)[-1] and "\u202e" not in text and "](" not in text


#: What reviewers saw reach the chat as itself: nothing in a toast without a known key does.
LEAKED = [
    "connect ECONNREFUSED 127.0.0.1:8765",
    "ETIMEDOUT",
    "EACCES: permission denied",
    "spawn EPERM",
    "SQLITE_BUSY: database is locked",
    "Failed to fetch",
    "fetch failed",
    "ws closed 1006",
    "ui.pane.reconnectMcp timed out",
    "mcp_manager.reload: timeout",
    "pipeline_start failed: PipelineAlreadyRunning",
    "unknown-pane-id",
    "ok=false error_code=NOT_FOUND",
    "agentTeam.yolo is locked",
    "runs/…/pipeline.log not found",
    "No such file or directory: 'runs/x/pipeline.log'",
]


@pytest.mark.parametrize("raw", LEAKED)
async def test_a_toast_without_a_known_key_is_told_in_plain_words_and_only_logged(clocked: Env, raw: str,
                                                                                caplog) -> None:
    import logging

    env = clocked
    with caplog.at_level(logging.INFO, logger="agent_team_backend.channels.manager"):
        assert await env.m.notify_app_error("toast.error", raw)
    text = env.tg.sent[-1][1]
    assert text == "⚠️ Navide 出現一個錯誤，剛才的動作可能沒有完成"
    assert raw in caplog.text


@pytest.mark.parametrize("raw", LEAKED[:3])
async def test_an_unknown_key_or_another_language_is_plain_words_too(clocked: Env, raw: str) -> None:
    env = clocked
    await env.m.notify_app_error("toast.error", raw, report_key="no.such.key", locale="zh-TW")
    assert raw not in env.tg.sent[-1][1]
    await env.m.notify_app_error("toast.error", raw + " again", report_key=KEY["report_key"], locale="en-US")
    assert raw not in env.tg.sent[-1][1]


#: Ordinary words a known toast carries: sent as they are, never mistaken for internals.
KEPT = [
    "上傳 450 個檔案時有 3 個失敗",
    "已刪除 404 號工單的附件",
    "Retry in 500 ms",
    "專案 [草稿] 無法開啟",
    "<notes.md>",
    "/Users/me/Projects/客戶 A/報告",
    "外掛「Error Lens」",
    "分格「Build-Error-Fix」",
]


@pytest.mark.parametrize("words", KEPT)
async def test_a_known_toast_reaches_the_chat_in_its_own_words(clocked: Env, words: str) -> None:
    env = clocked
    assert await env.m.notify_app_error("toast.error", words, **KEY)
    assert env.tg.sent[-1][1] == f"⚠️ Navide 出現錯誤：{words}"


async def test_a_pairing_requests_name_is_cleaned_in_the_global_pending(clocked: Env) -> None:
    env = clocked
    import time

    from agent_team_backend.channels.store import PairingRequest

    env.store.add_pairing(PairingRequest("telegram", "EEEEFFFF", "4242", "Eve\u202e\n[click](https://evil.test)",
                                         "4242", int(time.time())))
    await env.inbound("/pending", chat="7", thread="", direct=True)
    said = "\n".join(t for _, t in env.tg.sent)
    assert "Eve" in said and "‮" not in said and "](" not in said



#: A pane losing (or never reaching) its Navide tools is said as it is, in the chat's
#: language, whatever language the window showed it in (2026-12-17: told as an error the
#: user's own action may not have survived, in English).
MCP_TOASTS = [
    ("pane.terminal.mcp-disconnected-title",
     'Navide tools disconnected: lead: Pane "lead" lost its connection to the Navide tools.',
     "⚠️ 有分格和 Navide 工具的連線中斷了，Navide 正在自動重新連線"),
    ("pane.terminal.mcp-never-connected-title",
     'Navide tools not connected: lead: Pane "lead" has been up for 3 minutes and its Navide tools never connected.',
     "⚠️ 有分格還沒連上 Navide 工具，Navide 正在自動重新連線"),
]
#: Pane events: said as they are, only to chats related to that pane (2026-12-17: a pane
#: of another project told the main bot it had lost its tools).
PANE_TOASTS = MCP_TOASTS + [
    ("restore.session-not-found", "Couldn't find claude's previous conversation — opened a new one instead.",
     "⚠️ 有分格找不到先前的對話，已改開新對話"),
    ("pane.terminal.unofficial-cli", "The Claude Code in lead is not the official version and may not work properly.",
     "⚠️ 有分格用的 CLI 不是官方版本，可能無法正常運作"),
]
#: The whole computer's events: said as they are, to the main bot as before.
MACHINE_TOASTS = [
    ("label.plugin-backend-crash-loop", "The Navide plugin “Plans” keeps crashing. Navide keeps restarting it.",
     "⚠️ 有一個 Navide 外掛一直當掉，Navide 會繼續重新啟動它"),
    ("cli-health.override-missing", "The Claude Code install you chose (/opt/x) was not found, so Navide launches the default one.",
     "⚠️ 找不到你選擇的 CLI 安裝位置，Navide 先改用預設的那一個"),
]
#: Events another notice of their own already tells the related chats: never twice.
TOLD_TOASTS = [
    ("pipelineErrors.run.stalled", "Pipeline Build kept getting the same result at review and was paused."),
    ("cli-account.switch-interrupted", "Switching accounts interrupted the turn pane lead was running."),
    # disk_monitor's own notice (notify_disk_low) tells the main bot, in the chat's language
    # (2026-12-18: told again as an action of the user's that may not have finished).
    ("resource.disk-low-title", "Low disk space: The disk holding /Users/me/work has only 3.0 GB free (of 500.0 GB)."),
]


@pytest.mark.parametrize(("report_key", "raw", "said"), PANE_TOASTS)
@pytest.mark.parametrize("locale", ["en-US", "zh-TW", ""])
async def test_a_pane_event_is_said_as_it_is_in_the_chats_language_to_that_panes_chat(
    clocked: Env, report_key: str, raw: str, said: str, locale: str,
) -> None:
    env = clocked
    assert await env.m.notify_app_error("toast.error", raw, report_key=report_key, locale=locale, pane_id="pane-dm")
    assert env.tg.sent[-1] == (env.tg.sent[-1][0], said) and env.tg.sent[-1][0].chat_id == "7"


@pytest.mark.parametrize(("report_key", "raw", "said"), PANE_TOASTS)
async def test_a_pane_event_reaches_no_chat_the_pane_is_not_related_to(
    clocked: Env, report_key: str, raw: str, said: str,
) -> None:
    env = clocked  # chat "7" is the main bot's direct chat, bound to pane-dm only
    await env.m.notify_app_error("toast.error", raw, report_key=report_key, locale="zh-TW", pane_id="pane-other")
    await env.m.notify_app_error("toast.error", raw, report_key=report_key, locale="zh-TW")
    assert env.tg.sent == []


async def test_a_pane_event_reaches_its_commanders_chat(clocked: Env) -> None:
    env = clocked
    env.m._seams.pane_directory = lambda: [{"pane_id": "pane-kid", "spawned_by": "pane-dm"}]  # noqa: SLF001
    key, raw, said = PANE_TOASTS[0]
    await env.m.notify_app_error("toast.error", raw, report_key=key, locale="zh-TW", pane_id="pane-kid")
    assert [(loc.chat_id, text) for loc, text in env.tg.sent] == [("7", said)]


async def test_each_pane_losing_its_tools_is_told(clocked: Env) -> None:
    env = clocked
    env.store.bind("pane-two", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    key, raw, _ = PANE_TOASTS[0]
    assert await env.m.notify_app_error("toast.error", raw, report_key=key, locale="zh-TW", pane_id="pane-dm")
    assert await env.m.notify_app_error("toast.error", raw, report_key=key, locale="zh-TW", pane_id="pane-two")
    assert not await env.m.notify_app_error("toast.error", raw, report_key=key, locale="zh-TW", pane_id="pane-two")


@pytest.mark.parametrize(("report_key", "raw", "said"), MACHINE_TOASTS)
@pytest.mark.parametrize("locale", ["en-US", "zh-TW", ""])
async def test_a_computer_event_is_said_as_it_is_to_the_main_bot(
    clocked: Env, report_key: str, raw: str, said: str, locale: str,
) -> None:
    env = clocked
    assert await env.m.notify_app_error("toast.error", raw, report_key=report_key, locale=locale)
    assert [(loc.chat_id, text) for loc, text in env.tg.sent] == [("7", said)]


@pytest.mark.parametrize(("report_key", "raw"), TOLD_TOASTS)
async def test_an_event_its_own_notice_tells_is_not_told_twice(clocked: Env, report_key: str, raw: str) -> None:
    env = clocked
    await env.m.notify_app_error("toast.error", raw, report_key=report_key, locale="zh-TW", pane_id="pane-dm")
    assert env.tg.sent == []


async def test_a_lost_connection_is_said_in_english_to_an_english_chat(clocked: Env) -> None:
    env = clocked
    await env.m.set_chat_language("en-US")
    key, raw, _ = MCP_TOASTS[0]
    await env.m.notify_app_error("toast.error", raw, report_key=key, locale="zh-TW", pane_id="pane-dm")
    assert env.tg.sent[-1][1] == "⚠️ A pane lost its connection to the Navide tools; Navide is reconnecting it automatically"
