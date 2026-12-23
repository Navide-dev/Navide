"""Pane-id aliases: keeping a running CLI reachable after its pane is rebuilt.

A pane id belongs to the pane object, not to the CLI process inside it. Every
path that rebuilds a pane around a PTY that never stopped — a window reload, a
detach, taking a run group back from a detached window — mints a new one, while
the CLI keeps quoting the id it was handed at spawn time (the `?pane=` in its
/plan-mcp URL, and whatever session attribution recorded back then).

These tests cover the registry that maps the old id onto the current pane, and
the three id-keyed tables that have to follow it: the push channel, the Stop
hook's counters, and the activity cache the MCP status tools read.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, hook_drain, push_delivery
from agent_team_backend.cli_vendors.base import PushChannel


@pytest.fixture(autouse=True)
def _clean_registry() -> Any:
    agent_messaging._reset_for_test()
    push_delivery._reset_for_test()
    hook_drain._reset_for_test()
    app._pane_activity.clear()
    app._pane_background_tasks.clear()
    app._pane_background_ended.clear()
    yield
    agent_messaging._reset_for_test()
    push_delivery._reset_for_test()
    hook_drain._reset_for_test()
    app._pane_activity.clear()
    app._pane_background_tasks.clear()
    app._pane_background_ended.clear()


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


def _session() -> app.Session:
    return app.Session(FakeWebSocket())  # type: ignore[arg-type]


# ── Registry ───────────────────────────────────────────────────────────────
def test_a_former_id_resolves_to_the_pane_that_replaced_it() -> None:
    agent_messaging.register("new", "reviewer", "/ws/alpha", agent_key="claude")
    assert agent_messaging.add_aliases("new", ["old"], "/ws/alpha") == ["old"]

    entry = agent_messaging.current("old")
    assert entry is not None
    assert entry.pane_id == "new"
    assert entry.name == "reviewer"


def test_get_stays_strict_so_only_callers_that_opt_in_follow_an_alias() -> None:
    """`get` answers "is this id a pane", which a former id is not. Everything
    that means "who is the process holding this id" asks `current` instead."""
    agent_messaging.register("new", "reviewer", "/ws/alpha")
    agent_messaging.add_aliases("new", ["old"], "/ws/alpha")
    assert agent_messaging.get("old") is None


def test_a_chain_is_flattened_so_the_first_id_still_lands_on_the_last_pane() -> None:
    agent_messaging.register("b", "reviewer", "/ws/alpha")
    agent_messaging.add_aliases("b", ["a"], "/ws/alpha")
    agent_messaging.register("c", "reviewer", "/ws/alpha")
    agent_messaging.add_aliases("c", ["b"], "/ws/alpha")

    assert agent_messaging.resolve_alias("a") == "c"
    assert agent_messaging.resolve_alias("b") == "c"


def test_an_alias_wins_over_the_predecessor_entry_a_detach_has_not_dropped_yet() -> None:
    """The child window registers the pane before the parent unregisters it, so
    for a moment both ids are in the registry. The id the CLI holds must resolve
    to the pane it is attached to now — otherwise the pane sees its successor as
    somebody else and can message itself."""
    agent_messaging.register("old", "reviewer", "/ws/alpha")
    agent_messaging.register("new", "reviewer", "/ws/alpha")
    agent_messaging.add_aliases("new", ["old"], "/ws/alpha")

    entry = agent_messaging.current("old")
    assert entry is not None and entry.pane_id == "new"


def test_a_former_id_from_another_workspace_is_refused() -> None:
    agent_messaging.register("old", "reviewer", "/ws/beta")
    agent_messaging.register("new", "reviewer", "/ws/alpha")
    assert agent_messaging.add_aliases("new", ["old"], "/ws/alpha") == []
    assert agent_messaging.resolve_alias("old") == ""


def test_an_alias_is_not_repointed_across_workspaces() -> None:
    agent_messaging.register("new", "reviewer", "/ws/alpha")
    agent_messaging.add_aliases("new", ["old"], "/ws/alpha")
    agent_messaging.register("other", "reviewer", "/ws/beta")
    assert agent_messaging.add_aliases("other", ["old"], "/ws/beta") == []
    assert agent_messaging.resolve_alias("old") == "new"


def test_empty_and_self_referential_former_ids_are_ignored() -> None:
    agent_messaging.register("new", "reviewer", "/ws/alpha")
    assert agent_messaging.add_aliases("new", ["", "  ", "new"], "/ws/alpha") == []
    assert agent_messaging.resolve_alias("new") == ""


def test_an_id_that_comes_back_stops_being_an_alias_of_itself() -> None:
    """A→B, then A returns declaring B. Flattening would repoint A at A, which
    is not an alias — it is a pane."""
    agent_messaging.register("b", "reviewer", "/ws/alpha")
    agent_messaging.add_aliases("b", ["a"], "/ws/alpha")
    agent_messaging.register("a", "reviewer", "/ws/alpha")
    agent_messaging.add_aliases("a", ["b"], "/ws/alpha")

    assert agent_messaging.resolve_alias("a") == ""
    assert agent_messaging.resolve_alias("b") == "a"
    entry = agent_messaging.current("a")
    assert entry is not None and entry.pane_id == "a"


def test_claiming_an_id_a_connected_window_still_mirrors_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """It cannot be refused — a detach declares the id while the parent window
    is still online and owns it — so it is at least made visible."""
    agent_messaging.register("old", "reviewer", "/ws/alpha")
    agent_messaging.register("new", "reviewer", "/ws/alpha")
    with caplog.at_level("WARNING"):
        agent_messaging.add_aliases("new", ["old"], "/ws/alpha")
    assert "still online" in caplog.text


def test_claiming_an_offline_id_is_the_ordinary_case_and_says_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    agent_messaging.register("old", "reviewer", "/ws/alpha")
    agent_messaging._PANES["old"].offline_since = 1.0
    with caplog.at_level("WARNING"):
        agent_messaging.register("new", "reviewer", "/ws/alpha")
        agent_messaging.add_aliases("new", ["old"], "/ws/alpha")
    assert caplog.text == ""


def test_is_vacated_separates_holding_an_id_from_merely_having_had_it() -> None:
    agent_messaging.register("live", "reviewer", "/ws/alpha")
    assert agent_messaging.is_vacated("live") is False
    assert agent_messaging.is_vacated("never-registered") is True
    agent_messaging._PANES["live"].offline_since = 1.0
    assert agent_messaging.is_vacated("live") is True


def test_closing_the_pane_retires_the_ids_it_answered_to() -> None:
    agent_messaging.register("new", "reviewer", "/ws/alpha")
    agent_messaging.add_aliases("new", ["old"], "/ws/alpha")

    agent_messaging.unregister("new")

    assert agent_messaging.resolve_alias("old") == ""
    assert agent_messaging.current("old") is None


def test_unregistering_the_superseded_id_leaves_the_alias_alone() -> None:
    """A detach ends with the parent window unregistering the id its child has
    already adopted. Dropping the alias there would undo the hand-over."""
    agent_messaging.register("old", "reviewer", "/ws/alpha")
    agent_messaging.register("new", "reviewer", "/ws/alpha")
    agent_messaging.add_aliases("new", ["old"], "/ws/alpha")

    agent_messaging.unregister("old")

    entry = agent_messaging.current("old")
    assert entry is not None and entry.pane_id == "new"


def test_a_purged_pane_takes_its_former_ids_with_it() -> None:
    agent_messaging.register("new", "reviewer", "/ws/alpha")
    agent_messaging.add_aliases("new", ["old"], "/ws/alpha")
    entry = agent_messaging._PANES["new"]
    entry.offline_since = -agent_messaging.OFFLINE_GRACE_S

    assert agent_messaging.purge_expired() == ["new"]
    assert agent_messaging.resolve_alias("old") == ""


# ── agent_msg.register ─────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_register_handler_records_former_pane_ids() -> None:
    session = _session()
    await app.handle_message(session, {
        "id": "r1",
        "type": "agent_msg.register",
        "payload": {
            "pane_id": "new",
            "name": "reviewer",
            "workspace_path": "/ws/alpha",
            "agent_key": "claude",
            "former_pane_ids": ["old"],
        },
    })
    resp = session.websocket.sent[-1]  # type: ignore[attr-defined]
    assert resp["payload"]["pane_id"] == "new"
    assert agent_messaging.resolve_alias("old") == "new"


@pytest.mark.asyncio
async def test_register_handler_without_former_ids_registers_nothing() -> None:
    session = _session()
    await app.handle_message(session, {
        "id": "r1",
        "type": "agent_msg.register",
        "payload": {"pane_id": "new", "name": "reviewer", "workspace_path": "/ws/alpha"},
    })
    assert agent_messaging._ALIASES == {}


# ── Push channels ──────────────────────────────────────────────────────────
def _wire_channel(pane_id: str) -> None:
    channel = PushChannel(input_file_flag="--input-file", record_type="user")
    push_delivery._panes[pane_id] = push_delivery.PaneChannel(
        pane_id=pane_id, agent_key="qwen", kind=push_delivery.KIND_FILE, channel=channel
    )


def test_adopt_moves_a_still_running_panes_channel_onto_its_new_id() -> None:
    """The window reloaded: its registration went offline with it, and nothing
    live is holding the old id."""
    _wire_channel("old")
    assert push_delivery.adopt("new", ["old"]) == "old"

    state = push_delivery.get("new")
    assert state is not None and state.pane_id == "new"
    assert push_delivery.get("old") is None


def test_adopt_leaves_a_live_panes_channel_where_it_is() -> None:
    """A pane a connected window still mirrors keeps its channel however the id
    came to be declared — taking it would strand that pane for good, and only
    restarting its CLI could give it another one. The alias itself still
    stands: resolving an old id is additive, moving a channel is not."""
    agent_messaging.register("old", "reviewer", "/ws/alpha")
    agent_messaging.register("new", "reviewer", "/ws/alpha")
    agent_messaging.add_aliases("new", ["old"], "/ws/alpha")
    _wire_channel("old")

    assert push_delivery.adopt("new", ["old"]) == ""
    assert push_delivery.get("old") is not None
    assert push_delivery.get("new") is None
    assert agent_messaging.resolve_alias("old") == "new"


def test_adopt_takes_the_channel_once_the_holder_goes_offline() -> None:
    agent_messaging.register("old", "reviewer", "/ws/alpha")
    _wire_channel("old")
    agent_messaging._PANES["old"].offline_since = 1.0

    assert push_delivery.adopt("new", ["old"]) == "old"
    assert push_delivery.get("new") is not None


def test_adopt_never_takes_a_channel_from_a_pane_that_has_one() -> None:
    _wire_channel("old")
    _wire_channel("new")
    assert push_delivery.adopt("new", ["old"]) == ""
    assert push_delivery.get("old") is not None


@pytest.mark.asyncio
async def test_register_handler_reports_the_adopted_channel_as_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(push_delivery, "channel_for", lambda _key: object())
    _wire_channel("old")
    session = _session()
    await app.handle_message(session, {
        "id": "r1",
        "type": "agent_msg.register",
        "payload": {
            "pane_id": "new",
            "name": "reviewer",
            "workspace_path": "/ws/alpha",
            "agent_key": "qwen",
            "former_pane_ids": ["old"],
        },
    })
    events = [
        m for m in session.websocket.sent  # type: ignore[attr-defined]
        if m.get("type") == "agent_msg.push_state"
    ]
    assert events and events[0]["payload"] == {
        "pane_id": "new", "kind": push_delivery.KIND_FILE, "ready": True
    }


# ── Stop-hook counters and the activity cache ──────────────────────────────
def test_hook_drain_counters_follow_the_pane_to_its_new_id() -> None:
    agent_messaging.register("new", "reviewer", "/ws/alpha", agent_key="claude")
    agent_messaging.add_aliases("new", ["old"], "/ws/alpha")
    hook_drain._blocked_at["new"] = time.monotonic()

    # The log reader reports the turn under the id attribution recorded at spawn.
    assert hook_drain.turn_end_is_superseded("old") is True


def test_activity_is_filed_under_the_id_the_status_tools_look_up() -> None:
    """One entry per pane, filed where cli_get_status / cli_wait_idle look —
    and readable from either id, so the hook path (which arrives naming the old
    one) reads back what the log sink wrote rather than a second entry."""
    agent_messaging.register("new", "reviewer", "/ws/alpha", agent_key="claude")
    agent_messaging.add_aliases("new", ["old"], "/ws/alpha")

    app._record_pane_activity("old", "turn_complete", "done")

    assert list(app._pane_activity) == ["new"]
    assert app.pane_activity("new") == app.pane_activity("old")
    assert app.pane_activity("new")["text"] == "done"  # type: ignore[index]


# ── Busy state and activity across a window reload ─────────────────────────
def _vacated_working_pane(old: str = "old") -> None:
    """A pane mid-turn whose window just reloaded: it reported busy, its CLI's
    last event opened a turn, and the window that mirrored it went away."""
    owner = object()
    agent_messaging.register(old, "reviewer", "/ws/alpha", agent_key="claude", owner=owner)
    agent_messaging.set_busy(old, True, "running")
    app._record_pane_activity(old, "agent_active", "", source="hook")
    agent_messaging.drop_owner(owner)


async def _register_with_former(session: Any, former: list[str]) -> dict[str, Any]:
    await app.handle_message(session, {
        "id": "r1",
        "type": "agent_msg.register",
        "payload": {
            "pane_id": "new",
            "name": "reviewer",
            "workspace_path": "/ws/alpha",
            "agent_key": "claude",
            "former_pane_ids": former,
        },
    })
    return session.websocket.sent[-1]["payload"]  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_a_reloaded_pane_keeps_its_busy_state_and_last_activity() -> None:
    _vacated_working_pane()

    payload = await _register_with_former(_session(), ["old"])

    entry = agent_messaging.get("new")
    assert entry is not None
    assert entry.busy is True
    assert entry.display_status == "running"
    activity = app.pane_activity("new")
    assert activity is not None and activity["event_type"] == "agent_active"
    assert "old" not in app._pane_activity
    # The window rebuilds its turn clocks from this.
    assert payload["activity"]["event_type"] == "agent_active"
    assert payload["activity"]["age_ms"] >= 0
    assert payload["activity"]["turn_started_age_ms"] >= payload["activity"]["age_ms"]


@pytest.mark.asyncio
async def test_a_live_former_id_keeps_its_state() -> None:
    """A detach registers the pane in the child before the parent lets go: the
    id is still held, so nothing is taken from it (as push_delivery.adopt)."""
    agent_messaging.register("old", "reviewer", "/ws/alpha", agent_key="claude", owner=object())
    agent_messaging.set_busy("old", True, "running")
    app._record_pane_activity("old", "agent_active", "", source="hook")

    payload = await _register_with_former(_session(), ["old"])

    assert agent_messaging.get("new").busy is False  # type: ignore[union-attr]
    assert "old" in app._pane_activity
    assert "activity" not in payload


@pytest.mark.asyncio
async def test_a_pane_with_activity_of_its_own_keeps_it() -> None:
    _vacated_working_pane()
    app._pane_activity["new"] = {**app._pane_activity["old"], "event_type": "turn_complete", "text": "done"}

    await _register_with_former(_session(), ["old"])

    assert app.pane_activity("new")["event_type"] == "turn_complete"  # type: ignore[index]


# ── Background tasks across a window reload ────────────────────────────────
def _vacated_pane_with_background_task(task_ids: str = "bsleep1") -> None:
    """The turn ended with a shell moved to the background, still running; then
    the window reloaded."""
    owner = object()
    agent_messaging.register("old", "reviewer", "/ws/alpha", agent_key="claude", owner=owner)
    app._record_pane_activity("old", "agent_active", task_ids, detail="background:start", source="log")
    app._record_pane_activity("old", "turn_complete", "finished", source="log")
    agent_messaging.drop_owner(owner)


@pytest.mark.asyncio
async def test_a_reloaded_pane_gets_back_its_running_background_tasks() -> None:
    _vacated_pane_with_background_task()

    payload = await _register_with_former(_session(), ["old"])

    assert set(app._pane_background_tasks.get("new", {})) == {"bsleep1"}
    assert "old" not in app._pane_background_tasks
    tasks = payload["background_tasks"]
    assert [t["id"] for t in tasks] == ["bsleep1"]
    assert tasks[0]["age_ms"] >= 0


async def _replace_placeholder(session: app.Session, replaced_by: str = "new") -> dict[str, Any]:
    """The order a window replaces a pane in (App.vue spawnPane, replacePaneId):
    the old id is unregistered first, so the replacement gets its handle back
    unsuffixed, and only then is the new id registered with the old one as its
    former id."""
    await app.handle_message(session, {
        "id": "u1",
        "type": "agent_msg.unregister",
        "payload": {"pane_id": "old", **({"replaced_by": replaced_by} if replaced_by else {})},
    })
    return await _register_with_former(session, ["old"])


@pytest.mark.asyncio
async def test_a_replaced_pane_hands_its_turn_and_background_tasks_to_the_new_id() -> None:
    """Windows VM 2026-12-15: after a reload a pane with a background task read
    idle. The unregister forgot the old id's activity before the new id could
    adopt it, so neither the running task nor a long turn came back."""
    session = _session()
    await app.handle_message(session, {
        "id": "r0",
        "type": "agent_msg.register",
        "payload": {"pane_id": "old", "name": "reviewer", "workspace_path": "/ws/alpha", "agent_key": "claude"},
    })
    app._record_pane_activity("old", "agent_active", "", source="hook")
    app._record_pane_activity("old", "agent_active", "bsleep1", detail="background:start", source="log")

    payload = await _replace_placeholder(session)

    # The background task, from the same answer the window seeds its terminal with.
    assert [t["id"] for t in payload["background_tasks"]] == ["bsleep1"]
    assert set(app._pane_background_tasks.get("new", {})) == {"bsleep1"}
    assert "old" not in app._pane_background_tasks
    # The long turn (activity only): the window rebuilds its turn clocks from it.
    assert payload["activity"]["event_type"] == "agent_active"
    assert payload["activity"]["turn_started_age_ms"] >= payload["activity"]["age_ms"]
    assert app.pane_activity("new")["event_type"] == "agent_active"  # type: ignore[index]
    assert "old" not in app._pane_activity


@pytest.mark.asyncio
async def test_a_closed_pane_still_drops_its_activity() -> None:
    session = _session()
    await app.handle_message(session, {
        "id": "r0",
        "type": "agent_msg.register",
        "payload": {"pane_id": "old", "name": "reviewer", "workspace_path": "/ws/alpha", "agent_key": "claude"},
    })
    app._record_pane_activity("old", "agent_active", "bsleep1", detail="background:start", source="log")

    await app.handle_message(session, {"id": "u1", "type": "agent_msg.unregister", "payload": {"pane_id": "old"}})

    assert "old" not in app._pane_activity
    assert "old" not in app._pane_background_tasks


@pytest.mark.asyncio
async def test_a_finished_background_task_is_not_handed_back() -> None:
    _vacated_pane_with_background_task("b1\na2")
    app._record_pane_activity("old", "agent_active", "b1", detail="background:end", source="log")

    payload = await _register_with_former(_session(), ["old"])

    assert [t["id"] for t in payload["background_tasks"]] == ["a2"]


def test_an_end_logged_before_its_start_keeps_the_task_ended() -> None:
    """A fast command's completion is logged before the record that launched
    it — the window's own tracker ignores such a late start, and so does this."""
    agent_messaging.register("p", "reviewer", "/ws/alpha")
    app._record_pane_activity("p", "agent_active", "b1", detail="background:end", source="log")
    app._record_pane_activity("p", "agent_active", "b1", detail="background:start", source="log")
    assert app.pane_background_tasks("p") == []


