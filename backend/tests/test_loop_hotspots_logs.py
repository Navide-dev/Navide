"""Log cleaning and redaction work that ran on the event loop.

terminals stripped ANSI / TUI chrome from every flushed pane payload on the
loop, and every log record tested each live pane token in turn. Cleaning now
runs on pane_log_writer's thread; redaction first asks one regex whether any
token is present at all.
"""

from __future__ import annotations

import io
import random
import secrets as pysecrets
import threading
from types import SimpleNamespace

import pytest

from agent_team_backend import log_redaction, pane_log_writer, terminals
from agent_team_backend.pane_log_writer import PaneLogWriter


class _Fp(io.StringIO):
    def close(self) -> None:  # keep the contents readable after close()
        pass


def test_write_cleaned_cleans_on_the_writer_thread_in_order() -> None:
    writer = PaneLogWriter()
    fp = _Fp()
    threads: list[int] = []

    def clean(raw: str) -> str:
        threads.append(threading.get_ident())
        return raw.upper()

    writer.write(fp, "a")
    writer.write_cleaned(fp, "b", clean)
    writer.write_cleaned(fp, "", clean)          # nothing queued
    writer.write_cleaned(fp, "drop", lambda raw: "")  # empty result: nothing written
    writer.write(fp, "c")
    writer.write_cleaned(fp, "boom", lambda raw: 1 / 0)  # logged, skipped
    writer.write_cleaned(fp, "d", clean)
    assert writer.drain()
    assert fp.getvalue() == "aBcD"
    assert threads and threading.get_ident() not in threads


def test_mirror_to_log_cleans_off_the_loop(monkeypatch) -> None:
    raw = "\x1b[31mhello\x1b[0m\r\nworld\x1b]0;title\x07\r\n"
    expected = terminals._clean_for_log(raw)
    threads: list[int] = []
    real = terminals._clean_for_log

    def counted(text: str) -> str:
        threads.append(threading.get_ident())
        return real(text)

    monkeypatch.setattr(terminals, "_clean_for_log", counted)
    fp = _Fp()
    service = SimpleNamespace(_decoders={})
    session = SimpleNamespace(id="s1", output_log_fp=fp)
    terminals.TerminalService._mirror_to_log(service, session, raw.encode())
    assert pane_log_writer.WRITER.drain()
    assert fp.getvalue() == expected
    assert threads and threading.get_ident() not in threads


def _reference_redact_bare(text: str) -> str:
    for secret in tuple(log_redaction._SECRETS):
        if secret in text:
            text = text.replace(secret, "***")
    return text


@pytest.fixture
def live_secrets():
    added: list[str] = []

    def add(value: str) -> str:
        log_redaction.add_secret(value)
        added.append(value)
        return value

    yield add
    for value in added:
        log_redaction.remove_secret(value)


def test_redact_bare_matches_the_per_token_scan(live_secrets) -> None:
    rng = random.Random(52)
    tokens = [live_secrets(pysecrets.token_urlsafe(24)) for _ in range(80)]
    tokens.append(live_secrets("a.b*c"))  # regex metacharacters are literal
    for _ in range(300):
        parts = [pysecrets.token_hex(rng.randint(0, 8)) for _ in range(4)]
        if rng.random() < 0.4:
            parts.insert(rng.randint(0, 4), rng.choice(tokens))
        text = " ".join(parts)
        assert log_redaction._redact_bare(text) == _reference_redact_bare(text)
    assert log_redaction._redact_bare("x a.b*c y") == "x *** y"
    assert log_redaction._redact_bare("x abbc y") == "x abbc y"


def test_redact_bare_sees_secrets_added_and_removed_later(live_secrets) -> None:
    text = "env NAVIDE_MCP_TOKEN=late-token-123"
    assert log_redaction._redact_bare(text) == text
    live_secrets("late-token-123")
    assert log_redaction._redact_bare(text) == "env NAVIDE_MCP_TOKEN=***"
    log_redaction.remove_secret("late-token-123")
    assert log_redaction._redact_bare(text) == text
