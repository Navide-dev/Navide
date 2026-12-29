"""Restart to update from the main bot's direct chats (channels/app_update.py): the update-ready
notice, who may ask for the install, what other states answer, and the reports after a
relaunch or a blocked install. Fake adapters, seams and Host; no real bot or updater."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

import agent_team_backend.channels as channels_pkg
from agent_team_backend import agent_messaging, launch_id
from agent_team_backend.channels import app_update, notices
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.manager import UPDATE_INSTALL_CALLBACK, _bot_key

from .test_manager import Env, _second_bot, env, fast_timers  # noqa: F401 — pytest fixtures

ME = "7"


@pytest.fixture
def host(env: Env, tmp_path, monkeypatch) -> list[str]:
    """The owner's direct chat with the main bot, a fake Host and an isolated state file.
    Returns the install requests the Host received."""
    env.store.remember_chat("telegram", _bot_key(env.tg), ME, "me", "direct", False, 1)
    env.store.bind("pane-dm", Location("telegram", "default", ME, "", "me"), verbosity="full")
    env.fake.agents["pane-dm"] = "claude"
    monkeypatch.setattr(app_update, "_file", lambda: tmp_path / "app-update.json")
    monkeypatch.setattr(app_update, "_state", None)
    monkeypatch.setattr(app_update, "_notified_at", None)
    monkeypatch.setattr(app_update, "_auto", None)
    monkeypatch.setattr(channels_pkg, "get_manager", lambda: env.m)
    monkeypatch.setattr(agent_messaging, "list_panes", lambda workspace_path=None: [
        SimpleNamespace(name="build", qualified_name="", busy=True, workspace_path="/ws/a", realized=True),
        SimpleNamespace(name="idle-one", qualified_name="", busy=False, workspace_path="/ws/a", realized=True),
        SimpleNamespace(name="docs", qualified_name="", busy=False, workspace_path="/ws/b", realized=True),
    ])
    requests: list[str] = []

    async def request_install() -> dict[str, Any]:
        requests.append("install")
        return {"ok": True, "state": {"status": "downloaded"}}

    monkeypatch.setattr(app_update, "request_install", request_install)
    return requests


async def _push(state: dict[str, Any]) -> None:
    app_update._state = dict(state)
    await app_update._on_state(app_update._state)


def _texts(env: Env) -> list[str]:
    return [t for _loc, t in env.tg.sent]


DOWNLOADED = {"status": "downloaded", "currentVersion": "0.2.55", "availableVersion": "0.2.56"}


async def test_a_downloaded_update_is_announced_once_with_a_button(env: Env, host: list[str]) -> None:
    await _push(DOWNLOADED)
    await _push(DOWNLOADED)
    ready = notices.text("zh-TW", "update_ready", version="0.2.56")
    assert _texts(env).count(ready) == 1
    assert [(loc.chat_id, t) for loc, t in env.tg.sent if t == ready] == [(ME, ready)]
    assert env.tg.buttons[ready] == [(notices.text("zh-TW", "update_install_button"), UPDATE_INSTALL_CALLBACK)]


async def test_approving_after_the_notice_restarts_and_names_the_busy_panes(env: Env, host: list[str]) -> None:
    await _push(DOWNLOADED)
    await env.inbound("核准", chat=ME, thread="", direct=True)
    assert host == ["install"]
    assert env.fake.delivered == []
    reply = _texts(env)[-1]
    assert notices.text("zh-TW", "update_restarting", version="0.2.56") in reply
    assert "build" in reply and "idle-one" not in reply
    report = app_update._read()["report"]
    assert report["from_version"] == "0.2.55"
    assert [p["name"] for p in report["panes"]] == ["build", "idle-one", "docs"]


async def test_approving_without_a_recent_notice_goes_to_the_pane(env: Env, host: list[str]) -> None:
    app_update._state = dict(DOWNLOADED)  # downloaded, but never announced in this run
    await env.inbound("核准", chat=ME, thread="", direct=True)
    assert host == []
    assert env.fake.delivered[-1][:2] == ("pane-dm", "核准")


async def test_approving_after_the_window_closed_goes_to_the_pane(env: Env, host: list[str], monkeypatch) -> None:
    await _push(DOWNLOADED)
    monkeypatch.setattr(app_update, "APPROVAL_WINDOW_S", -1)
    await env.inbound("核准", chat=ME, thread="", direct=True)
    assert host == []
    assert env.fake.delivered[-1][:2] == ("pane-dm", "核准")


async def test_only_the_owners_direct_chat_can_ask(env: Env, host: list[str]) -> None:
    await _push(DOWNLOADED)
    # The fixture's group topic, bound to pane-1: not the owner's direct chat.
    await env.inbound("/update")
    await env.inbound("", callback=UPDATE_INSTALL_CALLBACK)
    await env.inbound("核准")
    assert host == []
    assert [d[1] for d in env.fake.delivered] == ["/update", "核准"]


async def test_any_bots_direct_chat_with_an_allowed_sender_can_ask(env: Env, host: list[str]) -> None:
    await _push(DOWNLOADED)
    b = await _second_bot(env)
    env.store.add_allow("telegram", ME, "me", 1, "bot-b1")
    # A direct chat with another bot, never bound to a pane: still the user asking.
    await env.inbound("/update", chat=ME, thread="", direct=True, account="bot-b1")
    assert host == ["install"]
    assert notices.text("zh-TW", "update_restarting", version="0.2.56") in b.texts()[-1]


async def test_the_main_bots_unbound_direct_chat_can_press_the_button(env: Env, host: list[str]) -> None:
    await _push(DOWNLOADED)
    env.store.add_allow("telegram", "8", "bob", 1)
    await env.inbound("", sender="8", chat="8", thread="", direct=True, callback=UPDATE_INSTALL_CALLBACK)
    assert host == ["install"]


async def test_the_button_restarts_from_the_owners_chat(env: Env, host: list[str]) -> None:
    await _push(DOWNLOADED)
    await env.inbound("", chat=ME, thread="", direct=True, callback=UPDATE_INSTALL_CALLBACK)
    assert host == ["install"]


@pytest.mark.parametrize(("state", "key", "version"), [
    ({"status": "downloading", "currentVersion": "0.2.55", "availableVersion": "0.2.56"}, "update_downloading", "0.2.56"),
    ({"status": "not-available", "currentVersion": "0.2.55"}, "update_none", "0.2.55"),
    ({"status": "available", "currentVersion": "0.2.55", "availableVersion": "0.3.0"}, "update_available", "0.3.0"),
    ({"status": "unsupported", "currentVersion": "0.2.55"}, "update_unsupported", "0.2.55"),
])
async def test_update_says_where_things_stand_when_nothing_is_ready(
        env: Env, host: list[str], state: dict[str, Any], key: str, version: str) -> None:
    await _push(state)
    await env.inbound("/update", chat=ME, thread="", direct=True)
    assert host == []
    assert _texts(env)[-1] == notices.text("zh-TW", key, version=version)


async def test_update_without_a_connected_window_says_so(env: Env, host: list[str]) -> None:
    await env.inbound("/update", chat=ME, thread="", direct=True)
    assert host == [] and _texts(env)[-1] == notices.text("zh-TW", "update_no_app")


async def test_a_refused_install_is_reported_and_forgotten(env: Env, host: list[str], monkeypatch) -> None:
    async def refused() -> dict[str, Any]:
        return {"ok": False, "error": "no-host"}

    monkeypatch.setattr(app_update, "request_install", refused)
    await _push(DOWNLOADED)
    await env.inbound("/update", chat=ME, thread="", direct=True)
    assert _texts(env)[-1] == notices.text("zh-TW", "update_no_app")
    assert "report" not in app_update._read()


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def _report(env: Env) -> str:
    """The relaunch report, once sent. It reads the UI language in a thread first, so
    a fixed number of loop turns is not enough on a loaded machine."""
    done = notices.text("zh-TW", "update_done", version="0.2.56")
    for _ in range(500):
        if _texts(env) and _texts(env)[-1].startswith(done):
            return _texts(env)[-1]
        await asyncio.sleep(0.01)
    raise AssertionError(f"no relaunch report; last message: {_texts(env)[-1:]}")


async def _outcome(workspace: str, resumed: list[str], failed: list[dict[str, str]] | None = None) -> None:
    await app_update.handle_outcome(_Session(False), "o", app_update.OUTCOME_TYPE,
                                    {"workspace_path": workspace, "resumed": resumed, "failed": failed or []})
    await _settle()


async def _restoring(workspace: str) -> None:
    """A window says it has started bringing a workspace's panes back."""
    await app_update.handle_outcome(_Session(False), "o", app_update.OUTCOME_TYPE,
                                    {"workspace_path": workspace, "pending": True})
    await _settle()


