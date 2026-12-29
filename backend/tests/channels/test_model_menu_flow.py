"""/model end to end through the manager, on the fake adapter and fake seams (no real bot,
no real token): the menu, the switch through set_model, the busy wait, the /status button
and every refusal."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import pane_model_queue as pmq
from agent_team_backend.channels import model_menu as mm
from agent_team_backend.channels.base import Capabilities

from .test_manager import Env, FakeClock, _make_env, _until, env, fast_timers  # noqa: F401 — fixtures


@pytest.fixture(autouse=True)
def model_queue(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The shared busy-pane queue, polled fast; what it tells the windows is recorded."""
    monkeypatch.setattr(pmq, "POLL_S", 0.01)
    events: list[dict[str, Any]] = []

    async def record(payload: dict[str, Any]) -> None:
        events.append(payload)

    monkeypatch.setattr(pmq, "broadcast", record)
    yield events
    for entry in list(pmq._pending.values()):
        if entry.task is not None:
            entry.task.cancel()
    pmq._pending.clear()


class Switches:
    """The set_model seam: records each ask and answers in turn (default: a picker switch)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, str]] = []
        self.restarts: list[bool] = []  # each ask's `restart`: may the switch restart the pane
        self.results: list[dict[str, Any]] = []

    async def __call__(self, pane_id: str, model: str, effort: str, who: str, *,
                       restart: bool = True) -> dict[str, Any]:
        self.calls.append((pane_id, model, effort, who))
        self.restarts.append(restart)
        if self.results:
            return self.results.pop(0)
        return {"ok": True, "pane_id": pane_id, "method": "picker"}


def _setup(env: Env, panes: dict[str, dict[str, Any]] | None = None,
           tree: list[dict[str, Any]] | None = None) -> Switches:
    infos = panes or {"pane-1": {"agent_key": "claude", "model": "opus", "supports_model": True,
                                 "efforts": ["low", "high"], "known": []}}
    switches = Switches()
    env.m._seams.pane_model = lambda p: dict(infos.get(p, {}))
    env.m._seams.set_model = switches
    if tree is not None:
        env.m._seams.pane_directory = lambda: [dict(p) for p in tree]
    return switches


def _buttons(env: Env, menu: int = -1) -> list[tuple[str, str]]:
    return [b for row in env.tg.menus[menu][2] for b in row]


def _edited_buttons(env: Env) -> list[tuple[str, str]]:
    return [b for row in env.tg.menu_edits[-1][2] for b in row]


def _data(buttons: list[tuple[str, str]], label_part: str) -> str:
    return next(data for label, data in buttons if label_part in label)


async def _press(env: Env, data: str, sender: str = "7") -> None:
    await env.inbound("", callback=data, sender=sender)


def _tree() -> list[dict[str, Any]]:
    return [{"pane_id": "pane-1", "name": "main", "spawned_by": "", "display_status": "idle"},
            {"pane_id": "pane-2", "name": "coder", "spawned_by": "pane-1", "display_status": "idle"}]


async def test_one_pane_switches_in_two_presses_and_says_how(env: Env) -> None:
    switches = _setup(env)
    await env.inbound("/model")
    assert env.fake.delivered == []  # never typed into the CLI
    labels = [label for label, _ in _buttons(env)]
    assert labels[:4] == ["✓ Opus 5.5", "Sonnet 5.5", "Haiku 5.5", "Fable 5.2"]
    await _press(env, _data(_buttons(env), "Sonnet"))
    assert switches.calls == [("pane-1", "sonnet", "", "telegram:alice")]
    # The menu's buttons are gone and the result is its own message.
    mid, body, rows = env.tg.menu_edits[-1]
    assert mid == "menu1" and rows == [] and "Sonnet" in body
    report = next(t for t in env.tg.texts() if "✅" in t)
    assert "Sonnet" in report and "picker" not in report
    event = next(p for kind, p in env.fake.events if kind == "channels.model_switched")
    assert event["model"] == "sonnet" and event["who"] == "telegram:alice" and event["new_pane_id"] == "pane-1"


async def test_a_spent_or_forged_button_does_nothing(env: Env) -> None:
    switches = _setup(env)
    await env.inbound("/model")
    sonnet = _data(_buttons(env), "Sonnet")
    await _press(env, sonnet)
    await _press(env, sonnet)
    await _press(env, "nv5:aaaaaaaaaa")  # well-formed, never minted
    assert len(switches.calls) == 1
    assert sum(mm.text("zh-TW", "expired") in t for t in env.tg.texts()) == 2


async def test_only_the_person_who_opened_it_can_press(env: Env) -> None:
    switches = _setup(env)
    env.store.add_allow("telegram", "8", "bob", 1)
    await env.inbound("/model")
    await _press(env, _data(_buttons(env), "Sonnet"), sender="8")
    assert switches.calls == []
    assert mm.text("zh-TW", "not_owner") in env.tg.texts()
    await _press(env, _data(_buttons(env), "Sonnet"))
    assert len(switches.calls) == 1


async def test_a_stranger_pressing_is_dropped(env: Env) -> None:
    switches = _setup(env)
    await env.inbound("/model")
    await _press(env, _data(_buttons(env), "Sonnet"), sender="99")
    assert switches.calls == []


async def test_the_menu_expires_after_thirty_minutes(tmp_path) -> None:
    clock = FakeClock()
    e = await _make_env(tmp_path, clock)
    try:
        switches = _setup(e)
        await e.inbound("/model")
        clock.t += mm.MENU_TTL_S + 1
        await _press(e, _data(_buttons(e), "Sonnet"))
        assert switches.calls == [] and mm.text("zh-TW", "expired") in e.tg.texts()
    finally:
        await e.m.stop()
        e.db.close()


async def test_the_pane_step_lists_the_status_tree_and_goes_back(env: Env) -> None:
    switches = _setup(env, {
        "pane-1": {"agent_key": "claude", "model": "", "supports_model": True, "efforts": [], "known": []},
        "pane-2": {"agent_key": "codex", "model": "gpt-5.5", "supports_model": True, "efforts": [],
                   "known": ["gpt-5.5", "gpt-5.3-codex"]},
    }, _tree())
    await env.inbound("/model")
    # The /account link sits above cancel (the two chat menus link to each other).
    assert [label for label, _ in _buttons(env)] == ["main · claude · 預設", "coder · codex · gpt-5.5", "🔁 切換帳號", "✖ 取消"]
    await _press(env, _data(_buttons(env), "coder"))
    labels = [label for label, _ in _edited_buttons(env)]
    assert labels[:2] == ["✓ gpt-5.5", "gpt-5.3-codex"] and "◀ 換分格" in labels
    await _press(env, _data(_edited_buttons(env), "◀"))
    await _press(env, _data(_edited_buttons(env), "main"))
    await _press(env, _data(_edited_buttons(env), "Haiku"))
    assert switches.calls == [("pane-1", "haiku", "", "telegram:alice")]


async def test_a_pane_that_left_the_tree_is_refused(env: Env) -> None:
    tree = _tree()
    switches = _setup(env, {
        "pane-1": {"agent_key": "claude", "supports_model": True},
        "pane-2": {"agent_key": "claude", "supports_model": True},
    }, tree)
    await env.inbound("/model")
    coder = _data(_buttons(env), "coder")
    tree.pop()  # the child closed
    await _press(env, coder)
    assert switches.calls == [] and env.tg.menu_edits[-1][1] == mm.text("zh-TW", "expired")


async def test_terminal_and_modelless_panes_are_left_out(env: Env) -> None:
    _setup(env, {"pane-1": {"agent_key": "terminal"}})
    await env.inbound("/model")
    assert mm.text("zh-TW", "no_panes") in env.tg.texts()


async def test_an_effort_restarts_and_the_new_id_is_reported(env: Env) -> None:
    switches = _setup(env)
    switches.results.append({"ok": True, "pane_id": "pane-9", "method": "restart"})
    await env.inbound("/model")
    await _press(env, _data(_buttons(env), "⚙️"))
    await _press(env, _data(_edited_buttons(env), "Opus"))
    assert [label for label, _ in _edited_buttons(env)][:2] == ["low", "high"]
    await _press(env, _data(_edited_buttons(env), "high"))
    assert switches.calls == [("pane-1", "opus", "high", "telegram:alice")]
    assert switches.restarts == [True]  # the effort step said it restarts
    report = env.tg.texts()[-1]
    assert "Opus 5.5 · high" in report and mm.text("zh-TW", "restarted") in report
    assert "pane-1" not in report and "pane-9" not in report and "restart" not in report


async def test_a_busy_pane_is_switched_once_idle(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    switches = _setup(env)
    switches.results.append({"ok": False, "error_code": "pane-busy", "error": "busy", "hold": "mid-turn"})
    await env.inbound("/model")
    await _press(env, _data(_buttons(env), "Sonnet"))
    assert env.tg.menu_edits[-1][1].startswith("⏳")
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    await _press(env, _data(_edited_buttons(env), "閒置後切換"))
    assert "這一輪結束後" in env.tg.menu_edits[-1][1]
    assert [label for label, _ in _edited_buttons(env)] == [mm.text("zh-TW", "unqueue_button")]
    await asyncio.sleep(0.05)
    assert len(switches.calls) == 1  # not asked while busy
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _until(lambda: len(switches.calls) == 2 and any("✅" in t for t in env.tg.texts()))
    assert switches.calls[-1] == ("pane-1", "sonnet", "", "telegram:alice")
    assert pmq._pending == {}
    assert env.tg.menu_edits[-1][2] == []  # the cancel button is gone once it is made


async def test_a_wait_has_no_time_limit_and_a_typed_cancel_drops_it(env: Env, model_queue: list[Any]) -> None:
    switches = _setup(env)
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    switches.results.append({"ok": False, "error_code": "pane-busy", "error": "busy"})
    await env.inbound("/model sonnet")
    assert "/model cancel" in env.tg.texts()[-1]
    await asyncio.sleep(0.1)
    assert "pane-1" in pmq._pending and len(switches.calls) == 1
    assert [e["state"] for e in model_queue] == ["queued"]
    await env.inbound("/model cancel")
    await _until(lambda: any(t.startswith("已取消，") for t in env.tg.texts()))
    assert pmq._pending == {} and model_queue[-1]["state"] == "cancelled"
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await asyncio.sleep(0.05)
    assert len(switches.calls) == 1
    await env.inbound("/model cancel")
    assert env.tg.texts()[-1] == mm.text("zh-TW", "nothing_queued")


async def test_the_queued_steps_button_cancels(env: Env) -> None:
    switches = _setup(env)
    switches.results.append({"ok": False, "error_code": "pane-busy", "error": "busy", "hold": "mid-turn"})
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    await env.inbound("/model")
    await _press(env, _data(_buttons(env), "Sonnet"))
    await _press(env, _data(_edited_buttons(env), "閒置後切換"))
    await _press(env, _data(_edited_buttons(env), mm.text("zh-TW", "unqueue_button")))
    await _until(lambda: env.tg.menu_edits[-1][1].startswith("已取消，"))
    assert env.tg.menu_edits[-1][2] == [] and pmq._pending == {}


async def test_a_cancel_on_the_computer_is_said_in_the_chat(env: Env) -> None:
    switches = _setup(env)
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    switches.results.append({"ok": False, "error_code": "pane-busy", "error": "busy"})
    await env.inbound("/model sonnet")
    await pmq.cancel("pane-1", by="window")
    await _until(lambda: any("已在電腦上取消" in t for t in env.tg.texts()))


@pytest.mark.parametrize(("state", "reason"), [
    ({"exists": False, "busy": False, "display_status": ""}, "gone"),
    ({"exists": True, "busy": False, "display_status": "exited"}, "ended"),
    ({"exists": True, "busy": False, "display_status": "idle", "agent_key": "codex"}, "cli-changed"),
])
async def test_a_wait_is_dropped_and_said_when_its_pane_changes(
    env: Env, model_queue: list[Any], state: dict[str, Any], reason: str,
) -> None:
    switches = _setup(env)
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    switches.results.append({"ok": False, "error_code": "pane-busy", "error": "busy"})
    await env.inbound("/model sonnet")
    env.fake.states["pane-1"] = state
    await _until(lambda: pmq._pending == {})
    assert len(switches.calls) == 1
    assert model_queue[-1]["state"] == "cleared" and model_queue[-1]["reason"] == reason
    await _until(lambda: any("的請求已取消" in t for t in env.tg.texts()))


async def test_a_newer_wait_replaces_the_older(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    switches = _setup(env)
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    switches.results += [{"ok": False, "error_code": "pane-busy", "error": "busy"}] * 2
    await env.inbound("/model sonnet")
    await env.inbound("/model haiku")
    await _until(lambda: any("已由新的取代" in t and "Sonnet" in t for t in env.tg.texts()))
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _until(lambda: len(switches.calls) == 3)
    assert switches.calls[-1][1] == "haiku"


async def test_typed_model_switches_the_numbered_pane(env: Env) -> None:
    switches = _setup(env, {
        "pane-1": {"agent_key": "claude", "supports_model": True},
        "pane-2": {"agent_key": "codex", "supports_model": True},
    }, _tree())
    await env.inbound("/model 2 gpt-5.5")
    assert switches.calls == [("pane-2", "gpt-5.5", "", "telegram:alice")]


async def test_a_failed_switch_says_why(env: Env) -> None:
    switches = _setup(env)
    switches.results.append({"ok": False, "error_code": "model-unsupported", "error": "nope"})
    await env.inbound("/model sonnet")
    assert any(t.startswith("❌") and "nope" in t for t in env.tg.texts())
    assert not any(kind == "channels.model_switched" for kind, _ in env.fake.events)


@pytest.mark.parametrize(("code", "said"), [
    ("model-extra-usage", "這個模型可能會用到額外用量，請在電腦上自己選。"),
    ("picker-not-shown", "讀不到模型選單。請再試一次，或在電腦上自己選。"),
])
async def test_a_switch_only_the_user_can_make_says_so_in_words(env: Env, code: str, said: str) -> None:
    switches = _setup(env)
    switches.results.append({"ok": False, "error_code": code, "error": "raw reason"})
    await env.inbound("/model sonnet")
    report = env.tg.texts()[-1]
    assert report.startswith("❌") and report.endswith("：" + said) and "raw reason" not in report


async def test_without_buttons_the_menu_is_numbered_lines(env: Env) -> None:
    _setup(env)
    env.tg.capabilities = Capabilities(threads=True, create_location=True, edit=True, typing=True,
                                       buttons=False, text_limit=4000)
    await env.inbound("/model")
    assert env.tg.menus == []
    text = env.tg.texts()[-1]
    assert "1. " in text and "opus, sonnet, haiku, fable" in text and "/model 1 sonnet" in text


async def test_status_offers_the_model_button_which_opens_the_menu(env: Env) -> None:
    switches = _setup(env)
    await env.inbound("/status")
    status = env.tg.texts()[-1]
    assert env.tg.buttons[status] == [("🧠 切換模型", mm.OPEN_CALLBACK)]
    await _press(env, mm.OPEN_CALLBACK)
    assert env.tg.menus and env.fake.delivered == []
    await _press(env, _data(_buttons(env), "Fable"))
    assert switches.calls[-1][1] == "fable"


async def test_cancel_closes_the_menu(env: Env) -> None:
    switches = _setup(env)
    await env.inbound("/model")
    sonnet = _data(_buttons(env), "Sonnet")
    await _press(env, _data(_buttons(env), "✖"))
    assert env.tg.menu_edits[-1][1:] == (mm.text("zh-TW", "cancelled"), [])
    await _press(env, sonnet)
    assert switches.calls == []


@pytest.mark.parametrize("revoke", ["allow", "binding"])
async def test_a_wait_rechecks_the_sender_and_the_binding_before_switching(
    env: Env, monkeypatch: pytest.MonkeyPatch, revoke: str,
) -> None:
    switches = _setup(env)
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    switches.results.append({"ok": False, "error_code": "pane-busy", "error": "busy"})
    await env.inbound("/model sonnet")
    if revoke == "allow":
        env.store.remove_allow("telegram", "7")
    else:
        env.store.unbind("pane-1")
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _until(lambda: pmq._pending == {})
    assert len(switches.calls) == 1  # only the first, busy attempt
    assert not any("✅" in t for t in env.tg.texts())


PICKER = [{"id": "default", "label": "Default (recommended)", "current": False},
          {"id": "claude-opus-5-5", "label": "Opus 5.5", "current": False},
          {"id": "claude-fable-5-2", "label": "Fable 5.2", "current": False},
          {"id": "claude-opus-4-8", "label": "Opus 4.8", "current": True}]


def _listing(env: Env, answers: list[dict[str, Any]]) -> list[str]:
    """The list_models seam: answers in turn, recording each pane it was asked about."""
    asked: list[str] = []

    async def list_models(pane_id: str) -> dict[str, Any]:
        asked.append(pane_id)
        return answers.pop(0) if answers else {"ok": False, "error_code": "pane-busy"}

    env.m._seams.list_models = list_models
    return asked


async def test_a_claude_pane_offers_the_exact_models_its_own_picker_lists(env: Env) -> None:
    switches = _setup(env)
    asked = _listing(env, [{"ok": True, "models": PICKER}])
    await env.inbound("/model")
    assert asked == ["pane-1"]
    labels = [label for label, _ in _buttons(env)]
    assert labels[:4] == ["Default (recommended)", "Opus 5.5", "Fable 5.2", "✓ Opus 4.8"]
    assert "Opus 4.8" in env.tg.menus[-1][1]  # "now on" names the exact model
    await _press(env, _data(_buttons(env), "Opus 5.5"))
    assert switches.calls == [("pane-1", "claude-opus-5-5", "", "telegram:alice")]
    assert switches.restarts == [False]  # never restarted unasked
    report = next(t for t in env.tg.texts() if "✅" in t)
    assert "Opus 5.5" in report
    # Kept for the window's model chip, which never opens the picker itself.
    assert mm.picker_rows("claude") == tuple((m["id"], m["label"]) for m in PICKER)
    mm.remember_picker_rows("claude", ())


async def test_without_a_picker_list_the_families_are_offered(env: Env) -> None:
    _setup(env)
    _listing(env, [{"ok": False, "error_code": "pane-busy"}])
    await env.inbound("/model")
    assert [label for label, _ in _buttons(env)][:4] == ["✓ Opus 5.5", "Sonnet 5.5", "Haiku 5.5", "Fable 5.2"]


async def test_the_families_carry_the_version_the_pane_answered_on(env: Env) -> None:
    _setup(env, {"pane-1": {"agent_key": "claude", "model": "opus", "supports_model": True,
                            "efforts": [], "known": [], "running": "claude-opus-5-5"}})
    _listing(env, [{"ok": False, "error_code": "pane-busy"}])
    await env.inbound("/model")
    assert [label for label, _ in _buttons(env)][:4] == ["✓ Opus 5.5", "Sonnet 5.5", "Haiku 5.5", "Fable 5.2"]
    assert "Opus 5.5" in env.tg.menus[-1][1]


async def test_a_switch_that_needs_a_restart_asks_first_and_keeps_the_pane(env: Env) -> None:
    switches = _setup(env)
    _listing(env, [{"ok": True, "models": PICKER}])
    switches.results += [{"ok": False, "error_code": "needs-restart", "error": "x", "fallback": "model-not-in-picker"},
                         {"ok": True, "pane_id": "pane-9", "method": "restart"}]
    await env.inbound("/model")
    await _press(env, _data(_buttons(env), "Fable"))
    assert switches.restarts == [False]
    body = env.tg.menu_edits[-1][1]
    assert "Fable 5.2" in body and mm.text("zh-TW", "restart_button") in [l for l, _ in _edited_buttons(env)]
    assert "model-not-in-picker" not in body and not any("✅" in t for t in env.tg.texts())
    await _press(env, _data(_edited_buttons(env), mm.text("zh-TW", "restart_button")))
    assert switches.calls[-1] == ("pane-1", "claude-fable-5-2", "", "telegram:alice")
    assert switches.restarts == [False, True]
    report = env.tg.texts()[-1]
    assert "✅" in report and mm.text("zh-TW", "restarted") in report
    for internal in ("model-not-in-picker", "restart)", "pane-1", "pane-9", "fallback"):
        assert internal not in report


async def test_cancel_at_the_restart_question_restarts_nothing(env: Env) -> None:
    switches = _setup(env)
    switches.results.append({"ok": False, "error_code": "needs-restart", "error": "x"})
    await env.inbound("/model")
    await _press(env, _data(_buttons(env), "Sonnet"))
    await _press(env, _data(_edited_buttons(env), "✖"))
    assert switches.restarts == [False]


async def test_a_typed_switch_that_needs_a_restart_asks_too(env: Env) -> None:
    switches = _setup(env)
    switches.results += [{"ok": False, "error_code": "needs-restart", "error": "x"},
                         {"ok": True, "pane_id": "pane-9", "method": "restart"}]
    await env.inbound("/model claude-opus-4-1")
    assert switches.restarts == [False]
    await _press(env, _data(_buttons(env), mm.text("zh-TW", "restart_button")))
    assert switches.restarts == [False, True] and switches.calls[-1][1] == "claude-opus-4-1"


async def test_a_restart_agreed_to_survives_the_busy_wait(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    switches = _setup(env)
    switches.results += [{"ok": False, "error_code": "needs-restart", "error": "x"},
                         {"ok": False, "error_code": "pane-busy", "error": "busy", "hold": "mid-turn"},
                         {"ok": True, "pane_id": "pane-9", "method": "restart"}]
    await env.inbound("/model")
    await _press(env, _data(_buttons(env), "Sonnet"))
    await _press(env, _data(_edited_buttons(env), mm.text("zh-TW", "restart_button")))
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    await _press(env, _data(_edited_buttons(env), "閒置後切換"))
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _until(lambda: len(switches.calls) == 3)
    assert switches.restarts == [False, True, True]
    await _until(lambda: any("✅" in t for t in env.tg.texts()))
    assert not any("這次沒有切換" in t for t in env.tg.texts())


async def test_without_buttons_a_queued_switch_keeps_its_restart(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    switches = _setup(env)
    env.tg.capabilities = Capabilities(threads=True, create_location=True, edit=True, typing=True,
                                       buttons=False, text_limit=4000)
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    switches.results.append({"ok": False, "error_code": "pane-busy", "error": "busy"})
    await env.inbound("/model claude-opus-4-1")
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _until(lambda: len(switches.calls) == 2)
    assert switches.restarts == [True, True]


async def test_a_queued_switch_never_agreed_to_restart_says_how(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    switches = _setup(env)
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "running"}
    switches.results += [{"ok": False, "error_code": "pane-busy", "error": "busy"},
                         {"ok": False, "error_code": "needs-restart", "error": "x"}]
    await env.inbound("/model sonnet")
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _until(lambda: len(switches.calls) == 2)
    assert switches.restarts == [False, False]
    await _until(lambda: any("這次沒有切換" in t for t in env.tg.texts()))



RESTART_NOTE = "換模型會重新啟動分格，對話會接著進行。"


async def test_the_model_step_says_a_switch_restarts_a_cli_that_cannot_switch_in_place(env: Env) -> None:
    _setup(env, {"pane-1": {"agent_key": "qwen", "model": "qwen3-coder", "supports_model": True,
                            "efforts": [], "known": ["qwen3-coder"]}})
    await env.inbound("/model")
    assert RESTART_NOTE in env.tg.menus[-1][1]


async def test_the_model_step_of_claude_says_nothing_of_a_restart(env: Env) -> None:
    _setup(env)
    _listing(env, [{"ok": False, "error_code": "pane-busy"}])
    await env.inbound("/model")
    assert RESTART_NOTE not in env.tg.menus[-1][1]
