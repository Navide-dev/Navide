"""An agent moving a plan to review tells the user's direct chats, with the plan as a PDF
(channels.manager.notify_plan_in_review, routed by _user_dms_for)."""

from __future__ import annotations

import contextlib
from pathlib import Path
from types import SimpleNamespace

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels.base import Location

from .test_manager import Env, env, fast_timers  # noqa: F401 — pytest fixtures


def _pdfs(env: Env, monkeypatch, tmp_path: Path) -> list[tuple[str, str, bytes]]:
    files: list[tuple[str, str, bytes]] = []

    async def send_file(loc, fh, filename, caption=None):
        files.append((loc.chat_id, filename, fh.read()))
        return ["f"]

    env.tg.send_file = send_file  # type: ignore[attr-defined]
    out = tmp_path / "out.pdf"
    out.write_bytes(b"%PDF-1.7 plan")

    @contextlib.asynccontextmanager
    async def converted(data, root, host, timeout, preview=False):
        assert b"<h1>Beta</h1>" in data
        yield SimpleNamespace(path=out, size=out.stat().st_size, failure="", pages=1, preview=None)

    monkeypatch.setattr(mgr_mod.pdf, "converted", converted)
    return files


async def test_the_panes_direct_chat_hears_of_the_review_with_the_pdf(env: Env, monkeypatch, tmp_path) -> None:
    files = _pdfs(env, monkeypatch, tmp_path)
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "me", "direct", False, 1, "7")  # noqa: SLF001
    env.store.bind("pane-dm", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    sent = await env.m.notify_plan_in_review("pane-dm", title="Beta", summary="Ship the thing",
                                             html=b"<h1>Beta</h1>", stem="beta_123456")
    assert sent == 1
    loc, text = env.tg.sent[-1]
    assert loc.chat_id == "7" and "Beta" in text and "Ship the thing" in text and "審閱" in text
    assert files == [("7", "beta_123456.pdf", b"%PDF-1.7 plan")]
    # The group bound to pane-1 is not where it goes.
    assert all(loc.chat_id != "-100" for loc, _ in env.tg.sent)


async def test_the_opening_panes_direct_chat_counts(env: Env, monkeypatch, tmp_path) -> None:
    _pdfs(env, monkeypatch, tmp_path)
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "me", "direct", False, 1, "7")  # noqa: SLF001
    env.store.bind("pane-lead", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    env.m._seams.pane_directory = lambda: [{"pane_id": "pane-kid", "spawned_by": "pane-lead"}]  # noqa: SLF001
    assert await env.m.notify_plan_in_review("pane-kid", title="Beta", summary="", html=b"<h1>Beta</h1>",
                                             stem="beta") == 1
    assert env.tg.sent[-1][0].chat_id == "7"


async def test_without_a_bound_direct_chat_the_main_bots_latest_one_hears(env: Env, monkeypatch, tmp_path) -> None:
    files = _pdfs(env, monkeypatch, tmp_path)
    bot = mgr_mod._bot_key(env.tg)  # noqa: SLF001
    env.store.remember_chat("telegram", bot, "7", "me", "direct", False, 1, "7")
    env.store.remember_chat("telegram", bot, "8", "bob", "direct", False, 9, "8")
    env.store.add_allow("telegram", "8", "bob", 1)
    env.store.remember_chat("telegram", bot, "-100", "team", "group", True, 20)
    assert await env.m.notify_plan_in_review("pane-x", title="Beta", summary="", html=b"<h1>Beta</h1>",
                                             stem="beta") == 1
    assert env.tg.sent[-1][0].chat_id == "8" and [f[0] for f in files] == ["8"]


async def test_a_failed_pdf_still_sends_the_notice(env: Env, monkeypatch) -> None:
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "me", "direct", False, 1, "7")  # noqa: SLF001

    async def send_file(loc, fh, filename, caption=None):
        raise AssertionError("no PDF to send")

    env.tg.send_file = send_file  # type: ignore[attr-defined]

    @contextlib.asynccontextmanager
    async def converted(data, root, host, timeout, preview=False):
        yield SimpleNamespace(path=None, size=0, failure="timeout", pages=0, preview=None)

    monkeypatch.setattr(mgr_mod.pdf, "converted", converted)
    assert await env.m.notify_plan_in_review("", title="Beta", summary="s", html=b"<h1>Beta</h1>", stem="b") == 1
    assert "Beta" in env.tg.sent[-1][1]


