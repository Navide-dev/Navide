"""Who may make or end a share link from an agent (0.2.58, fix/share-permissions-0258).

share_create goes through the change gate: with the user's instruction it
runs at once, without one the user is asked on a card first, and the agent
gets the link once they agree.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, change_gate, change_gate_text, user_commands
from agent_team_backend.mcp_server import change_tools
from agent_team_backend.mcp_server import server as mcp

from .test_share_links import _plan
from .test_share_mcp_tools import connected, home, ring  # noqa: F401 - fixtures

PANE = "p-1"


@pytest.fixture
def gate(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from agent_team_backend.db import Database

    db = Database(tmp_path / "audit.db")
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    agent_messaging._reset_for_test()
    agent_messaging.register(PANE, "release", str(home / "work"), agent_key="claude")
    seen: dict[str, list[Any]] = {"announced": [], "broadcast": []}

    async def announce(req: dict) -> None:
        seen["announced"].append(req)

    async def broadcast(event: dict) -> None:
        seen["broadcast"].append(event)

    monkeypatch.setattr(change_gate, "announce_request", announce)
    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(mcp, "_resolve_caller", lambda ctx: mcp._Caller(kind="pane", pane_id=PANE))
    yield seen
    change_gate._set_audit_for_test(None)
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    agent_messaging._reset_for_test()


def _receipt() -> str:
    return user_commands.issue(PANE, "local", "share the roadmap")


def _made(fake: Any) -> list[str]:
    return [verb for verb, _ in fake.calls if verb in ("create", "commit")]


# ── 1. share_create asks the user unless they asked for it ─────────────────


async def test_create_without_an_instruction_asks_and_makes_nothing(ring, home, connected, gate) -> None:
    path = _plan(home, "<p/>")
    out = await mcp.share_create(path=str(path), ctx=None)

    assert out["ok"] is True and out["status"] == "pending_confirmation" and out["request_id"]
    assert "url" not in out and _made(connected) == [] and gate["broadcast"] == []
    [card] = gate["announced"]
    assert card["kind"] == "share.create" and card["requester"]["pane_name"] == "release"
    [item] = card["items"]
    assert item["label"] == "Secret Roadmap"
    assert item["detail"]["location"] == str(path.resolve())
    assert item["detail"]["share_days"] == 7 and item["detail"]["share_no_login"] is True


async def test_the_card_names_the_pane_the_document_its_path_the_days_and_the_sign_in(
        ring, home, connected, gate) -> None:
    path = _plan(home, "<p/>")
    await mcp.share_create(path=str(path), ctx=None, ttl_days=3, require_login=True)
    [card] = gate["announced"]
    text = change_gate_text.card_text(card, "zh-TW").split("\n")
    assert text[0] == "release 想用分享連結公開文件，要執行嗎？"
    assert "• Secret Roadmap" in text
    assert f"  位置：{path.resolve()}" in text
    assert "  有效期限：3 天" in text and "  開啟的人要先登入" in text
    en = change_gate_text.card_text(card, "en")
    assert "Opens for: 3 days" in en and "Viewers must sign in to open it" in en
    # Every App language words it.
    for lang in change_gate_text.LOCALES:
        assert "release" in change_gate_text.card_text(card, lang)


async def test_once_the_user_agrees_the_agent_gets_the_whole_link(ring, home, connected, gate) -> None:
    out = await mcp.share_create(path=str(_plan(home, "<p/>")), ctx=None)
    decided = await change_gate.decide(out["request_id"], True)
    assert decided["status"] == "completed"
    status = await change_tools.change_request_status(out["request_id"], ctx=None)
    [result] = status["result"]
    assert status["status"] == "completed" and result["ok"] is True
    assert result["url"].startswith("https://share.navide.dev/s/") and "#k=" in result["url"]
    assert _made(connected) == ["create", "commit"]
    # The audit keeps the link id, never the link.
    [row] = change_gate.audit().recent()
    assert row["kind"] == "share.create" and "#k=" not in repr(row)


async def test_turned_down_nothing_is_made(ring, home, connected, gate) -> None:
    out = await mcp.share_create(path=str(_plan(home, "<p/>")), ctx=None)
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected"
    assert _made(connected) == [] and gate["broadcast"] == []


async def test_with_the_users_instruction_it_runs_at_once(ring, home, connected, gate) -> None:
    out = await mcp.share_create(path=str(_plan(home, "<p/>")), ctx=None, user_instruction=_receipt())
    assert out["ok"] is True and out["status"] == "executed"
    assert out["url"].startswith("https://share.navide.dev/s/") and out["linkId"]
    assert gate["announced"] == []


async def test_a_file_changed_after_the_card_is_not_published(ring, home, connected, gate) -> None:
    path = _plan(home, "<p>what the user read</p>")
    out = await mcp.share_create(path=str(path), ctx=None)
    _plan(home, "<p>something else</p>")
    decided = await change_gate.decide(out["request_id"], True)
    [result] = decided["results"]
    assert result["ok"] is False and result["reason"] == "changed"
    assert [verb for verb, _ in connected.calls if verb == "commit"] == []


async def test_a_refused_file_is_refused_before_any_card(ring, home, connected, gate) -> None:
    key_file = home / ".ssh" / "id_ed25519"
    key_file.parent.mkdir()
    key_file.write_text("x")
    out = await mcp.share_create(path=str(key_file), ctx=None)
    assert out["ok"] is False and out["reason"] == "denied_name" and gate["announced"] == []


# ── 2. share_revoke: the same rule, one link per instruction ───────────────


async def _make(home: Path, name: str) -> str:
    out = await mcp.share_create(path=str(_plan(home, "<p/>", name=name)), ctx=None, user_instruction=_receipt())
    assert out["status"] == "executed", out
    return out["linkId"]


def _revoked(fake: Any) -> list[str]:
    return [payload["linkId"] for verb, payload in fake.calls if verb == "revoke"]


async def test_revoke_without_an_instruction_asks(ring, home, connected, gate) -> None:
    mcp._share_revoked_on.clear()
    link_id = await _make(home, "Roadmap")
    out = await mcp.share_revoke(link_id=link_id, ctx=None)
    assert out["status"] == "pending_confirmation" and _revoked(connected) == []
    card = gate["announced"][-1]
    assert card["kind"] == "share.revoke" and card["items"][0]["label"] == "Roadmap"
    assert change_gate_text.card_text(card, "zh-TW").split("\n")[0] == "release 想撤銷分享連結，要執行嗎？"
    await change_gate.decide(out["request_id"], True)
    assert _revoked(connected) == [link_id]


async def test_revoke_with_an_instruction_runs_at_once(ring, home, connected, gate) -> None:
    mcp._share_revoked_on.clear()
    link_id = await _make(home, "Roadmap")
    out = await mcp.share_revoke(link_id=link_id, ctx=None, user_instruction=_receipt())
    assert out["ok"] is True and out["status"] == "executed" and _revoked(connected) == [link_id]


async def test_one_instruction_revokes_one_link_and_asks_for_the_next(ring, home, connected, gate) -> None:
    """Revoking them one by one does not go round what revoking all asks."""
    mcp._share_revoked_on.clear()
    first, second = await _make(home, "Roadmap A"), await _make(home, "Roadmap B")
    told = _receipt()
    assert (await mcp.share_revoke(link_id=first, ctx=None, user_instruction=told))["status"] == "executed"
    out = await mcp.share_revoke(link_id=second, ctx=None, user_instruction=told)
    assert out["status"] == "pending_confirmation" and "already revoked" in out["reason"]
    # Passing it on to another pane is the same instruction.
    agent_messaging.register("p-2", "helper", str(home / "work"), agent_key="claude")
    relayed = user_commands.relay(told, PANE, "p-2")
    assert isinstance(relayed, user_commands.Receipt) and relayed.root_id == user_commands.verify(told, PANE).root_id
    assert _revoked(connected) == [first]


async def test_one_kept_back_for_later_words_revoked_nothing(ring, home, connected, gate) -> None:
    """The user said more, which the agent has not read: asked, and not counted as a link revoked on that instruction."""
    mcp._share_revoked_on.clear()
    link_id = await _make(home, "Roadmap")
    chat = {"channel": "telegram", "account": "default", "chat_id": "42", "sender_id": "7"}
    told = user_commands.issue(PANE, "telegram", "revoke it", chat)
    later = user_commands.issue(PANE, "telegram", "nice weather", chat)
    user_commands.forget_local(PANE, keep=later, msg_key="k-later")
    out = await mcp.share_revoke(link_id=link_id, ctx=None, user_instruction=told)
    assert out["status"] == "pending_confirmation" and "said more" in out["reason"] and _revoked(connected) == []
    user_commands.settled("k-later", True, read=True)
    out = await mcp.share_revoke(link_id=link_id, ctx=None, user_instruction=told)
    assert out["status"] == "executed" and _revoked(connected) == [link_id]


async def test_revoke_of_a_link_not_of_this_account_is_refused(ring, home, connected, gate) -> None:
    out = await mcp.share_revoke(link_id="zz" * 16, ctx=None, user_instruction=_receipt())
    assert out["ok"] is False and out["error_code"] == "NOT_FOUND" and gate["announced"] == []


# ── 3. a document outside the pane's own workspace is asked on the card ─────


def _elsewhere(home: Path) -> Path:
    path = home / "other" / ".agent-team" / "plans" / "theirs_abc123.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('<html><script id="plan-meta" type="application/json">{"name": "Their plan"}</script></html>\n')
    return path


async def test_a_document_in_another_workspace_is_asked_even_with_an_instruction(ring, home, connected, gate) -> None:
    path = _elsewhere(home)
    out = await mcp.share_create(path=str(path), ctx=None, user_instruction=_receipt())
    assert out["status"] == "pending_confirmation" and "outside" in out["reason"]
    assert _made(connected) == []
    [card] = gate["announced"]
    [item] = card["items"]
    assert item["workspace"] == str((home / "other").resolve()) and item["detail"]["share_outside"] == "other"
    lines = change_gate_text.card_text(card, "zh-TW").split("\n")
    # Marked first, right under the document's name.
    assert lines[lines.index("• Their plan") + 1] == "  這是另一個專案：other"
    assert "  This is another project: other" in change_gate_text.card_text(card, "en").split("\n")
    await change_gate.decide(out["request_id"], True)
    assert _made(connected) == ["create", "commit"]


async def test_a_document_in_the_panes_own_workspace_says_nothing_of_it(ring, home, connected, gate) -> None:
    await mcp.share_create(path=str(_plan(home, "<p/>")), ctx=None)
    [card] = gate["announced"]
    assert "share_outside" not in card["items"][0]["detail"] and "workspace" not in card["items"][0]


async def test_a_sibling_folder_with_the_same_prefix_is_not_the_workspace(ring, home, connected, gate) -> None:
    path = home / "work-copy" / ".agent-team" / "plans" / "copy_abc123.html"
    path.parent.mkdir(parents=True)
    path.write_text("<html></html>\n")
    out = await mcp.share_create(path=str(path), ctx=None, user_instruction=_receipt())
    assert out["status"] == "pending_confirmation"


async def test_the_other_project_is_named_as_navide_names_it(ring, home, connected, gate, monkeypatch) -> None:
    from types import SimpleNamespace

    named = {str((home / "other").resolve()): SimpleNamespace(display_name="官網")}
    monkeypatch.setattr(app.project_store, "peek", lambda path: named.get(path))
    await mcp.share_create(path=str(_elsewhere(home)), ctx=None)
    [card] = gate["announced"]
    assert "  這是另一個專案：官網" in change_gate_text.card_text(card, "zh-TW").split("\n")