async def test_the_relaunched_app_reports_the_new_version_once(env: Env, host: list[str]) -> None:
    app_update.remember_request("0.2.55")
    await _push({"status": "not-available", "currentVersion": "0.2.56"})
    await _report(env)
    await _push({"status": "not-available", "currentVersion": "0.2.56"})
    await _settle()
    done = notices.text("zh-TW", "update_done", version="0.2.56")
    assert sum(t.startswith(done) for t in _texts(env)) == 1
    assert "report" not in app_update._read()


async def test_the_report_counts_the_panes_back_and_names_the_rest(env: Env, host: list[str]) -> None:
    await _push(DOWNLOADED)
    await env.inbound("核准", chat=ME, thread="", direct=True)
    await _push({"status": "not-available", "currentVersion": "0.2.56"})
    await _outcome("/ws/a", ["build"], [{"name": "idle-one", "reason": "fresh"}])
    assert all("0.2.56" not in t for t in _texts(env)[-1:]) or "report" in app_update._read()
    await _outcome("/ws/b/", ["docs"])
    report = await _report(env)
    assert notices.text("zh-TW", "update_panes_back", back=2, total=3) in report
    assert notices.text("zh-TW", "update_pane_problem", name="idle-one",
                        reason=notices.text("zh-TW", "update_reason_fresh")) in report
    assert notices.text("zh-TW", "update_panes_resumed", names="build、docs") in report
    assert "report" not in app_update._read()