async def test_the_latest_direct_chat_must_still_be_allowed(env: Env, monkeypatch, tmp_path) -> None:
    files = _pdfs(env, monkeypatch, tmp_path)
    bot = mgr_mod._bot_key(env.tg)  # noqa: SLF001
    env.store.remember_chat("telegram", bot, "7", "me", "direct", False, 1, "7")
    # Wrote last, but is not (or no longer) on the allowlist: it hears nothing.
    env.store.remember_chat("telegram", bot, "9", "stranger", "direct", False, 30, "9")
    assert await env.m.notify_plan_in_review("pane-x", title="Beta", summary="", html=b"<h1>Beta</h1>",
                                             stem="beta") == 1
    assert env.tg.sent[-1][0].chat_id == "7" and [f[0] for f in files] == ["7"]
    assert all(loc.chat_id != "9" for loc, _ in env.tg.sent)


async def test_the_plan_is_redacted_before_it_becomes_a_pdf(env: Env, monkeypatch, tmp_path) -> None:
    from agent_team_backend.channels import redact

    secret = "sk-" + "planleak" + "4c1d9e"  # built at runtime: never a literal secret
    redact.add_secret(secret)
    seen: list[bytes] = []

    async def send_file(loc, fh, filename, caption=None):
        return ["f"]

    env.tg.send_file = send_file  # type: ignore[attr-defined]
    out = tmp_path / "out.pdf"
    out.write_bytes(b"%PDF-1.7")

    @contextlib.asynccontextmanager
    async def converted(data, root, host, timeout, preview=False):
        seen.append(data)
        yield SimpleNamespace(path=out, size=out.stat().st_size, failure="", pages=1, preview=None)

    monkeypatch.setattr(mgr_mod.pdf, "converted", converted)
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "me", "direct", False, 1, "7")  # noqa: SLF001
    await env.m.notify_plan_in_review("", title="Beta", summary="", stem="beta",
                                      html=f"<h1>Beta</h1><p>key {secret}</p>".encode())
    assert seen and secret.encode() not in seen[0] and b"<h1>Beta</h1>" in seen[0]


async def test_a_discord_direct_chat_is_checked_by_who_it_is_with(env: Env, monkeypatch, tmp_path) -> None:
    # A Discord direct chat's id is a channel's, not the person's: the allowlist is checked
    # against the sender the chat was seen with.
    assert (await env.m.configure("discord", {}, {"token": "dc"}))["ok"]
    env.store.add_allow("discord", "u42", "me", 1)
    await env.inbound("hello", platform="discord", sender="u42", chat="dm-channel-9", thread="", direct=True)
    dc = env.adapters["discord"]
    before = len(dc.sent)
    assert await env.m.notify_plan_in_review("pane-x", title="Beta", summary="", html=b"<h1>Beta</h1>",
                                             stem="beta") == 1
    assert dc.sent[-1][0].chat_id == "dm-channel-9" and len(dc.sent) > before


async def test_a_direct_chat_whose_sender_is_unknown_hears_nothing(env: Env, monkeypatch, tmp_path) -> None:
    # Seen before its sender was kept (an older database), off Telegram: a Discord
    # direct chat's id is a channel's, so it waits for the next message.
    assert (await env.m.configure("discord", {}, {"token": "tok-" + "D"}))["ok"]
    env.store.remember_chat("discord", mgr_mod._bot_key(env.adapters["discord"]), "7", "me", "direct", False,  # noqa: SLF001
                            50)
    env.store.add_allow("discord", "7", "me", 1)
    assert await env.m.notify_plan_in_review("pane-x", title="Beta", summary="", html=b"",
                                             stem="beta") == 0
