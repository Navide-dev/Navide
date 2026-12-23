"""A scheduled message that missed its pane is told to the chats the job concerns:
those bound to the target pane (a parked binding still names its old id) and the
owner's — the owner pane's chats, or the main bot's direct chats for the user's
own job. Fake manager, no adapters."""

from __future__ import annotations

from types import MethodType, SimpleNamespace
from typing import Any

from agent_team_backend.channels import notices
from agent_team_backend.channels.manager import ChannelManager
from agent_team_backend import prompt_skills


async def _app_lang(ui_settings: Any) -> str:
    """The fake manager's chat language: none chosen, so the App's."""
    return prompt_skills.language(await ui_settings())

LIVE = {"owner-1", "other-2"}


def _binding(chat: str, pane_id: str) -> Any:
    loc = SimpleNamespace(key=lambda: chat, name=chat)
    return SimpleNamespace(location=lambda: loc, platform="telegram", pane_id=pane_id)


def _manager(bindings: list[Any], main_bot_chats: list[Any], sent: list[tuple[str, str]]) -> Any:
    async def send(location: Any, text: str, **_: Any) -> None:
        sent.append((location.name, text))

    async def ui_settings() -> dict[str, Any]:
        return {}

    fake = SimpleNamespace(
        store=SimpleNamespace(bindings=lambda: bindings),
        _main_bot_chats=lambda: main_bot_chats,
        _ui_settings=ui_settings, _lang=lambda: _app_lang(ui_settings),
        _seams=SimpleNamespace(resolve_pane=lambda p: p if p in LIVE else ""),
        mirror=SimpleNamespace(send=send),
    )
    fake.notify_schedule_not_sent = MethodType(ChannelManager.notify_schedule_not_sent, fake)
    fake._schedule_chats = MethodType(ChannelManager._schedule_chats, fake)
    fake._send_notice = MethodType(ChannelManager._send_notice, fake)
    return fake


BINDINGS = [_binding("podcast-chat", "gone-1"), _binding("owner-chat", "owner-1"),
            _binding("other-chat", "other-2")]


async def test_a_users_job_reaches_the_target_chat_and_the_main_bot() -> None:
    sent: list[tuple[str, str]] = []
    dm = _binding("main-dm", "other-2")
    m = _manager(BINDINGS, [dm, BINDINGS[0]], sent)
    n = await m.notify_schedule_not_sent(name="每週 AI 快報", target_pane_id="gone-1", workspace="/ws")
    assert [chat for chat, _ in sent] == ["podcast-chat", "main-dm"]
    assert n == 2
    zh = notices.STRINGS[notices.DEFAULT_LANGUAGE]
    assert "每週 AI 快報" in sent[0][1] and zh["schedule_reason_gone"] in sent[0][1]


async def test_a_panes_job_reaches_its_owner_not_the_main_bot() -> None:
    sent: list[tuple[str, str]] = []
    m = _manager(BINDINGS, [_binding("main-dm", "x")], sent)
    await m.notify_schedule_not_sent(name="watch", target_pane_id="gone-1", workspace="/ws",
                                     wake_code="quota", owner_pane_id="owner-1")
    assert sorted(chat for chat, _ in sent) == ["owner-chat", "podcast-chat"]
    assert "quota" in sent[0][1]


def test_every_language_has_the_notice() -> None:
    for lang in notices.STRINGS:
        for key in ("schedule_not_sent", "schedule_reason_gone", "schedule_reason_wake"):
            assert notices.STRINGS[lang][key], (lang, key)
        notices.text(lang, "schedule_not_sent", name="n", reason=notices.text(lang, "schedule_reason_wake", code="c"))


async def test_a_spent_model_quota_names_the_model_and_its_reset(monkeypatch) -> None:
    import time as time_mod

    monkeypatch.setattr(time_mod, "localtime", time_mod.gmtime)
    sent: list[tuple[str, str]] = []
    m = _manager(BINDINGS, [], sent)
    n = await m.notify_schedule_not_sent(name="每週 AI 快報", target_pane_id="owner-1", workspace="/ws",
                                         owner_pane_id="owner-1", job_id="j1",
                                         model="Fable", resets_at="2026-12-24T08:00:00Z")
    assert n == 1
    zh = notices.STRINGS[notices.DEFAULT_LANGUAGE]
    assert sent == [("owner-chat", zh["schedule_model_quota"].format(
        name="每週 AI 快報", model="Fable", reset="12/24 08:00"))]


async def test_a_spent_model_quota_without_a_reset_says_only_the_model() -> None:
    sent: list[tuple[str, str]] = []
    m = _manager(BINDINGS, [], sent)
    await m.notify_schedule_not_sent(name="watch", target_pane_id="owner-1", workspace="/ws",
                                     owner_pane_id="owner-1", model="Opus")
    zh = notices.STRINGS[notices.DEFAULT_LANGUAGE]
    assert sent == [("owner-chat", zh["schedule_model_quota_no_reset"].format(name="watch", model="Opus"))]


def test_every_language_has_the_model_quota_notice() -> None:
    assert len(notices.STRINGS) == 11
    for lang in notices.STRINGS:
        text = notices.text(lang, "schedule_model_quota", name="N", model="M", reset="R")
        bare = notices.text(lang, "schedule_model_quota_no_reset", name="N", model="M")
        assert all(part in text for part in ("N", "M", "R")), lang
        assert "N" in bare and "M" in bare, lang