async def test_a_workspace_that_never_reports_is_listed_after_the_wait(env: Env, host: list[str], monkeypatch) -> None:
    monkeypatch.setattr(app_update, "REPORT_WAIT_S", 0.01)
    monkeypatch.setattr(app_update, "_finalize_task", None)
    await _push(DOWNLOADED)
    await env.inbound("/update", chat=ME, thread="", direct=True)
    await _outcome("/ws/a", ["build", "idle-one"])
    await _push({"status": "not-available", "currentVersion": "0.2.56"})
    report = await _report(env)
    assert notices.text("zh-TW", "update_panes_back", back=2, total=3) in report
    assert notices.text("zh-TW", "update_pane_problem", name="docs",
                        reason=notices.text("zh-TW", "update_reason_missing")) in report


async def test_an_update_no_chat_asked_for_names_the_panes_back_and_the_rest(
        env: Env, host: list[str], monkeypatch) -> None:
    # 12-16: an automatic update's "1/3 panes back" reached the chat only as the
    # error toast, told as "an error happened". The windows' outcomes are the report.
    monkeypatch.setattr(app_update, "AUTO_REPORT_SETTLE_S", 0.01)
    app_update._state = {"status": "not-available", "currentVersion": "0.2.56"}
    before = len(env.tg.sent)
    await _restoring("/ws/a")
    await _restoring("/ws/b")
    await _outcome("/ws/a", ["build"], [{"name": "idle-one", "reason": "fresh"}])
    await asyncio.sleep(0.05)
    assert len(env.tg.sent) == before  # /ws/b is still bringing its panes back
    await _outcome("/ws/b/", ["docs"])
    report = await _report(env)
    assert notices.text("zh-TW", "update_panes_back", back=2, total=3) in report
    assert notices.text("zh-TW", "update_panes_resumed", names="build、docs") in report
    assert notices.text("zh-TW", "update_pane_problem", name="idle-one",
                        reason=notices.text("zh-TW", "update_reason_fresh")) in report
    assert len(env.tg.sent) == before + 1
    assert app_update._read() == {}


