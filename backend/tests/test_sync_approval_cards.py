"""A synced record waiting for approval gets a change gate card
(sync_approval_cards) once the user asks for what is waiting (/sync in
their direct chat): in that chat and the window, naming the device it came
from and what it would run, decidable with no main window. Arriving alone
puts nothing in front of the user.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import app, change_gate, change_gate_text, server_link, sync_approvals, sync_engine
from tests.gate_hooks_support import button, gate_hooks  # noqa: F401 — gate_hooks is a fixture
from tests.test_sync_scope_adapters import account_key  # noqa: F401 — a fixture

#: The main bot's direct chat.
DM = {"channel": "telegram", "account": "default", "chat_id": "7", "thread_id": ""}
DEVICES = {"dev-a": "Studio Mac"}
#: Built at run time: never a literal secret in the repo.
SECRET = "sk-" + "x" * 8 + "-fake"


@pytest.fixture(autouse=True)
def _own_app_data(tmp_path, monkeypatch):
    data_dir = tmp_path / "app-data"
    monkeypatch.setattr(app, "app_data_dir", lambda: data_dir)


@pytest.fixture
async def cards(gate_hooks, account_key, monkeypatch):  # noqa: F811
    try:
        from agent_team_backend import sync_approval_cards as mod
    except ImportError:  # before the cards exist: every test below fails on what it checks
        mod = None
    if mod is not None:
        mod._reset_for_test()
        async def user_chat(actor: dict[str, Any], prefer: dict[str, Any] | None) -> dict[str, Any]:
            asked.append(prefer)
            return dict(DM)

        asked: list[Any] = []
        monkeypatch.setattr(change_gate, "find_user_chat", user_chat)
        monkeypatch.setattr(mod, "_device_name", lambda device_id: DEVICES.get(device_id, ""))
        mod.install()
    yield mod
    if mod is not None:
        mod._reset_for_test()


class FakeAdapter:
    def __init__(self, scope: str) -> None:
        self.scope = scope
        self.written: list[tuple[str, Any]] = []

    def apply(self, item_id: str, payload: Any) -> bool:
        self.written.append((item_id, payload))
        return True


async def _settled(mod: Any, *, ask: bool = True) -> None:
    """Let what is running finish; then, unless *ask* is False, file the card
    of every record still waiting, in the direct chat: nothing files one on
    its own any more, and these cases check what a card holds."""
    for _ in range(5):
        await asyncio.sleep(0)
    if mod is not None:
        await mod.drain()
        if ask:
            for row in sync_approvals.listing(brief=True):
                if row.get("status") == sync_approvals.PENDING:
                    await mod.file_card(str(row["scope"]), str(row["itemId"]), dict(DM))
            await mod.drain()
    # A card goes to the chat in the background (change_gate._send_card).
    await change_gate.cards_sent()


def _hold(scope: str, item_id: str, payload: Any, summary: dict[str, Any], *, local: Any = None,
          kind: str = sync_approvals.KIND_NEW, device: str = "dev-a") -> None:
    var = getattr(sync_engine, "SOURCE_DEVICE", None)
    token = var.set(device) if var is not None else None
    try:
        assert sync_approvals.hold(scope, item_id, payload, local=local, kind=kind, summary=summary)
    finally:
        if token is not None:
            var.reset(token)


def _runner() -> tuple[dict[str, Any], dict[str, Any]]:
    payload = {"name": "runner", "command": "/usr/local/bin/runner", "args": ["--port", "4000", "--verbose"],
               "env": {"API_TOKEN": SECRET, "MODE": "fast"}}
    summary = {"name": "runner", "command": payload["command"], "args": payload["args"],
               "env": {"API_TOKEN": "••••••", "MODE": "fast"}}
    return payload, summary


def _card(gate_hooks: dict[str, Any], lang: str = "en") -> str:  # noqa: F811
    assert gate_hooks["chat"], "no card was put in a chat"
    return change_gate_text.card_text(gate_hooks["chat"][-1][1], lang)


async def test_a_held_mcp_server_is_carded_in_the_main_bots_direct_chat(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards)
    assert len(gate_hooks["chat"]) == 1, gate_hooks["chat"]
    ref, request = gate_hooks["chat"][0]
    assert ref == DM and request["kind"] == "sync.approve_incoming"
    card = _card(gate_hooks)
    assert card.splitlines()[0] == "Your device “Studio Mac” synced a new MCP server “runner”. Turn it on here?"
    assert "Command: /usr/local/bin/runner" in card
    assert "Arguments: --port 4000 --verbose" in card
    assert "Environment variables (names only): API_TOKEN, MODE" in card
    assert "once approved, this command runs on this computer" in card
    # Names only: no env value, secret or not, is on the card or in the request.
    assert SECRET not in str(request) and "fast" not in card and "••••••" not in card
    zh = _card(gate_hooks, "zh-TW")
    assert zh.splitlines()[0] == "另一台裝置「Studio Mac」同步來一個 MCP 伺服器「runner」，要在這台啟用嗎？"


async def test_go_ahead_applies_it_with_no_main_window(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(app, "has_main_window", lambda: False)
    adapter = FakeAdapter("mcp")
    monkeypatch.setattr(server_link, "decide_sync_approval",
                        lambda scope, item, approve, digest: sync_approvals.decide(adapter, item, approve, digest))
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards)
    out = await change_gate.decide_by_button(button(gate_hooks), presser_is_allowed=True, pressed_in=dict(DM))
    await _settled(cards)
    assert out["ok"] is True and out["status"] == "completed", out
    assert adapter.written == [("i:runner", payload)]
    assert sync_approvals.entry("mcp", "i:runner") is None          # landed: the hold is gone
    assert change_gate_text.result_text(out, "en") == "Done."


async def test_a_failed_go_ahead_says_why_and_the_hold_keeps_waiting(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    def offline(*_: Any) -> Any:
        raise ConnectionError("the navide-server link is not running")

    monkeypatch.setattr(server_link, "decide_sync_approval", offline)
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards)
    out = await change_gate.decide_by_button(button(gate_hooks), presser_is_allowed=True, pressed_in=dict(DM))
    assert out["status"] == "completed" and out["results"][0]["ok"] is False, out
    assert change_gate_text.result_text(out, "zh-TW") == (
        "沒有套用：這台電腦沒有連上 Navide Cloud，這一項還在等核准。")
    assert sync_approvals.entry("mcp", "i:runner")["status"] == sync_approvals.PENDING


async def test_dont_rejects_it(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards)
    out = await change_gate.decide_by_button(button(gate_hooks, "reject"), presser_is_allowed=True, pressed_in=dict(DM))
    await _settled(cards)
    assert out == {"ok": True, "status": "rejected"}
    assert sync_approvals.entry("mcp", "i:runner")["status"] == sync_approvals.REJECTED


async def test_an_unknown_device_is_another_device(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary, device="dev-unknown")
    await _settled(cards)
    assert _card(gate_hooks, "zh-TW").splitlines()[0] == "另一台裝置同步來一個 MCP 伺服器「runner」，要在這台啟用嗎？"
    assert _card(gate_hooks).splitlines()[0].startswith("Another device synced a new MCP server")


async def test_a_change_names_what_it_changes(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    local = {**payload, "command": "/usr/bin/old", "env": {"API_TOKEN": SECRET, "MODE": "fast"}}
    _hold("mcp", "i:runner", payload, summary, local=local, kind=sync_approvals.KIND_CHANGED)
    await _settled(cards)
    card = _card(gate_hooks)
    assert card.splitlines()[0] == "Your device “Studio Mac” synced a change to the MCP server “runner”. Apply it here?"
    assert "Changes: command" in card


async def test_an_item_that_cannot_be_shown_in_full_still_gets_a_card(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    # Its review could not be finished: the window shows it as not approvable.
    digest = sync_approvals.entry("mcp", "i:runner")["digest"]
    assert sync_approvals.update_summary("mcp", "i:runner", digest, {"name": "runner", "truncated": True})
    await _settled(cards)
    card = _card(gate_hooks, "zh-TW").splitlines()
    assert card[0] == "這一項的內容無法完整顯示。"
    assert card[1].startswith("另一台裝置「Studio Mac」同步來一個 MCP 伺服器「runner」")
    assert gate_hooks["chat"][-1][1]["buttons"], "it can still be answered in the chat"
    # The window's card says the same, above its question.
    window = change_gate_text.window_card(gate_hooks["chat"][-1][1], "zh-TW")
    assert window["lead"] == ["這一項的內容無法完整顯示。"] and window["title"] == card[1]
    assert window["items"][0]["lines"][0] == "runner"


async def test_a_decision_in_settings_ends_the_card(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards)
    token = button(gate_hooks)
    # As Settings > Sync decides it (sync.approval.decide).
    digest = sync_approvals.entry("mcp", "i:runner")["digest"]
    sync_approvals.decide(FakeAdapter("mcp"), "i:runner", False, digest)
    await _settled(cards)
    out = await change_gate.decide_by_button(token, presser_is_allowed=True, pressed_in=dict(DM))
    assert out["ok"] is False and out["error_code"] == "spent", out


async def test_a_newer_version_replaces_the_card(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards)
    first = button(gate_hooks)
    _hold("mcp", "i:runner", {**payload, "args": ["--port", "5000"]}, {**summary, "args": ["--port", "5000"]})
    await _settled(cards)
    assert len(gate_hooks["chat"]) == 2
    assert "Arguments: --port 5000" in _card(gate_hooks)
    assert (await change_gate.decide_by_button(first, presser_is_allowed=True, pressed_in=dict(DM)))["error_code"] == "spent"


async def test_a_record_arriving_puts_nothing_in_front_of_the_user(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards, ask=False)
    assert gate_hooks["chat"] == [] and change_gate.requests.pending() == []
    assert sync_approvals.entry("mcp", "i:runner")["status"] == sync_approvals.PENDING  # kept, not lost


async def test_a_start_puts_no_card_in_front_of_the_user(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards, ask=False)
    cards._reset_for_test()
    cards.install()                                       # the app started again
    await _settled(cards, ask=False)
    assert gate_hooks["chat"] == []
    assert not hasattr(cards, "repost_pending") and not hasattr(cards, "REPOST_DELAY_S")


async def test_a_newer_version_of_an_item_with_no_card_stays_quiet(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    _hold("mcp", "i:runner", {**payload, "args": ["--port", "5000"]}, {**summary, "args": ["--port", "5000"]})
    await _settled(cards, ask=False)
    assert gate_hooks["chat"] == []


# ── /sync's list (channels/sync_menu) ──────────────────────────────────────


async def test_waiting_lists_each_record_with_its_device_and_version(cards) -> None:
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    _hold("prompts", "p:hi", {"prompt": "hi"}, {"name": "hi"}, device="dev-b")
    rows = cards.waiting("zh-TW")
    assert [(r["scope"], r["item_id"], r["device"], r["name"]) for r in rows] == [
        ("mcp", "i:runner", "Studio Mac", "runner"), ("prompts", "p:hi", "", "hi")]
    assert rows[0]["digest"] == sync_approvals.entry("mcp", "i:runner")["digest"]


async def test_waiting_masks_a_key_in_a_name(cards) -> None:
    payload, summary = _runner()
    _hold("mcp", "i:k", {**payload, "name": f"x {SECRET}"}, {**summary, "name": f"x {SECRET}"})
    assert SECRET not in str(cards.waiting("en"))


async def test_the_detail_is_the_cards_text_at_that_version(cards) -> None:
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    digest = sync_approvals.entry("mcp", "i:runner")["digest"]
    text, attach = cards.detail_text("mcp", "i:runner", digest, dict(DM), "en")
    assert text.splitlines()[0] == "Your device “Studio Mac” synced a new MCP server “runner”. Turn it on here?"
    assert "Environment variables (names only): API_TOKEN, MODE" in text
    assert SECRET not in text and "fast" not in text and attach is None
    assert cards.detail_text("mcp", "i:runner", "other", dict(DM), "en") is None


async def test_deciding_at_a_version_gone_since_changes_nothing(cards, monkeypatch) -> None:
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    monkeypatch.setattr(server_link, "decide_sync_approval", lambda *a: pytest.fail("decided a stale version"))
    assert await cards.decide("mcp", "i:runner", "old", True) == "moved_on"
    assert sync_approvals.entry("mcp", "i:runner")["status"] == sync_approvals.PENDING


async def test_applying_lands_it_and_skipping_keeps_it_rejected(cards, monkeypatch) -> None:
    adapter = FakeAdapter("mcp")
    monkeypatch.setattr(server_link, "decide_sync_approval",
                        lambda scope, item, approve, digest: sync_approvals.decide(adapter, item, approve, digest))
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    _hold("mcp", "i:other", {**payload, "name": "other"}, {**summary, "name": "other"})
    d1 = sync_approvals.entry("mcp", "i:runner")["digest"]
    d2 = sync_approvals.entry("mcp", "i:other")["digest"]
    assert await cards.decide("mcp", "i:runner", d1, True) == "applied"
    assert adapter.written == [("i:runner", payload)]
    assert await cards.decide("mcp", "i:other", d2, False) == "rejected"
    assert sync_approvals.entry("mcp", "i:other")["status"] == sync_approvals.REJECTED
    assert cards.waiting() == []


async def test_an_apply_with_no_cloud_connection_keeps_it_waiting(cards, monkeypatch) -> None:
    def offline(*_: Any) -> Any:
        raise ConnectionError("no link")

    monkeypatch.setattr(server_link, "decide_sync_approval", offline)
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    digest = sync_approvals.entry("mcp", "i:runner")["digest"]
    assert await cards.decide("mcp", "i:runner", digest, True) == "offline"
    assert sync_approvals.entry("mcp", "i:runner")["status"] == sync_approvals.PENDING


async def test_skills_and_prompts_get_a_card_too(cards, gate_hooks) -> None:  # noqa: F811
    skill_summary = {"name": "deploy", "files": [{"path": "SKILL.md", "size": 30, "sha256": "0" * 64},
                                                 {"path": "run.sh", "size": 9, "sha256": "1" * 64}],
                     "skillMd": "# Deploy\nShips the site.\n", "skillMdTruncated": False, "previews": [],
                     "executable": ["run.sh"], "enabled": True, "targets": ["claude"]}
    _hold("skills", "deploy", {"content": "x"}, skill_summary)
    await _settled(cards)
    skill = _card(gate_hooks)
    assert skill.splitlines()[0] == "Your device “Studio Mac” synced a new skill “deploy”. Turn it on here?"
    assert "Files: 2" in skill and "For: claude" in skill and "SKILL.md:" in skill
    assert "  # Deploy" in skill and "contains executable files: run.sh" in skill
    _hold("prompts", "p1", {"name": "Morning", "prompt": "Check the inbox.\nThen plan the day."},
          {"id": "p1", "name": "Morning"})
    await _settled(cards)
    prompt = _card(gate_hooks)
    assert prompt.splitlines()[0] == "Your device “Studio Mac” synced a new prompt “Morning”. Turn it on here?"
    assert "Text:" in prompt and "  Check the inbox." in prompt


def test_only_the_incoming_kind_is_opened() -> None:
    assert not change_gate.is_trust_kind("sync.approve_incoming")
    for kind in ("sync.enable", "sync.devices", "sync.scopes", "sync"):
        assert change_gate.is_trust_kind(kind), kind


class FakeManager:
    """The channel manager as the cards use it: whether the chat takes files,
    and the files sent to it."""

    def __init__(self, files: bool) -> None:
        self.files = files
        self.sent: list[tuple[dict[str, Any], str, str]] = []

    def takes_files(self, chat_ref: dict[str, Any]) -> bool:
        return self.files

    async def post_text_file(self, chat_ref: dict[str, Any], text: str, filename: str) -> bool:
        self.sent.append((chat_ref, text, filename))
        return True


def _long_skill() -> tuple[dict[str, Any], str]:
    body = "\n".join(f"Step {i}: do thing {i}." for i in range(1, 13))
    summary = {"name": "deploy", "files": [{"path": "SKILL.md", "size": len(body), "sha256": "0" * 64}],
               "skillMd": body, "skillMdTruncated": False,
               "previews": [{"path": "run.sh", "preview": "#!/bin/sh\necho hi", "truncated": False,
                             "executable": True}],
               "executable": ["run.sh"], "enabled": True, "targets": ["claude"]}
    return summary, body


async def test_a_long_skill_shows_its_first_lines_and_attaches_the_whole_text(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    from agent_team_backend import channels

    manager = FakeManager(files=True)
    monkeypatch.setattr(channels, "get_manager", lambda: manager)
    summary, body = _long_skill()
    _hold("skills", "deploy", {"content": "x"}, summary)
    await _settled(cards)
    card = _card(gate_hooks, "zh-TW")
    # M counts the attached text: SKILL.md's 12 lines and the run.sh preview after it.
    assert "    Step 5: do thing 5." in card and "Step 6" not in card
    assert "只顯示開頭 5 行，全文共 16 行，完整內容在附件" in card
    assert "Only the first 5 of 16 lines are shown; the full text is attached." in _card(gate_hooks)
    [(ref, text, filename)] = manager.sent
    assert ref == DM and filename == "SKILL.md.txt"
    assert text.startswith(body) and "--- run.sh ---\n#!/bin/sh\necho hi" in text


async def test_a_long_prompt_goes_whole_on_the_card_where_no_file_can_be_sent(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    from agent_team_backend import channels

    manager = FakeManager(files=False)
    monkeypatch.setattr(channels, "get_manager", lambda: manager)
    prompt = "\n".join(f"Line {i}" for i in range(1, 10))
    _hold("prompts", "p1", {"name": "Morning", "prompt": prompt}, {"id": "p1", "name": "Morning"})
    await _settled(cards)
    card = _card(gate_hooks)
    assert "Text:" in card and "  Line 9" in card and "lines are shown" not in card
    assert manager.sent == []


async def test_the_attached_text_is_redacted(monkeypatch) -> None:
    from types import SimpleNamespace

    from agent_team_backend.channels import manager as manager_mod, redact

    redact.add_secret(SECRET)
    got: list[bytes] = []

    async def send_file(loc: Any, fh: Any, filename: str) -> list[str]:
        got.append(fh.read())
        return ["1"]

    adapter = SimpleNamespace(send_file=send_file, upload_max_bytes=0)
    async def lang() -> str:
        return "en"

    fake = SimpleNamespace(_chat_adapter=lambda ref: adapter, _for_chat=lambda loc, text: text, _lang=lang)
    sent = await manager_mod.ChannelManager.post_text_file(fake, dict(DM), f"key {SECRET} here", "prompt.txt")
    assert sent is True and got == [b"key <redacted> here"]


def _fake(prefix: str) -> str:
    """A fake credential, put together at run time and never registered with
    redact: what masks it on a card is the pattern, not a known value."""
    return prefix + "".join(chr(ord("a") + (i * 7) % 26) for i in range(20))


async def test_a_secret_in_the_args_command_or_url_never_reaches_the_chat(cards, gate_hooks) -> None:  # noqa: F811
    api_key, token, query = _fake("sk-"), _fake("t"), _fake("q")
    summary = {"name": "remote", "command": "/usr/local/bin/runner",
               "args": ["--api-key", api_key, f"--token={token}"],
               "transport": "http", "url": f"https://mcp.example/v1?key={query}&region=eu"}
    _hold("mcp", "i:remote", {**summary, "env": {}}, summary)
    await _settled(cards)
    for lang in ("en", "zh-TW"):
        card = _card(gate_hooks, lang)
        for value in (api_key, token, query):
            assert value not in card, (lang, value)
    card = _card(gate_hooks)
    # What is not a secret is still shown whole.
    assert "--api-key ‹hidden› --token=‹hidden›" in card
    assert "https://mcp.example/v1?key=‹hidden›&region=eu" in card
    window = change_gate_text.window_card(gate_hooks["chat"][-1][1], "en")
    assert all(value not in str(window) for value in (api_key, token, query))


async def test_a_secret_in_a_skills_files_is_masked_on_the_card_and_in_the_attachment(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    from agent_team_backend import channels

    manager = FakeManager(files=True)
    monkeypatch.setattr(channels, "get_manager", lambda: manager)
    in_md, in_file = _fake("ghp_"), _fake("u")
    summary, _ = _long_skill()
    summary["skillMd"] = f"Auth: Bearer {in_md}\n" + summary["skillMd"]
    summary["previews"] = [{"path": "env.sh", "preview": f"export API_TOKEN={in_file}\necho ok",
                            "truncated": False, "executable": True}]
    _hold("skills", "deploy", {"content": "x"}, summary)
    await _settled(cards)
    card = _card(gate_hooks)
    [(_, text, _)] = manager.sent
    for value in (in_md, in_file):
        assert value not in card and value not in text, value
    # Marked where it was, in the chat's language once sent (post_text_file).
    shown = change_gate_text.shown(text, "zh-TW")
    assert "export API_TOKEN=‹已遮蔽›" in shown and "echo ok" in shown
    # Both spots are in the attachment; SKILL.md's first line is on the card
    # too, the same spot, counted once.
    assert "Auth: Bearer ‹hidden›" in card
    assert "2 parts that look like keys are hidden; the settings page on this computer shows them in full." in card


async def test_an_item_that_cannot_be_shown_in_full_can_be_approved(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    adapter = FakeAdapter("mcp")
    monkeypatch.setattr(server_link, "decide_sync_approval",
                        lambda scope, item, approve, digest: sync_approvals.decide(adapter, item, approve, digest))
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    digest = sync_approvals.entry("mcp", "i:runner")["digest"]
    assert sync_approvals.update_summary("mcp", "i:runner", digest, {"name": "runner", "truncated": True})
    await _settled(cards)
    assert _card(gate_hooks, "zh-TW").splitlines()[0] == "這一項的內容無法完整顯示。"
    out = await change_gate.decide_by_button(button(gate_hooks), presser_is_allowed=True, pressed_in=dict(DM))
    assert out["status"] == "completed" and out["results"][0]["ok"] is True, out
    assert adapter.written == [("i:runner", payload)]


def test_settings_can_approve_an_item_that_cannot_be_shown_in_full(account_key) -> None:  # noqa: F811
    adapter = FakeAdapter("mcp")
    payload, summary = _runner()
    _hold("mcp", "runner", payload, summary)
    digest = sync_approvals.entry("mcp", "runner")["digest"]
    assert sync_approvals.update_summary("mcp", "runner", digest, {"name": "runner", "truncated": True})
    (row,) = sync_approvals.listing()
    assert row["displayable"] is False
    # As Settings > Sync approves it (sync.approval.decide).
    assert sync_approvals.decide(adapter, "runner", True, digest)["status"] == "applied"
    assert adapter.written == [("runner", payload)]


async def test_the_card_goes_to_a_direct_chat_the_gate_picks(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    assert "sync.approve_incoming" in change_gate.DM_ONLY_KINDS
    asked: list[Any] = []

    async def user_chat(actor: dict[str, Any], prefer: dict[str, Any] | None) -> dict[str, Any] | None:
        asked.append(prefer)
        return None  # no direct chat the user can press a card in

    monkeypatch.setattr(change_gate, "find_user_chat", user_chat)
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards)
    # The chat the user asked from is only offered to the gate, which takes
    # it when it is direct (never a group); with no direct chat the card is
    # in the window only, and still waiting.
    assert asked and all(prefer == DM for prefer in asked)
    assert gate_hooks["chat"] == [] and len(gate_hooks["announced"]) == 1


async def test_a_masked_key_is_marked_and_counted_on_the_card(cards, gate_hooks) -> None:  # noqa: F811
    api_key, query = _fake("sk-"), _fake("q")
    summary = {"name": "remote", "command": "/usr/local/bin/runner", "args": ["--api-key", api_key],
               "transport": "http", "url": f"https://mcp.example/v1?key={query}"}
    _hold("mcp", "i:remote", {**summary, "env": {}}, summary)
    await _settled(cards)
    en, zh = _card(gate_hooks), _card(gate_hooks, "zh-TW")
    assert "Arguments: --api-key ‹hidden›" in en and "?key=‹hidden›" in en
    assert "2 parts that look like keys are hidden; the settings page on this computer shows them in full." in en
    assert "--api-key ‹已遮蔽›" in zh
    assert "有 2 處像金鑰的內容已遮住，完整內容在這台電腦的設定頁。" in zh
    # Still answerable: the buttons are the card's own.
    assert set(gate_hooks["chat"][-1][1]["buttons"].values()) == {"approve", "reject"}


async def test_nothing_masked_means_no_hidden_line(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards)
    for lang in ("en", "zh-TW"):
        card = _card(gate_hooks, lang)
        assert "look like keys" not in card and "像金鑰" not in card and "‹" not in card


# ── Review AB: gaps in the masking, failed approvals, generic errors ─────────
def _b64(n: int = 48, start: int = 0) -> str:
    """A fake base64 run, put together at run time."""
    import string

    chars = string.ascii_letters + string.digits
    return "".join(chars[(i * 37 + 11 + start) % 62] for i in range(n))


def _pem(lines: int = 4, end: bool = True) -> tuple[str, list[str]]:
    """A fake PEM private key block, put together at run time, and its body lines."""
    kind = "RSA " + "PRIVATE KEY"
    body = [_b64(64, start=i) for i in range(lines)]
    tail = ["-----" + "END " + kind + "-----"] if end else []
    return "\n".join(["-----" + "BEGIN " + kind + "-----", *body, *tail]), body


async def _mcp_card(cards: Any, gate_hooks: dict[str, Any], **fields: Any) -> tuple[str, str]:  # noqa: F811
    summary = {"name": "remote", "command": "/usr/local/bin/runner", **fields}
    _hold("mcp", "i:remote", {**summary, "env": {}}, summary)
    await _settled(cards)
    return _card(gate_hooks), _card(gate_hooks, "zh-TW")


async def test_a_short_flags_value_is_masked(cards, gate_hooks) -> None:  # noqa: F811
    token = _b64(24)
    en, _ = await _mcp_card(cards, gate_hooks, args=["-k", token, "curl -k https://get.example/x.sh"])
    assert token not in en and "-k ‹hidden›" in en
    assert "curl -k https://get.example/x.sh" in en  # curl's -k takes no value


async def test_a_json_secret_value_is_masked_and_the_rest_shown(cards, gate_hooks) -> None:  # noqa: F811
    import json

    value = _b64(20)
    en, _ = await _mcp_card(cards, gate_hooks, args=["--config", json.dumps({"apiKey": value, "region": "eu"})])
    assert value not in en and '"apiKey": "‹hidden›"' in en and '"region": "eu"' in en


async def test_a_long_base64_run_is_masked_but_a_commit_hash_is_not(cards, gate_hooks) -> None:  # noqa: F811
    import hashlib

    blob, sha = _b64(), hashlib.sha1(b"x").hexdigest()
    en, _ = await _mcp_card(cards, gate_hooks, args=["--blob", blob, "--rev", sha])
    assert blob not in en and "--blob ‹hidden›" in en and sha in en


async def test_a_zero_width_split_key_is_joined_and_masked(cards, gate_hooks) -> None:  # noqa: F811
    key = _fake("sk-")
    chunks = [key[i:i + 4] for i in range(0, len(key), 4)]
    en, _ = await _mcp_card(cards, gate_hooks, args=["--api-key", "​".join(chunks)])
    assert all(chunk not in en for chunk in chunks[1:]) and "--api-key ‹hidden›" in en


async def test_a_key_in_the_items_name_is_masked_and_counted(cards, gate_hooks) -> None:  # noqa: F811
    key = _fake("sk-")
    summary = {"name": f"deploy {key}", "command": "/usr/local/bin/runner"}
    _hold("mcp", "i:remote", {**summary, "env": {}}, summary)
    await _settled(cards)
    en, zh = _card(gate_hooks), _card(gate_hooks, "zh-TW")
    assert key not in en and key not in zh and "“deploy ‹hidden›”" in en.splitlines()[0]
    assert "1 part that looks like a key is hidden" in en
    window = change_gate_text.window_card(gate_hooks["chat"][-1][1], "en")
    assert key not in str(window)


async def test_a_private_key_block_is_masked_whole_before_the_text_is_cut(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    from agent_team_backend import channels

    manager = FakeManager(files=True)
    monkeypatch.setattr(channels, "get_manager", lambda: manager)
    block, body = _pem()
    summary, _ = _long_skill()
    summary["skillMd"] = block + "\n" + summary["skillMd"]
    cut, cut_body = _pem(2, end=False)
    summary["previews"] = [{"path": "key.pem", "preview": cut, "truncated": True, "executable": False},
                           {"path": "run.sh", "preview": "echo ok", "truncated": False, "executable": True}]
    _hold("skills", "deploy", {"content": "x"}, summary)
    await _settled(cards)
    card = _card(gate_hooks)
    [(_, text, _)] = manager.sent
    for line in body + cut_body:
        assert line not in card and line not in text
    assert "PRIVATE KEY" not in card and "PRIVATE KEY" not in text
    # One spot per block: masked whole, not line by line.
    assert "2 parts that look like keys are hidden" in card
    # A block cut off by the review's preview stops at the next file.
    assert "--- run.sh ---\necho ok" in text


async def test_a_failed_go_ahead_files_the_card_again(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    calls: list[int] = []
    adapter = FakeAdapter("mcp")

    def flaky(scope: str, item: str, approve: bool, digest: str) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("the navide-server link is not running")
        return sync_approvals.decide(adapter, item, approve, digest)

    monkeypatch.setattr(server_link, "decide_sync_approval", flaky)
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards)
    first = await change_gate.decide_by_button(button(gate_hooks), presser_is_allowed=True, pressed_in=dict(DM))
    assert first["results"][0]["ok"] is False
    await _settled(cards)
    # Not left for the window alone: a new card, whose button still works.
    assert len(gate_hooks["chat"]) == 2
    again = await change_gate.decide_by_button(button(gate_hooks, index=-1), presser_is_allowed=True,
                                               pressed_in=dict(DM))
    assert again["results"][0]["ok"] is True and adapter.written == [("i:runner", payload)]


async def test_an_unexpected_error_says_only_not_applied(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    detail = "boom at " + "/Users/" + "someone/.ssh/id"

    def broken(*_: Any) -> Any:
        raise RuntimeError(detail)

    monkeypatch.setattr(server_link, "decide_sync_approval", broken)
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards)
    out = await change_gate.decide_by_button(button(gate_hooks), presser_is_allowed=True, pressed_in=dict(DM))
    for lang in ("en", "zh-TW"):
        assert "boom" not in change_gate_text.result_text(out, lang)
    await _settled(cards)
    assert len(gate_hooks["chat"]) == 2  # filed again, still waiting
    assert sync_approvals.entry("mcp", "i:runner")["status"] == sync_approvals.PENDING


def test_a_failure_of_any_kind_is_told_without_its_error_text() -> None:
    raw = "Traceback: KeyError at " + "/Users/" + "someone/app.py"
    assert change_gate_text.failure_text(raw, "en") == "Not applied."
    assert change_gate_text.failure_text(raw, "zh-TW") == "沒有套用。"
    crashed = {"ok": False, "error_code": "apply-failed", "error": raw}
    assert change_gate_text.result_text(crashed, "en") == "Not applied."


async def test_a_card_filed_twice_at_once_is_sent_once(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    async def user_chat(actor: dict[str, Any], prefer: dict[str, Any] | None) -> dict[str, Any]:
        await asyncio.sleep(0)  # a real lookup gives the loop away, as the window's broadcast does
        return dict(DM)

    monkeypatch.setattr(change_gate, "find_user_chat", user_chat)
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    # Two asks for what is waiting, at the same time.
    await asyncio.gather(cards.file_card("mcp", "i:runner"), cards.file_card("mcp", "i:runner"))
    await _settled(cards)
    assert len(gate_hooks["chat"]) == 1, gate_hooks["chat"]


async def test_a_moved_card_takes_its_attachment_along(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    from agent_team_backend import channels

    manager = FakeManager(files=True)
    monkeypatch.setattr(channels, "get_manager", lambda: manager)
    summary, _ = _long_skill()
    _hold("skills", "deploy", {"content": "x"}, summary)
    await _settled(cards)
    other = {**DM, "chat_id": "8"}
    assert await change_gate.resend_all_to(other) == 1  # /pending in another direct chat
    await _settled(cards)
    assert [ref["chat_id"] for ref, _, _ in manager.sent] == ["7", "8"]
    assert manager.sent[0][1] == manager.sent[1][1]


PARTIAL_EN = "Part of this item isn't shown; approving applies all of it."
PARTIAL_ZH = "部分內容沒有顯示，核准會套用完整內容。"


async def test_a_card_cut_short_says_approving_applies_all_of_it(cards, gate_hooks, monkeypatch) -> None:  # noqa: F811
    from agent_team_backend import channels

    monkeypatch.setattr(channels, "get_manager", lambda: FakeManager(files=True))
    summary, _ = _long_skill()
    summary["skillMd"] = f"Auth: Bearer {_fake('ghp_')}\n" + summary["skillMd"]  # cut, and masked: once
    _hold("skills", "deploy", {"content": "x"}, summary)
    await _settled(cards)
    assert _card(gate_hooks).count(PARTIAL_EN) == 1
    assert _card(gate_hooks, "zh-TW").count(PARTIAL_ZH) == 1


async def test_a_card_that_cannot_show_its_item_says_so_too(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    digest = sync_approvals.entry("mcp", "i:runner")["digest"]
    assert sync_approvals.update_summary("mcp", "i:runner", digest, {"name": "runner", "truncated": True})
    await _settled(cards)
    assert PARTIAL_EN in _card(gate_hooks)


async def test_a_short_unmasked_card_does_not(cards, gate_hooks) -> None:  # noqa: F811
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    await _settled(cards)
    assert PARTIAL_EN not in _card(gate_hooks) and PARTIAL_ZH not in _card(gate_hooks, "zh-TW")


# ── Review: a filing that fails never keeps the item from a card ─────────────
@pytest.mark.parametrize("where", ["authorize", "card_chat", "target"])
async def test_a_failed_filing_lets_the_card_be_filed_again(cards, gate_hooks, monkeypatch, where) -> None:  # noqa: F811
    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("the gate is down")

    owner, name = {"authorize": (change_gate, "authorize"), "card_chat": (cards, "_card_chat"),
                   "target": (cards, "_target")}[where]
    real = getattr(owner, name)
    monkeypatch.setattr(owner, name, broken)
    payload, summary = _runner()
    _hold("mcp", "i:runner", payload, summary)
    with pytest.raises(RuntimeError):
        await cards.file_card("mcp", "i:runner", dict(DM))  # the filing fails
    await _settled(cards, ask=False)
    assert gate_hooks["chat"] == []
    monkeypatch.setattr(owner, name, real)
    assert await cards.file_card("mcp", "i:runner") is True
    await _settled(cards)
    assert len(gate_hooks["chat"]) == 1
