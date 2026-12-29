"""Sign-in lapses are told once, to the windows and the main bot's direct chat, and a
recovery clears them (plan 0-2-51_e543ff, D). No credential reaches either. Fake
broadcast, fake channel manager; the data dir is the test's own (conftest)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import identity_notice, server_link
from agent_team_backend.channels import quick_menu
from agent_team_backend import prompt_skills


async def _app_lang(ui_settings: Any) -> str:
    """The fake manager's chat language: none chosen, so the App's."""
    return prompt_skills.language(await ui_settings())


def _fake_token() -> str:
    # Built at run time: no credential-shaped literal in the repository.
    return "".join(["ghp", "_", "Zq8", "x" * 30, "7Lm"])


class Manager:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.states: dict[str, tuple[str | None, str]] = {}

    async def notify_identity(self, kind: str, status: str, **kw: Any) -> None:
        self.sent.append({"kind": kind, "status": status, **kw})

    def bot_login_states(self) -> dict[str, tuple[str | None, str]]:
        return dict(self.states)


@pytest.fixture
def wired(monkeypatch):
    from agent_team_backend import app, channels

    identity_notice._reset_for_tests()
    events: list[dict[str, Any]] = []

    async def broadcast(event: dict[str, Any]) -> None:
        events.append(event)

    manager = Manager()
    monkeypatch.setattr(app, "broadcast_main_windows", broadcast, raising=False)
    monkeypatch.setattr(channels, "get_manager", lambda: manager)
    monkeypatch.setattr(server_link, "_link", None)
    yield SimpleNamespace(events=events, manager=manager)
    identity_notice._reset_for_tests()


def _types(events: list[dict[str, Any]]) -> list[str]:
    return [e["type"] for e in events]


def test_the_same_lapse_is_told_once(wired):
    async def run() -> None:
        assert await identity_notice.report("cli", "claude:p-1", "needs-login", "Work") == "notify"
        assert await identity_notice.report("cli", "claude:p-1", "needs-login", "Work") is None
        assert await identity_notice.report("cli", "claude:p-1", "needs-login", "Work") is None

    asyncio.run(run())
    assert _types(wired.events) == [identity_notice.EVENT]
    assert len(wired.manager.sent) == 1
    assert wired.manager.sent[0]["kind"] == "cli" and wired.manager.sent[0]["label"] == "Work"


def test_a_recovery_clears_and_the_next_lapse_is_told_again(wired):
    async def run() -> None:
        await identity_notice.report("marketplace", "registry", "expiring", days=2)
        assert await identity_notice.report("marketplace", "registry", "ok") == "clear"
        assert await identity_notice.report("marketplace", "registry", "ok") is None
        assert await identity_notice.report("marketplace", "registry", "expiring", days=2) == "notify"

    asyncio.run(run())
    assert _types(wired.events) == [identity_notice.EVENT, identity_notice.CLEARED_EVENT, identity_notice.EVENT]
    assert wired.events[1]["payload"]["key"] == "marketplace:registry"
    assert len(wired.manager.sent) == 2  # the recovery itself is not pushed to the chat


def test_a_different_lapse_of_the_same_thing_is_told(wired):
    async def run() -> None:
        await identity_notice.report("marketplace", "registry", "expiring", days=1)
        assert await identity_notice.report("marketplace", "registry", "expired") == "notify"

    asyncio.run(run())
    assert [s["status"] for s in wired.manager.sent] == ["expiring", "expired"]


def test_a_restart_does_not_tell_a_told_lapse_again(wired):
    async def run() -> None:
        await identity_notice.report("bot", "telegram:default", "needs-login", "Main")
        identity_notice._reset_for_tests()  # the backend restarted: only the file remains
        assert await identity_notice.report("bot", "telegram:default", "needs-login", "Main") is None

    asyncio.run(run())
    assert len(wired.manager.sent) == 1


def test_no_credential_reaches_the_window_or_the_chat(wired):
    token = _fake_token()

    async def run() -> None:
        await identity_notice.report("bot", "telegram:default", "needs-login", f"bot {token}")

    asyncio.run(run())
    assert token not in repr(wired.events)
    assert token not in repr(wired.manager.sent)
    assert token[4:20] not in repr(wired.events) + repr(wired.manager.sent)
    assert wired.manager.sent[0]["label"] == "bot ***"


def test_an_account_email_is_masked(wired):
    email = "".join(["robin.", "work", "@", "example.com"])
    asyncio.run(identity_notice.report("cli", "claude:p-1", "needs-login", email))
    assert email not in repr(wired.events) + repr(wired.manager.sent)
    assert wired.manager.sent[0]["label"] == "r***@example.com"


def test_the_notified_file_holds_states_only(wired):
    token = _fake_token()
    asyncio.run(identity_notice.report("cli", "claude:p-1", "needs-login", token))
    text = identity_notice._state_path().read_text(encoding="utf-8")
    assert token not in text
    assert "needs-login" in text


def test_unknown_kinds_and_statuses_are_refused(wired):
    with pytest.raises(ValueError):
        asyncio.run(identity_notice.report("cloud", "account", "expiring"))
    with pytest.raises(ValueError):
        asyncio.run(identity_notice.report("nope", "x", "needs-login"))


def test_the_cloud_link_and_the_bots_are_read(wired, monkeypatch):
    link = SimpleNamespace(state=lambda: server_link.STATE_UNAUTHORIZED)
    monkeypatch.setattr(server_link, "_link", link)
    wired.manager.states = {"telegram:default": ("needs-login", "Main"), "slack:work": (None, "Work")}

    async def run() -> None:
        await identity_notice.check_once()
        await identity_notice.check_once()  # still the same lapses: nothing new
        link.state = lambda: server_link.STATE_CONNECTED
        wired.manager.states = {}  # the refused bot was removed
        await identity_notice.check_once()

    asyncio.run(run())
    told = [(e["payload"]["key"], e["type"]) for e in wired.events]
    assert told == [
        ("cloud:account", identity_notice.EVENT),
        ("bot:telegram:default", identity_notice.EVENT),
        ("cloud:account", identity_notice.CLEARED_EVENT),
        ("bot:telegram:default", identity_notice.CLEARED_EVENT),
    ]
    assert [(s["kind"], s["platform"]) for s in wired.manager.sent] == [("cloud", "account"), ("bot", "telegram")]


def test_a_connecting_cloud_link_changes_nothing(wired, monkeypatch):
    monkeypatch.setattr(server_link, "_link", SimpleNamespace(state=lambda: server_link.STATE_UNREACHABLE))
    asyncio.run(identity_notice.check_once())
    assert wired.events == []


class Session:
    def __init__(self, main: bool = True) -> None:
        self.sent: list[dict[str, Any]] = []
        self.navide_window = self.ui_bus_ready = main

    async def send_json(self, msg: dict[str, Any]) -> None:
        self.sent.append(msg)


def test_the_window_reports_only_what_it_sees(wired):
    session = Session()

    async def run() -> None:
        await identity_notice.handle_report(session, "1", "identity.report",
                                            {"kind": "cloud", "subject": "account", "status": "needs-login"})
        await identity_notice.handle_report(session, "2", "identity.report",
                                            {"kind": "cli", "subject": "claude:__default__", "status": "needs-login",
                                             "label": "Home"})

    asyncio.run(run())
    assert session.sent[0]["type"].endswith("error") or "error" in session.sent[0]
    assert session.sent[1]["payload"] == {"ok": True, "change": "notify"}
    assert len(wired.manager.sent) == 1


def test_only_a_main_window_may_report(wired):
    session = Session(main=False)
    asyncio.run(identity_notice.handle_report(session, "1", "identity.report",
                                              {"kind": "cli", "subject": "claude:p-1", "status": "needs-login",
                                               "label": "Work"}))
    assert "FORBIDDEN" in repr(session.sent)
    assert wired.events == [] and wired.manager.sent == []


@pytest.mark.parametrize("lang", sorted(quick_menu.STRINGS))
@pytest.mark.parametrize("kind,status", [(k, s) for k, ss in identity_notice.KIND_LAPSES.items() for s in ss])
def test_every_chat_text_exists_in_every_language(lang, kind, status):
    text = quick_menu.text(lang, f"identity_{kind}_{status.replace('-', '_')}", name="Main", platform="telegram",
                           days=3)
    assert text and "{" not in text


def test_the_manager_pushes_to_the_main_bot_direct_chats_only(monkeypatch):
    from agent_team_backend.channels import manager as manager_mod

    sent: list[tuple[Any, str]] = []
    owner = SimpleNamespace(location=lambda: "owner-chat", platform="telegram")

    async def send(loc: Any, text: str, **_: Any) -> None:
        sent.append((loc, text))

    async def ui_settings() -> dict[str, Any]:
        from agent_team_backend import prompt_skills

        return {prompt_skills.LANGUAGE_KEY: "en-US"}

    fake = SimpleNamespace(mirror=SimpleNamespace(send=send), _main_bot_chats=lambda: [owner], _ui_settings=ui_settings, _lang=lambda: _app_lang(ui_settings))
    asyncio.run(manager_mod.ChannelManager.notify_identity(fake, "bot", "needs-login", label="Main",
                                                           platform="telegram"))
    assert sent == [("owner-chat", quick_menu.text("en-US", "identity_bot_needs_login", name="Main",
                                                   platform="telegram", days=""))]


def test_bot_states_name_the_bot_and_never_its_credential():
    from agent_team_backend.channels import manager as manager_mod

    token = _fake_token()
    adapters = {
        ("telegram", "default"): SimpleNamespace(status=SimpleNamespace(lifecycle="blocked", identity="@main_bot")),
        ("slack", "work"): SimpleNamespace(status=SimpleNamespace(lifecycle="ready", identity="")),
        ("discord", "x"): SimpleNamespace(status=SimpleNamespace(lifecycle="recovering", identity="")),
    }
    accounts = {("slack", "work"): {"config": {"name": "Work"}, "secret": {"token": token}}}
    fake = SimpleNamespace(_adapters=adapters, store=SimpleNamespace(accounts=lambda: accounts))
    states = manager_mod.ChannelManager.bot_login_states(fake)
    assert states == {
        "telegram:default": ("needs-login", "@main_bot"),
        "slack:work": ("ok", "Work"),
        "discord:x": (None, "x"),
    }
    assert token not in repr(states)


# ── A claude login nearing its hard limit (cli "expiring") ──────────────────


def test_a_later_stage_of_an_expiring_login_is_told_again(wired):
    async def run() -> None:
        subject = "claude:p-1:expiry"
        assert await identity_notice.report("cli", subject, "expiring", "Work", days=7, stage="7") == "notify"
        assert await identity_notice.report("cli", subject, "expiring", "Work", days=6, stage="7") is None
        assert await identity_notice.report("cli", subject, "expiring", "Work", days=2, stage="2") == "notify"
        assert await identity_notice.report("cli", subject, "expiring", "Work", days=1, stage="2") is None
        assert await identity_notice.report("cli", subject, "ok") == "clear"

    asyncio.run(run())
    assert [(s["status"], s["days"]) for s in wired.manager.sent] == [("expiring", 7), ("expiring", 2)]


def test_a_told_stage_survives_a_restart(wired):
    asyncio.run(identity_notice.report("cli", "claude:p-1:expiry", "expiring", "Work", days=2, stage="2"))
    identity_notice._reset_for_tests()
    assert asyncio.run(identity_notice.report("cli", "claude:p-1:expiry", "expiring", "Work", days=2, stage="2")) is None


def test_a_cli_notice_offers_a_sign_in_for_a_managed_account_only(wired):
    async def run() -> None:
        await identity_notice.report("cli", "claude:p-1:expiry", "expiring", "Work", days=7, stage="7")
        await identity_notice.report("cli", "claude:p-2", "needs-login", "Home")
        await identity_notice.report("cli", "claude:__default__:expiry", "expiring", "Default", days=7, stage="7")
        await identity_notice.report("bot", "telegram:default", "needs-login", "Main")

    asyncio.run(run())
    assert [s.get("relogin") for s in wired.manager.sent] == [("claude", "p-1"), ("claude", "p-2"), None, None]


def test_a_sign_in_request_goes_to_one_main_window(monkeypatch):
    from agent_team_backend import app

    sent: list[tuple[str, dict[str, Any]]] = []

    class Window:
        def __init__(self, name: str) -> None:
            self.name, self.dead = name, False

        async def send_json(self, event: dict[str, Any]) -> None:
            sent.append((self.name, event))

    windows = [Window("w1"), Window("w2")]
    store = SimpleNamespace(get=lambda pid: {"agentKey": "claude"} if pid == "p-1" else None)
    monkeypatch.setattr(app, "_SESSIONS", set(windows))
    monkeypatch.setattr(app, "is_main_window", lambda s: True)
    monkeypatch.setattr(app, "cli_profiles_store", store, raising=False)
    assert asyncio.run(identity_notice.request_sign_in("claude", "p-1")) is True
    assert len(sent) == 1
    assert sent[0][1]["type"] == identity_notice.SIGN_IN_REQUESTED_EVENT
    assert sent[0][1]["payload"] == {"agentKey": "claude", "profileId": "p-1"}
    assert asyncio.run(identity_notice.request_sign_in("claude", "nope")) is False
    assert asyncio.run(identity_notice.request_sign_in("codex", "p-1")) is False
    monkeypatch.setattr(app, "_SESSIONS", set())
    assert asyncio.run(identity_notice.request_sign_in("claude", "p-1")) is False


@pytest.mark.parametrize("lang", sorted(quick_menu.STRINGS))
def test_the_sign_in_button_texts_exist_in_every_language(lang):
    for key in ("identity_relogin_button", "identity_relogin_started", "identity_relogin_no_window"):
        assert quick_menu.text(lang, key)


def test_a_cli_notice_carries_a_sign_in_button(monkeypatch):
    from agent_team_backend.channels import manager as manager_mod

    sent: list[dict[str, Any]] = []
    owner = SimpleNamespace(location=lambda: "owner-chat", platform="telegram")

    async def send(loc: Any, text: str, **kw: Any) -> None:
        sent.append({"loc": loc, "text": text, **kw})

    async def ui_settings() -> dict[str, Any]:
        from agent_team_backend import prompt_skills

        return {prompt_skills.LANGUAGE_KEY: "en-US"}

    fake = SimpleNamespace(mirror=SimpleNamespace(send=send), _main_bot_chats=lambda: [owner], _ui_settings=ui_settings, _lang=lambda: _app_lang(ui_settings))
    asyncio.run(manager_mod.ChannelManager.notify_identity(
        fake, "cli", "expiring", label="Work", platform="claude", days=7, relogin=("claude", "p-1")))
    assert sent[0]["text"] == quick_menu.text("en-US", "identity_cli_expiring", name="Work", platform="claude", days=7)
    assert sent[0]["buttons"] == [(quick_menu.text("en-US", "identity_relogin_button"),
                                   manager_mod.RELOGIN_CALLBACK_PREFIX + "claude:p-1")]


class _Window(SimpleNamespace):
    __hash__ = object.__hash__


def test_a_lapse_told_before_any_window_was_ready_reaches_the_first_one(wired):
    """The startup login migration tells needs-login before the window has
    connected (0.2.51 VM, Windows): the window that becomes ready next gets
    it, once; a cleared lapse is not replayed; a window already ready is not
    told again on a later focus."""
    from agent_team_backend import ws_handlers

    async def run() -> list[dict[str, Any]]:
        await identity_notice.report("cli", "claude:p-1", "needs-login", "Work")
        await identity_notice.report("cli", "claude:p-2", "needs-login", "Home")
        await identity_notice.report("cli", "claude:p-2", "ok")
        got: list[dict[str, Any]] = []

        async def send_json(msg: dict[str, Any]) -> None:
            got.append(msg)

        window = _Window(send_json=send_json, ui_bus_ready=False, ui_focused_at=0, navide_window=True)
        await ws_handlers.ui_invoke_ready(window, "0", "ui.invoke.ready", {})
        await ws_handlers.ui_invoke_ready(window, "1", "ui.invoke.ready", {"focused": True})
        return got

    got = asyncio.run(run())
    notices = [m for m in got if m.get("type") == identity_notice.EVENT]
    assert [n["payload"]["key"] for n in notices] == ["cli:claude:p-1"]
    assert notices[0]["payload"]["status"] == "needs-login"


def test_a_window_proven_after_it_announced_ready_still_gets_the_replay(wired, monkeypatch):
    """The renderer sends ui.invoke.ready as soon as the socket connects, but
    window.prove only after the main process has signed the challenge, so on
    the 0.2.51 Windows VM the proof came second and no replay was sent: the
    session became a main window in window_prove, not in ui_invoke_ready."""
    from agent_team_backend import app, ws_handlers

    monkeypatch.setattr(app, "navide_window_proof_matches", lambda challenge, proof: True)

    async def run() -> list[dict[str, Any]]:
        await identity_notice.report("cli", "claude:p-1", "needs-login", "Work")
        got: list[dict[str, Any]] = []

        async def send_json(msg: dict[str, Any]) -> None:
            got.append(msg)

        window = _Window(send_json=send_json, ui_bus_ready=False, ui_focused_at=0,
                                 navide_window=False, window_challenge="nonce")
        await ws_handlers.ui_invoke_ready(window, "0", "ui.invoke.ready", {})
        assert not [m for m in got if m.get("type") == identity_notice.EVENT]
        await ws_handlers.window_prove(window, "1", "window.prove", {"proof": "signed"})
        await ws_handlers.ui_invoke_ready(window, "2", "ui.invoke.ready", {"focused": True})
        return got

    got = asyncio.run(run())
    notices = [m for m in got if m.get("type") == identity_notice.EVENT]
    assert [n["payload"]["key"] for n in notices] == ["cli:claude:p-1"]
    assert notices[0]["payload"]["status"] == "needs-login"


def test_an_unrenewed_login_end_is_shown_again_after_a_restart_but_not_chatted_again(wired):
    subject = "claude:p-1:expiry"
    ends = 1_900_000_000_000.0

    async def run() -> None:
        await identity_notice.report("cli", subject, "expiring", "Work", days=2, stage="2", ends_at=ends)
        await identity_notice.report("bot", "telegram:default", "needs-login", "Main")
        identity_notice._reset_for_tests()  # the backend restarted: only the file remains
        wired.events.clear()
        assert await identity_notice.report("cli", subject, "expiring", "Work", days=2, stage="2", ends_at=ends) is None
        await identity_notice.report("cli", subject, "expiring", "Work", days=1, stage="2", ends_at=ends)
        await identity_notice.report("bot", "telegram:default", "needs-login", "Main")

    asyncio.run(run())
    notices = [e for e in wired.events if e["type"] == identity_notice.EVENT]
    assert [n["payload"]["key"] for n in notices] == ["cli:" + subject]
    assert notices[0]["payload"]["endsAt"] == int(ends)
    assert notices[0]["payload"]["days"] == 2
    assert len(wired.manager.sent) == 2  # the first run's two chat lines only


def test_a_shown_again_login_end_reaches_a_window_that_becomes_ready(wired):
    from agent_team_backend import ws_handlers

    async def run() -> list[dict[str, Any]]:
        await identity_notice.report("cli", "claude:p-1:expiry", "expiring", "Work", days=7, stage="7")
        identity_notice._reset_for_tests()
        await identity_notice.report("cli", "claude:p-1:expiry", "expiring", "Work", days=7, stage="7")
        got: list[dict[str, Any]] = []

        async def send_json(msg: dict[str, Any]) -> None:
            got.append(msg)

        window = _Window(send_json=send_json, ui_bus_ready=False, ui_focused_at=0, navide_window=True)
        await ws_handlers.ui_invoke_ready(window, "0", "ui.invoke.ready", {})
        return got

    got = asyncio.run(run())
    assert [m["payload"]["key"] for m in got if m.get("type") == identity_notice.EVENT] == ["cli:claude:p-1:expiry"]


def test_a_renewed_login_end_is_cleared_and_not_shown_again(wired):
    subject = "claude:p-1:expiry"

    async def run() -> None:
        await identity_notice.report("cli", subject, "expiring", "Work", days=2, stage="2")
        identity_notice._reset_for_tests()
        assert await identity_notice.report("cli", subject, "ok") == "clear"
        identity_notice._reset_for_tests()
        wired.events.clear()
        assert await identity_notice.report("cli", subject, "ok") is None

    asyncio.run(run())
    assert wired.events == []


def test_a_login_end_that_is_not_a_number_is_left_out(wired):
    asyncio.run(identity_notice.report("cli", "claude:p-1:expiry", "expiring", "Work", days=2, stage="2",
                                       ends_at=float("inf")))
    assert "endsAt" not in wired.events[0]["payload"]


# ── Closing the card of a login nearing its end ─────────────────────────────

EXPIRY = "claude:p-1:expiry"


async def _tell(stage: str = "7") -> str | None:
    return await identity_notice.report("cli", EXPIRY, "expiring", "Work", days=int(stage), stage=stage,
                                        ends_at=1_900_000_000_000.0)


async def _close(key: str = "cli:" + EXPIRY, session: Session | None = None, stage: str = "7") -> dict[str, Any]:
    session = session or Session()
    await identity_notice.handle_dismiss(session, "1", "identity.dismiss", {"key": key, "stage": stage})
    return session.sent[0]


async def _replayed() -> list[dict[str, Any]]:
    """What a main window that (re)connects now is told."""
    window = Session()
    await identity_notice.replay(window)
    return [m["payload"] for m in window.sent]


def test_a_closed_login_end_is_replayed_without_its_card(wired):
    async def run() -> None:
        await _tell()
        assert "dismissed" not in (await _replayed())[0]  # not closed yet: the card stays
        assert (await _close())["payload"] == {"ok": True, "dismissed": True}
        [payload] = await _replayed()
        assert payload["dismissed"] is True
        assert payload["days"] == 7 and payload["endsAt"] == 1_900_000_000_000  # the marks still need them

    asyncio.run(run())


def test_closing_a_login_end_closes_it_in_every_main_window(wired):
    async def run() -> None:
        await _tell()
        await _close()

    asyncio.run(run())
    # broadcast_main_windows reaches every main window.
    assert wired.events[-1]["type"] == identity_notice.DISMISSED_EVENT
    assert wired.events[-1]["payload"] == {"key": "cli:" + EXPIRY}


def test_a_closed_login_end_stays_closed_after_a_restart(wired):
    async def run() -> None:
        await _tell()
        await _close()
        identity_notice._reset_for_tests()  # the backend restarted: only the file remains
        wired.events.clear()
        assert await _tell() is None
        assert [p["dismissed"] for p in await _replayed()] == [True]

    asyncio.run(run())
    assert [e["payload"].get("dismissed") for e in wired.events] == [True]
    assert len(wired.manager.sent) == 1


def test_a_login_end_closed_right_after_a_restart_is_remembered(wired):
    """A window keeps its card over a backend restart, and the first look
    comes later: the close must not need this run to have told it."""
    async def run() -> None:
        await _tell()
        identity_notice._reset_for_tests()
        assert (await _close())["payload"]["dismissed"] is True
        await _tell()
        assert [p["dismissed"] for p in await _replayed()] == [True]

    asyncio.run(run())


def test_the_next_stage_of_a_closed_login_end_is_shown(wired):
    async def run() -> None:
        await _tell("7")
        await _close()
        assert await _tell("2") == "notify"
        assert ["dismissed" in p for p in await _replayed()] == [False]

    asyncio.run(run())
    assert wired.events[-1]["type"] == identity_notice.EVENT and "dismissed" not in wired.events[-1]["payload"]


def test_a_renewed_login_is_reminded_again_after_a_closed_one(wired):
    async def run() -> None:
        await _tell()
        await _close()
        assert await identity_notice.report("cli", EXPIRY, "ok") == "clear"
        assert await _tell() == "notify"
        assert ["dismissed" in p for p in await _replayed()] == [False]

    asyncio.run(run())


def test_only_a_cli_login_end_can_be_closed_for_good(wired):
    async def run() -> None:
        await identity_notice.report("cli", "claude:p-1", "needs-login", "Work")
        await identity_notice.report("marketplace", "registry", "expiring", days=2)
        for key in ("cli:claude:p-1", "marketplace:registry", "cli:claude:nope:expiry", ""):
            assert (await _close(key))["payload"]["dismissed"] is False
        assert not any("dismissed" in p for p in await _replayed())

    asyncio.run(run())


def test_only_a_main_window_may_close_a_login_end(wired):
    async def run() -> None:
        await _tell()
        assert "FORBIDDEN" in repr(await _close(session=Session(main=False)))
        assert "dismissed" not in (await _replayed())[0]

    asyncio.run(run())


def test_closing_an_earlier_stage_late_does_not_close_the_next_one(wired):
    async def run() -> None:
        await _tell("7")
        await _tell("2")
        assert (await _close(stage="7"))["payload"]["dismissed"] is False  # the 7-day card, closed too late
        assert [(p["stage"], "dismissed" in p) for p in await _replayed()] == [("2", False)]
        assert (await _close(stage="2"))["payload"]["dismissed"] is True

    asyncio.run(run())


def test_a_login_end_closed_during_a_replay_is_replayed_closed(wired):
    async def run() -> list[dict[str, Any]]:
        await identity_notice.report("bot", "telegram:default", "needs-login", "Main")
        await _tell()

        class Slow(Session):
            async def send_json(self, msg: dict[str, Any]) -> None:
                await super().send_json(msg)
                if len(self.sent) == 1:  # still sending the first one
                    await _close()

        window = Slow()
        await identity_notice.replay(window)
        return [m["payload"] for m in window.sent]

    assert [p.get("dismissed", False) for p in asyncio.run(run())] == [False, True]