async def test_an_update_no_chat_asked_for_names_only_panes_that_are_registered(
        env: Env, host: list[str], monkeypatch) -> None:
    # No remembered pane list to check against: a name no pane of that workspace has
    # is not reported as back, and the failed list is bounded.
    monkeypatch.setattr(app_update, "AUTO_REPORT_SETTLE_S", 0.01)
    app_update._state = {"status": "not-available", "currentVersion": "0.2.56"}
    await _outcome("/ws/a", ["build", "made-up"],
                   [{"name": "x" * 500, "reason": "failed"}] * (app_update.AUTO_NAMES_MAX + 5))
    report = await _report(env)
    assert notices.text("zh-TW", "update_panes_resumed", names="build") in report
    assert "made-up" not in report
    assert "x" * (app_update.AUTO_NAME_LEN_MAX + 1) not in report
    assert notices.text("zh-TW", "update_panes_back", back=1, total=1 + app_update.AUTO_NAMES_MAX) in report


async def test_an_update_no_chat_asked_for_with_no_panes_stays_quiet(
        env: Env, host: list[str], monkeypatch) -> None:
    monkeypatch.setattr(app_update, "AUTO_REPORT_SETTLE_S", 0.01)
    before = len(env.tg.sent)
    await _outcome("/ws/a", [])
    await asyncio.sleep(0.05)
    assert len(env.tg.sent) == before


async def test_an_update_no_chat_asked_for_reports_after_the_wait_without_a_window(
        env: Env, host: list[str], monkeypatch) -> None:
    monkeypatch.setattr(app_update, "AUTO_REPORT_SETTLE_S", 10.0)
    monkeypatch.setattr(app_update, "REPORT_WAIT_S", 0.02)
    app_update._state = {"status": "not-available", "currentVersion": "0.2.56"}
    await _restoring("/ws/a")
    await _restoring("/ws/b")
    await _outcome("/ws/a", ["build"])
    report = await _report(env)
    assert notices.text("zh-TW", "update_panes_back", back=1, total=1) in report


async def test_a_terminal_left_for_the_user_to_open_is_not_in_the_report(env: Env, host: list[str]) -> None:
    # It has no conversation to bring back: neither back nor missing.
    await _push(DOWNLOADED)
    await env.inbound("核准", chat=ME, thread="", direct=True)
    await _push({"status": "not-available", "currentVersion": "0.2.56"})
    await app_update.handle_outcome(_Session(False), "o", app_update.OUTCOME_TYPE,
                                    {"workspace_path": "/ws/a", "resumed": ["build"], "failed": [],
                                     "left_closed": ["idle-one"]})
    await _outcome("/ws/b/", [], [{"name": "docs", "reason": "fresh"}])
    report = await _report(env)
    assert report.splitlines() == [
        notices.text("zh-TW", "update_done", version="0.2.56"),
        notices.text("zh-TW", "update_panes_back", back=1, total=2),
        notices.text("zh-TW", "update_panes_resumed", names="build"),
        notices.text("zh-TW", "update_pane_problem", name="docs",
                     reason=notices.text("zh-TW", "update_reason_fresh")),
    ]


async def test_a_pane_the_old_version_remembered_though_it_was_not_open_is_left_out(
        env: Env, host: list[str], monkeypatch) -> None:
    # 0.2.59 wrote the list with every registered pane. The window says which were not open;
    # one that was open and failed, and one no window names, are still reported.
    app_update.remember_request("0.2.59", [
        {"name": n, "workspace": "/ws/a"} for n in ("build", "idle-one", "gone", "unknown")])
    await _push({"status": "not-available", "currentVersion": "0.2.60"})
    await app_update.handle_outcome(_Session(False), "o", app_update.OUTCOME_TYPE,
                                    {"workspace_path": "/ws/a", "resumed": ["build"],
                                     "failed": [{"name": "gone", "reason": "fresh"}],
                                     "left_closed": [], "not_open": ["idle-one", "gone"]})
    for _ in range(500):
        if _texts(env) and "0.2.60" in _texts(env)[-1]:
            break
        await asyncio.sleep(0.01)
    assert _texts(env)[-1].splitlines() == [
        notices.text("zh-TW", "update_done", version="0.2.60"),
        notices.text("zh-TW", "update_panes_back", back=1, total=3),
        notices.text("zh-TW", "update_panes_resumed", names="build"),
        notices.text("zh-TW", "update_pane_problem", name="gone",
                     reason=notices.text("zh-TW", "update_reason_fresh")),
        notices.text("zh-TW", "update_pane_problem", name="unknown",
                     reason=notices.text("zh-TW", "update_reason_missing")),
    ]