def test_a_turn_end_counts_as_a_sign_of_life_for_the_fuse() -> None:
    """The window's fuse runs from the latest of the task's start and the last
    turn end, so the age handed back does too."""
    agent_messaging.register("p", "reviewer", "/ws/alpha")
    app._record_pane_activity("p", "agent_active", "b1", detail="background:start", source="log")
    app._pane_background_tasks["p"]["b1"] -= 3600
    app._record_pane_activity("p", "turn_complete", "done", source="log")
    assert app.pane_background_tasks("p")[0]["age_ms"] < 60_000


def test_forgetting_a_pane_drops_its_background_tasks() -> None:
    agent_messaging.register("p", "reviewer", "/ws/alpha")
    app._record_pane_activity("p", "agent_active", "b1", detail="background:start", source="log")
    app.forget_pane_activity("p")
    assert "p" not in app._pane_background_tasks


def test_a_task_past_the_windows_fuse_is_not_handed_back() -> None:
    """Past 30 minutes without a sign of life the window had stopped counting
    it (a task killed outside TaskStop logs no end); a reload must not revive
    it — the rebuilt terminal's replayed screen would restart its fuse."""
    agent_messaging.register("p", "reviewer", "/ws/alpha")
    app._record_pane_activity("p", "agent_active", "b1\na2", detail="background:start", source="log")
    app._pane_background_tasks["p"]["b1"] -= 31 * 60
    assert [t["id"] for t in app.pane_background_tasks("p")] == ["a2"]
