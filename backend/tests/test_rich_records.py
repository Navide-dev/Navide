"""rich.record / rich.history record: the Formatted view's turns of a pane
whose CLI keeps no log Navide reads.

The window keeps each prompt Navide sent and, at each turn end, the screen
text the turn added. Pinned here: a prompt opens a turn and the next reply
fills it; a reply with no open turn is a turn of its own; the window hears it
as ``rich.record`` (never agent.activity, which drives turn ends elsewhere);
paging from the newest end; a long reply is cut on the page and read whole,
in segments when asked;
the record follows the pane across a reopen (new pane id, same first spawn);
secret-shaped text is masked before it is kept; a sign-in pane is refused;
old rows age out.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app, login_panes
from agent_team_backend.db import Database
from agent_team_backend.rich_records import RichRecords

WS = "/work/proj"


@pytest.fixture()
def events(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    monkeypatch.setattr(app, "rich_records", RichRecords(Database(tmp_path / "navide.db")))
    panes = [SimpleNamespace(pane_id="pane-1", agent="devin", spawned_at="2026-12-10T01:00:00Z")]
    monkeypatch.setattr(app, "project_store", SimpleNamespace(
        peek=lambda ws: SimpleNamespace(panes=panes) if ws == WS else None,
    ), raising=False)
    sent: list[dict[str, Any]] = []

    async def broadcast(event: dict[str, Any], **_: Any) -> None:
        sent.append(event)

    monkeypatch.setattr(app, "broadcast", broadcast)
    login_panes._reset_for_test()
    sent.append({"panes": panes})
    return sent


async def _record(kind: str, text: str, pane_id: str = "pane-1") -> dict[str, Any]:
    return await app.record_rich_turn(pane_id=pane_id, workspace_path=WS, kind=kind, text=text)


async def _page(pane_id: str = "pane-1", **kw: Any) -> dict[str, Any]:
    return await app.scan_session_history(pane_id=pane_id, record=True, workspace_path=WS, **kw)


async def test_prompt_then_reply_is_one_turn(events) -> None:
    assert (await _record("prompt", "fix the build"))["ok"] is True
    assert (await _record("reply", "Build fixed.\n2 files changed"))["ok"] is True
    await _record("reply", "a turn started in the terminal")

    page = await _page()

    assert page["ok"] is True and page["has_older"] is False
    assert [(t["prompt"], t["reply"], t["screen"]) for t in page["turns"]] == [
        ("fix the build", "Build fixed.\n2 files changed", True),
        ("", "a turn started in the terminal", True),
    ]
    assert page["turns"][0]["started_at"] and page["turns"][0]["ended_at"]


async def test_the_window_hears_it_as_its_own_event(events) -> None:
    await _record("prompt", "hello")
    await _record("reply", "hi there")

    sent = [e for e in events if "type" in e]
    assert [e["type"] for e in sent] == ["rich.record", "rich.record"]
    assert [(e["payload"]["event_type"], e["payload"]["detail"], e["payload"]["text"]) for e in sent] == [
        ("agent_active", "user", "hello"), ("turn_complete", "screen", "hi there"),
    ]
    assert sent[0]["payload"]["pane_id"] == "pane-1"


async def test_pages_walk_back_to_the_first_turn(events) -> None:
    for n in range(7):
        await _record("prompt", f"p{n}")
        await _record("reply", f"r{n}")

    newest = await _page(limit=3)
    older = await _page(limit=3, before=newest["start"])
    first = await _page(limit=3, before=older["start"])

    assert [t["prompt"] for t in newest["turns"]] == ["p4", "p5", "p6"]
    assert [t["prompt"] for t in older["turns"]] == ["p1", "p2", "p3"]
    assert [t["prompt"] for t in first["turns"]] == ["p0"]
    assert (newest["has_older"], older["has_older"], first["has_older"]) == (True, True, False)


async def test_a_long_reply_is_cut_on_the_page_and_read_whole(events) -> None:
    long = "x" * (app._HISTORY_REPLY_MAX_CHARS + 5)
    await _record("prompt", "dump it")
    await _record("reply", long)

    (turn,) = (await _page())["turns"]
    assert turn["truncated"] is True and len(turn["reply"]) == app._HISTORY_REPLY_MAX_CHARS

    by_index = await _page(full=True, index=turn["index"])
    by_time = await _page(full=True, started_at=turn["started_at"], prompt="dump it")
    assert by_index["reply"] == long and by_time["reply"] == long
    assert (await _page(full=True, index=turn["index"] + 99))["error"] == "turn-missing"


async def test_the_record_follows_the_pane_across_a_reopen(events) -> None:
    await _record("prompt", "before the reopen")
    await _record("reply", "done")
    events[0]["panes"][0].pane_id = "pane-2"  # restored under a new id

    page = await _page(pane_id="pane-2")

    assert [t["prompt"] for t in page["turns"]] == ["before the reopen"]


async def test_a_pane_without_a_restore_record_keeps_its_own(events) -> None:
    await _record("prompt", "untracked", pane_id="pane-x")

    assert [t["prompt"] for t in (await _page(pane_id="pane-x"))["turns"]] == ["untracked"]
    assert [t["prompt"] for t in (await _page())["turns"]] == []


async def test_sign_in_pane_and_bad_requests_are_refused(events, monkeypatch) -> None:
    monkeypatch.setattr(login_panes, "is_login_pane", lambda pane_id: pane_id == "pane-1")

    assert (await _record("prompt", "secret"))["error"] == "login-pane"
    assert (await _page())["error"] == "login-pane"
    assert (await _record("prompt", "   ", pane_id="pane-9"))["error"] == "bad-request"
    assert (await _record("other", "x", pane_id="pane-9"))["error"] == "bad-request"


def test_old_turns_age_out(tmp_path: Path) -> None:
    store = RichRecords(Database(tmp_path / "navide.db"))
    store.add_prompt("k", "old", "t0", now_ms=1_000)
    store.add_prompt("k", "new", "t1", now_ms=5_000)

    assert store.purge_before(2_000, 10) == 1
    assert [t["prompt"] for t in store.page("k", None, 10, 100)["turns"]] == ["new"]


async def test_a_full_reply_comes_in_segments(events, monkeypatch) -> None:
    monkeypatch.setattr(app, "_HISTORY_FULL_SEGMENT_MAX", 4)
    await _record("prompt", "dump it")
    await _record("reply", "abcdefghij")
    (turn,) = (await _page())["turns"]

    parts = [await _page(full=True, index=turn["index"], offset=at) for at in (0, 4, 8)]

    assert [(p["reply"], p["offset"], p["total"]) for p in parts] == [("abcd", 0, 10), ("efgh", 4, 10), ("ij", 8, 10)]
    assert "total" not in await _page(full=True, index=turn["index"])


async def test_secret_shaped_text_is_masked_before_it_is_kept(events) -> None:
    key = "sk-" + "a1B2c3D4e5F6g7H8"  # built at runtime: no literal secret in the repo
    await _record("prompt", "use this")
    await _record("reply", f"export API_KEY={key}\nDone")

    (turn,) = (await _page())["turns"]

    assert key not in turn["reply"] and "<redacted>" in turn["reply"]
    assert key not in str([e for e in events if "type" in e])