async def test_an_update_no_chat_asked_for_with_no_pane_open_stays_quiet(
        env: Env, host: list[str], monkeypatch) -> None:
    monkeypatch.setattr(app_update, "AUTO_REPORT_SETTLE_S", 0.01)
    app_update._state = {"status": "not-available", "currentVersion": "0.2.56"}
    before = len(env.tg.sent)
    await app_update.handle_outcome(_Session(False), "o", app_update.OUTCOME_TYPE,
                                    {"workspace_path": "/ws/a", "resumed": [], "failed": [],
                                     "left_closed": [], "not_open": ["idle-one"]})
    await asyncio.sleep(0.05)
    assert len(env.tg.sent) == before


@pytest.mark.parametrize("restarted", [True, False])
async def test_not_open_is_not_believed_from_a_backend_that_restarted_again(
        env: Env, host: list[str], monkeypatch, restarted: bool) -> None:
    # /ws/a came back, then the backend restarted: /ws/b now compares its panes with a
    # launch that never opened them.
    monkeypatch.setattr(launch_id, "_current", "after-the-update")
    app_update.remember_request("0.2.55", [{"name": "build", "workspace": "/ws/a"},
                                           {"name": "docs", "workspace": "/ws/b"}])
    await _push({"status": "not-available", "currentVersion": "0.2.56"})
    await _outcome("/ws/a", ["build"])
    if restarted:
        monkeypatch.setattr(launch_id, "_current", "restarted-again")
        await _push({"status": "not-available", "currentVersion": "0.2.56"})
    await app_update.handle_outcome(_Session(False), "o", app_update.OUTCOME_TYPE,
                                    {"workspace_path": "/ws/b", "resumed": [], "failed": [],
                                     "left_closed": [], "not_open": ["docs"]})
    missing = [notices.text("zh-TW", "update_pane_problem", name="docs",
                            reason=notices.text("zh-TW", "update_reason_missing"))]
    assert (await _report(env)).splitlines() == [
        notices.text("zh-TW", "update_done", version="0.2.56"),
        notices.text("zh-TW", "update_panes_back", back=1, total=2 if restarted else 1),
        notices.text("zh-TW", "update_panes_resumed", names="build"),
        *(missing if restarted else []),
    ]


def test_not_open_is_not_believed_when_no_window_names_a_pane_that_was_open() -> None:
    # The backend restarted again before the panes came back: the last launch is then the
    # one that never opened any, and every pane reads as not open.
    report: dict[str, Any] = {"panes": [{"name": "a", "workspace": "/w"}, {"name": "b", "workspace": "/w"}],
                              "outcomes": {}}
    app_update._merge(report["outcomes"], "/w", {"resumed": [], "failed": [], "left_closed": [],
                                                 "not_open": ["a", "b"]})
    assert app_update.summarize(report) == (0, 2, [("a", "missing", ""), ("b", "missing", "")])


@pytest.mark.parametrize(("named", "problems"), [
    ({"resumed": ["c"]}, []),
    ({"failed": [{"name": "c", "reason": "fresh"}]}, [("c", "fresh", "")]),
    ({"left_closed": ["c"]}, []),
])
def test_not_open_is_believed_once_any_workspace_names_a_pane_that_was_open(
        named: dict[str, Any], problems: list[tuple[str, str, str]]) -> None:
    report: dict[str, Any] = {"panes": [{"name": "a", "workspace": "/w"}, {"name": "c", "workspace": "/other"}],
                              "outcomes": {}}
    app_update._merge(report["outcomes"], "/w", {"not_open": ["a"]})
    app_update._merge(report["outcomes"], "/other", named)
    back = len(named.get("resumed", []))
    assert app_update.summarize(report) == (back, back + len(problems), problems)


