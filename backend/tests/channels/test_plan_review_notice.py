"""An agent moving a plan to review tells the user's direct chats, with the plan as a PDF
(channels.manager.notify_plan_in_review, routed by _user_dms_for)."""

from __future__ import annotations

import contextlib
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest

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


async def test_without_a_bound_direct_chat_no_chat_hears(env: Env, monkeypatch, tmp_path) -> None:
    """Only a chat related to the pane (2026-12-17: a plan of a pane no chat was bound
    to reached another project's chat): never the main bot's latest direct chat."""
    files = _pdfs(env, monkeypatch, tmp_path)
    bot = mgr_mod._bot_key(env.tg)  # noqa: SLF001
    env.store.remember_chat("telegram", bot, "7", "me", "direct", False, 1, "7")
    env.store.remember_chat("telegram", bot, "8", "bob", "direct", False, 9, "8")
    env.store.add_allow("telegram", "8", "bob", 1)
    env.store.remember_chat("telegram", bot, "-100", "team", "group", True, 20)
    before = len(env.tg.sent)
    assert await env.m.notify_plan_in_review("pane-x", title="Beta", summary="", html=b"<h1>Beta</h1>",
                                             stem="beta") == 0
    assert env.tg.sent[before:] == [] and files == []


async def test_a_failed_pdf_still_sends_the_notice(env: Env, monkeypatch) -> None:
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "me", "direct", False, 1, "7")  # noqa: SLF001

    async def send_file(loc, fh, filename, caption=None):
        raise AssertionError("no PDF to send")

    env.tg.send_file = send_file  # type: ignore[attr-defined]

    @contextlib.asynccontextmanager
    async def converted(data, root, host, timeout, preview=False):
        yield SimpleNamespace(path=None, size=0, failure="timeout", pages=0, preview=None)

    monkeypatch.setattr(mgr_mod.pdf, "converted", converted)
    env.store.bind("pane-dm", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    assert await env.m.notify_plan_in_review("pane-dm", title="Beta", summary="s", html=b"<h1>Beta</h1>",
                                             stem="b") == 1
    assert "Beta" in env.tg.sent[-1][1]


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
    env.store.bind("pane-dm", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    await env.m.notify_plan_in_review("pane-dm", title="Beta", summary="", stem="beta",
                                      html=f"<h1>Beta</h1><p>key {secret}</p>".encode())
    assert seen and secret.encode() not in seen[0] and b"<h1>Beta</h1>" in seen[0]


async def test_a_direct_chat_whose_sender_is_unknown_hears_nothing(env: Env, monkeypatch, tmp_path) -> None:
    # Seen before its sender was kept (an older database), off Telegram: a Discord
    # direct chat's id is a channel's, so it waits for the next message.
    assert (await env.m.configure("discord", {}, {"token": "tok-" + "D"}))["ok"]
    env.store.remember_chat("discord", mgr_mod._bot_key(env.adapters["discord"]), "7", "me", "direct", False,  # noqa: SLF001
                            50)
    env.store.add_allow("discord", "7", "me", 1)
    assert await env.m.notify_plan_in_review("pane-x", title="Beta", summary="", html=b"",
                                             stem="beta") == 0


# ── the PDF shows a mask where the plan's text showed a secret ────────────

GITHUB = "gh" + "p_" + "FAKEexample0000" * 2 + "FAKE00"
SIGN_IN = "https://me:" + "fake-password-0000" + "@git.example.com/a/b.git"
QUERY = "https://example.com/cb?token=" + "fake-value-0000"


class _Page(HTMLParser):
    """The text a page shows, and its tags."""

    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=True)
        self.shown = ""
        self.tags: list[str] = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)

    def handle_endtag(self, tag):
        self.tags.append("/" + tag)

    def handle_data(self, data):
        self.shown += data


async def _printed(env: Env, monkeypatch, html: str) -> str:
    """The page a plan's review hands to the printer."""
    pages: list[str] = []

    async def send_file(loc, fh, filename, caption=None):
        return ["f"]

    @contextlib.asynccontextmanager
    async def converted(data, root, host, timeout, preview=False):
        pages.append(data.decode("utf-8"))
        yield SimpleNamespace(path=None, size=0, failure="error", pages=0, preview=None)

    env.tg.send_file = send_file  # type: ignore[attr-defined]
    monkeypatch.setattr(mgr_mod.pdf, "converted", converted)
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "me", "direct", False, 1, "7")  # noqa: SLF001
    env.store.bind("pane-dm", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    await env.m.notify_plan_in_review("pane-dm", title="Beta", summary="", html=html.encode(), stem="beta")
    return pages[0]


@pytest.mark.parametrize(("source", "shown"), [
    (f"<p>Use {GITHUB} here</p>", "Use <redacted> here"),
    (f"<p>git clone {SIGN_IN}</p>", "git clone https://me:<redacted>@git.example.com/a/b.git"),
    (f"<p>Open {QUERY} now</p>", "Open https://example.com/cb?token=<redacted> now"),
    (f"<pre><code>git clone {SIGN_IN}\n  echo {GITHUB}</code></pre>",
     "git clone https://me:<redacted>@git.example.com/a/b.git\n  echo <redacted>"),
    # Written out already, by the plan itself: once is enough.
    (f"<p>&lt;redacted&gt; and {GITHUB} &amp; more</p>", "<redacted> and <redacted> & more"),
], ids=["text", "sign-in", "query", "code", "written-already"])
async def test_the_page_shows_a_mask_where_a_secret_was(env: Env, monkeypatch, source: str, shown: str) -> None:
    page = _Page(await _printed(env, monkeypatch, source))
    assert page.shown == shown
    assert page.tags == _Page(source).tags


async def test_a_plan_without_a_secret_is_printed_as_it_is(env: Env, monkeypatch) -> None:
    source = "<!doctype html><p title='a > b'>1 < 2 &amp; <b>x</b> <redacted></p><script>if (a < b) {}</script>"
    assert await _printed(env, monkeypatch, source) == source