def test_a_pane_that_failed_is_reported_beside_a_terminal_of_the_same_name() -> None:
    # Two windows on one workspace: a name is unique in each window only.
    outcomes: dict[str, Any] = {}
    app_update._merge(outcomes, "/w", {"resumed": [], "failed": [], "left_closed": ["x"]})
    app_update._merge(outcomes, "/w", {"resumed": [], "failed": [{"name": "x", "reason": "fresh"}], "left_closed": []})
    assert app_update.summarize({"panes": [{"name": "x", "workspace": "/w"}], "outcomes": outcomes}) == (
        0, 1, [("x", "fresh", "")])


async def test_an_update_no_chat_asked_for_with_only_terminals_still_names_the_version(
        env: Env, host: list[str], monkeypatch) -> None:
    monkeypatch.setattr(app_update, "AUTO_REPORT_SETTLE_S", 0.01)
    app_update._state = {"status": "not-available", "currentVersion": "0.2.56"}
    await _restoring("/ws/a")
    await app_update.handle_outcome(_Session(False), "o", app_update.OUTCOME_TYPE,
                                    {"workspace_path": "/ws/a", "resumed": [], "failed": [],
                                     "left_closed": ["idle-one"]})
    assert await _report(env) == notices.text("zh-TW", "update_done", version="0.2.56")


def test_summarize_reports_manual_and_failed_reasons() -> None:
    report = {"panes": [{"name": "ssh", "workspace": "/w"}, {"name": "x", "workspace": "/w"}],
              "outcomes": {app_update._ws("/w"): {"resumed": [], "failed": [
                  {"name": "ssh", "reason": "manual"}, {"name": "x", "reason": "failed", "detail": "spawn"}]}}}
    assert app_update.summarize(report) == (0, 2, [("ssh", "manual", ""), ("x", "failed", "spawn")])


async def test_a_reconnect_before_the_relaunch_reports_nothing(env: Env, host: list[str]) -> None:
    app_update.remember_request("0.2.55")
    await _push({"status": "installing", "currentVersion": "0.2.55", "availableVersion": "0.2.56"})
    assert all("0.2.56" not in t for t in _texts(env))
    assert app_update._read()["report"]["from_version"] == "0.2.55"


class _Session:
    def __init__(self, authenticated: bool) -> None:
        self.host_authenticated = authenticated
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, data: dict[str, Any]) -> None:
        self.sent.append(data)


async def test_a_blocked_install_names_the_windows(env: Env, host: list[str]) -> None:
    app_update.remember_request("0.2.55")
    await app_update.handle_abandoned(_Session(True), "1", app_update.ABANDONED_TYPE, {"windows": ["Plans"]})
    assert _texts(env)[-1] == notices.text("zh-TW", "update_blocked", windows="Plans")
    assert "report" not in app_update._read()


async def test_a_blocked_install_not_asked_for_from_a_chat_stays_quiet(env: Env, host: list[str]) -> None:
    before = len(env.tg.sent)
    await app_update.handle_abandoned(_Session(True), "1", app_update.ABANDONED_TYPE, {"windows": ["Plans"]})
    assert len(env.tg.sent) == before


async def test_only_the_host_session_may_push(env: Env, host: list[str]) -> None:
    session = _Session(False)
    await app_update.handle_state(session, "1", app_update.STATE_TYPE, DOWNLOADED)
    await app_update.handle_abandoned(session, "2", app_update.ABANDONED_TYPE, {"windows": []})
    assert app_update.current_state() is None
    assert all(m.get("error") for m in session.sent)


def test_every_language_has_the_update_texts() -> None:
    keys = {k for strings in notices.STRINGS.values() for k in strings if k.startswith("update_")}
    assert keys  # not vacuous
    for lang, strings in notices.STRINGS.items():
        assert all(strings.get(k) for k in keys), (lang, sorted(k for k in keys if not strings.get(k)))
    assert set(app_update.APPROVE_WORDS) == set(notices.STRINGS)


# ── notice buttons: download, retry, give up and retry ────────────────────


@pytest.fixture
def actions(monkeypatch) -> dict[str, Any]:
    """The Host's answers to a notice button's ask (app.update_action.request)."""
    fake: dict[str, Any] = {"asked": [], "answer": {"ok": True}}

    async def request_action(action: str) -> dict[str, Any]:
        fake["asked"].append(action)
        return fake["answer"]

    monkeypatch.setattr(app_update, "request_action", request_action)
    return fake


AVAILABLE = {"status": "available", "currentVersion": "0.2.55", "availableVersion": "0.3.0", "severity": "minor"}


async def test_a_minor_update_is_offered_once_with_a_download_button(env: Env, host: list[str], actions) -> None:
    from agent_team_backend.channels import notice_text

    await _push(AVAILABLE)
    await _push(AVAILABLE)
    await _push({**AVAILABLE, "availableVersion": "0.2.56", "severity": "patch"})
    offer = notice_text.text("zh-TW", "update_offer", version="0.3.0")
    assert _texts(env) == [offer]
    assert "0.3.0" in offer and "現在可用的版本" in offer  # the button downloads what is out when pressed
    (label, data), = env.tg.buttons[offer]
    assert label == notice_text.text("zh-TW", "download_button")
    await env.inbound("", chat=ME, thread="", direct=True, sender=ME, callback=data)
    assert actions["asked"] == ["download"]
    assert _texts(env)[-1] == notice_text.text("zh-TW", "download_started", version="0.3.0")


async def test_a_download_the_host_cannot_start_says_where_the_update_stands(env: Env, host: list[str], actions) -> None:
    from agent_team_backend.channels import notice_actions, notice_text

    await _push(AVAILABLE)
    data = env.tg.buttons[_texts(env)[-1]][0][1]
    actions["answer"] = {"ok": False, "state": {"status": "downloading", "availableVersion": "0.3.0"}}
    await env.inbound("", chat=ME, thread="", direct=True, sender=ME, callback=data)
    assert _texts(env)[-1] == notices.text("zh-TW", "update_downloading", version="0.3.0")
    # Already downloading: that button is spent, not offered as the same dead end again.
    await env.inbound("", chat=ME, thread="", direct=True, sender=ME, callback=data)
    assert actions["asked"] == ["download"]
    assert notice_text.text("zh-TW", "expired") in _texts(env)
    data = notice_actions.download_button("zh-TW", "0.3.0")[1]
    actions["answer"] = {"ok": False, "error": "no-host"}
    await env.inbound("", chat=ME, thread="", direct=True, sender=ME, callback=data)
    assert _texts(env)[-1] == notices.text("zh-TW", "update_no_app")
    actions["answer"] = {"ok": True}
    await env.inbound("", chat=ME, thread="", direct=True, sender=ME, callback=data)  # Navide open again
    assert _texts(env)[-1] == notice_text.text("zh-TW", "download_started", version="0.3.0")


async def test_an_available_update_with_a_download_button_says_to_press_it(env: Env, host: list[str], actions) -> None:
    from agent_team_backend.channels import notice_text

    await _push(AVAILABLE)
    data = env.tg.buttons[_texts(env)[-1]][0][1]
    actions["answer"] = {"ok": False, "state": {"status": "available", "availableVersion": "0.3.1"}}
    await env.inbound("", chat=ME, thread="", direct=True, sender=ME, callback=data)
    text = _texts(env)[-1]
    assert [label for label, _ in env.tg.buttons[text]] == [notice_text.text("zh-TW", "download_button")]
    assert "0.3.1" in text and "按下方按鈕下載" in text and "設定 → 更新" not in text


async def test_update_without_a_button_keeps_pointing_at_settings(env: Env, host: list[str]) -> None:
    await _push(AVAILABLE)
    await env.inbound("/update", chat=ME, thread="", direct=True)
    text = _texts(env)[-1]
    assert text == notices.text("zh-TW", "update_available", version="0.3.0")
    assert "設定 → 更新" in text and not env.tg.buttons.get(text)


async def test_an_update_error_offers_retry(env: Env, host: list[str], actions) -> None:
    from agent_team_backend.channels import notice_text

    app_update._state = {"status": "error", "currentVersion": "0.2.55"}
    await env.inbound("/update", chat=ME, thread="", direct=True)
    error = notices.text("zh-TW", "update_error")
    assert _texts(env)[-1] == error
    (label, data), = env.tg.buttons[error]
    assert label == notice_text.text("zh-TW", "retry_button")
    await env.inbound("", chat=ME, thread="", direct=True, sender=ME, callback=data)
    assert actions["asked"] == ["retry"]
    assert _texts(env)[-1] == notice_text.text("zh-TW", "retry_started")


async def test_a_blocked_install_offers_to_give_up_and_retry_and_says_what_is_lost(
    env: Env, host: list[str], actions,
) -> None:
    from agent_team_backend.channels import notice_text

    app_update._state = dict(DOWNLOADED)
    await env.m.notify_update_blocked(["Plans — draft"])
    text = _texts(env)[-1]
    assert "Plans — draft" in text and "遺失" in text
    (label, data), = env.tg.buttons[text]
    assert label == notice_text.text("zh-TW", "force_button")
    await env.inbound("", chat=ME, thread="", direct=True, sender=ME, callback=data)
    assert actions["asked"] == ["force-install"]
    assert _texts(env)[-1] == notices.text("zh-TW", "update_restarting", version="0.2.56")
    assert app_update._read()["report"]["from_version"] == "0.2.55"
    await env.inbound("", chat=ME, thread="", direct=True, sender=ME, callback=data)  # already done
    assert actions["asked"] == ["force-install"] and _texts(env)[-1] == notice_text.text("zh-TW", "expired")
    actions["answer"] = {"ok": False, "state": {"status": "installing"}}
    await env.m.notify_update_blocked(["Plans — draft"])
    (_label, again), = env.tg.buttons[_texts(env)[-1]]
    await env.inbound("", chat=ME, thread="", direct=True, sender=ME, callback=again)
    assert "report" not in app_update._read()


@pytest.mark.parametrize("forced", [False, True])
async def test_a_pane_not_open_before_the_update_is_not_expected_back(
    env: Env, host: list[str], actions, monkeypatch, forced: bool,
) -> None:
    # Still on "Click to resume" when the update was asked for: no window brings it back.
    monkeypatch.setattr(agent_messaging, "list_panes", lambda workspace_path=None: [
        SimpleNamespace(name="build", qualified_name="", busy=False, workspace_path="/ws/a", realized=True),
        SimpleNamespace(name="closed", qualified_name="", busy=False, workspace_path="/ws/a", realized=False),
        SimpleNamespace(name="elsewhere", qualified_name="", busy=False, workspace_path="/ws/b", realized=False),
    ])
    await _push(DOWNLOADED)
    if forced:
        await env.m.notify_update_blocked(["Plans"])
        (_label, data), = env.tg.buttons[_texts(env)[-1]]
        await env.inbound("", chat=ME, thread="", direct=True, sender=ME, callback=data)
        assert actions["asked"] == ["force-install"]
    else:
        await env.inbound("/update", chat=ME, thread="", direct=True)
        assert host == ["install"]
    await _push({"status": "not-available", "currentVersion": "0.2.56"})
    await _outcome("/ws/a", ["build"])
    await _outcome("/ws/b", [])
    assert (await _report(env)).splitlines() == [
        notices.text("zh-TW", "update_done", version="0.2.56"),
        notices.text("zh-TW", "update_panes_back", back=1, total=1),
        notices.text("zh-TW", "update_panes_resumed", names="build"),
    ]


async def test_an_imessage_direct_chat_cannot_ask_even_from_an_allowed_number(env: Env, host: list[str]) -> None:
    # An SMS sender's number can be forged, so it is never taken as the user in person.
    await _push(DOWNLOADED)
    assert (await env.m.configure("imessage", {}, {"token": "im"}))["ok"]
    env.store.add_allow("imessage", "+15550001", "me", 1)
    await env.inbound("/update", platform="imessage", sender="+15550001", chat="+15550001", thread="",
                      direct=True)
    assert host == []
