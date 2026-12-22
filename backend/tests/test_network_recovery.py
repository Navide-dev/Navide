"""network_recovery: continue a pane whose CLI gave up on a dropped network."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import pytest

from agent_team_backend import network_recovery as nr
from agent_team_backend.channels import quick_menu
from agent_team_backend.cli_vendors import registry

CSI = "\x1b["

# Realistic screen lines, as the CLIs paint them (colors, erase-line, CR).
SCREEN = {
    "claude": f"{CSI}2K{CSI}1G{CSI}38;5;196m∷ API Error: Connection lost mid-response. "
              f"The response above may be incomplete.{CSI}39m\r\n",
    "codex": f"{CSI}31m■ stream disconnected before completion: error sending request{CSI}0m\r\n",
    "qwen": f"{CSI}31m✕ [API Error: request to https://example.invalid failed, reason: read ECONNRESET]{CSI}0m\r\n",
    "copilot": f"{CSI}31m✗ Execution failed: The connection was reset. Check your network.{CSI}0m\r\n",
    "cursor": f"{CSI}33mThe connection failed 3 times. Please check your internet connection.{CSI}0m\r\n",
    "pi": f"{CSI}31mRetry failed after 3 attempts: fetch failed{CSI}0m\r\n",
    "mcode": f"{CSI}31mAborted after 5 retry attempts: Connection error.{CSI}0m\r\n",
    "aider": "litellm.APIConnectionError: OpenAIException - Connection error.\r\n",
    # agy 1.6.1, --print, after its retries ran out on a cut stream.
    "antigravity": "error: There was a network issue connecting to the server, please try again.\r\n",
}

#: Each vendor's other declared forms, plus ordinary prose that must not match.
MORE_MATCHES = {
    "claude": ["API Error: Connection error.", "Request timed out. Check your internet connection and proxy settings"],
    "codex": ["exceeded retry limit, last status: 503",
              # codex 0.172.0 TUI, stream cut mid-response by a local endpoint.
              "■ stream disconnected before completion: Transport error: network error: "
              "error decoding response body"],
    "cursor": ["The connection stalled 2 times."],
    "copilot": ["Execution failed: Reconnect budget exhausted"],
}
NO_MATCH = {
    # Captured from codex 0.172.0 with its connection cut: it is still
    # retrying on its own here, so these must never count as a give-up.
    "codex": ["⚠ Reconnecting... 2/5",
              "• Reconnecting... waiting for network (24s • esc to interrupt)",
              "  └ Connection failed: error sending request",
              # Its retry detail, capitalized, painted before the give-up line.
              "  └ Stream disconnected before completion: Transport error: network error: "
              "error decoding response body"],
    "pi": ["Retry failed after 3 attempts: invalid api key"],
    "mcode": ["Aborted after 5 retry attempts: rate limited"],
    "qwen": ["[API Error: 400 Bad Request]"],
    "claude": ["We discussed the API and its connection pooling."],
    "antigravity": ["Our servers are experiencing high traffic right now, please try again in a minute."],
}


@pytest.mark.parametrize("key", sorted(SCREEN))
def test_declared_vendor_matches_its_screen_line(key):
    spec = registry.vendor(key)
    assert spec.network_recovery == "continue"
    pats = nr.compiled(spec.network_error_patterns)
    for text in [nr.strip_ansi(SCREEN[key]), *MORE_MATCHES.get(key, [])]:
        assert nr.match_line(pats, text) is not None, (key, text)
    for text in NO_MATCH.get(key, []):
        assert nr.match_line(pats, text) is None, (key, text)


def test_self_and_default_vendors():
    assert registry.vendor("opencode").network_recovery == "self"
    assert registry.vendor("kilo").network_recovery == "self"
    assert registry.vendor("grok").network_recovery == "none"
    assert registry.vendor("grok").network_error_patterns == ()


def test_prompt_text_in_every_language():
    for lang, table in quick_menu.STRINGS.items():
        assert table["network_resume_prompt"], lang
        assert quick_menu.rescue_problems_text(lang, ["network"]), lang


# ── the watch with fakes ─────────────────────────────────────────────────────


@dataclass
class FakeSession:
    id: str = "s1"
    pane_id: str = "p1"
    agent_key: str = "claude"
    closed: bool = False
    metadata: dict[str, Any] = field(default_factory=lambda: {"workspace_path": "/ws"})
    output_taps: list[Any] = field(default_factory=list)

    def emit(self, text: str) -> None:
        for tap in list(self.output_taps):
            tap(text.encode("utf-8"))


@dataclass
class FakeSpec:
    network_error_patterns: tuple[str, ...] = (r"API Error: Connection (?:lost mid-response|error)",)
    network_recovery: str = "continue"
    expected_hosts: tuple[str, ...] = ("api.example.invalid",)


class Harness:
    def __init__(self, *, recovery: str = "continue", state: dict | None = None, enabled: bool = True):
        self.now = 1000.0
        self.wall_now = 1_800_000_000.0
        self.net_up = True
        self.idle = 30.0
        self.message_after = False
        self.enabled = enabled
        self.sent: list[tuple[str, str]] = []
        self.records: list[dict] = []
        self.saved = state if state is not None else {}
        self.session = FakeSession()
        self.spec = FakeSpec(network_recovery=recovery)
        self.watch = nr.NetworkRecovery(
            sessions=lambda: [self.session],
            vendor=lambda key: self.spec if key == "claude" else None,
            fallback_hosts=lambda: ("fallback.invalid",),
            probe=self._probe,
            idle_s=lambda sid: self.idle,
            pane_info=lambda pid, s: ("worker", "/ws"),
            messages_since=self._messages_since,
            enabled=self._enabled,
            language=self._language,
            send=self._send,
            record=self._record,
            load_state=lambda: dict(self.saved),
            save_state=self._save,
            monotonic=lambda: self.now,
            wall=lambda: self.wall_now,
        )

    async def _probe(self, hosts):
        assert hosts == ("api.example.invalid",)
        return self.net_up

    async def _messages_since(self, name, since_ms):
        return self.message_after

    async def _enabled(self):
        return self.enabled

    async def _language(self):
        return "en-US"

    async def _send(self, pane_id, text):
        self.sent.append((pane_id, text))
        return True

    async def _record(self, entry):
        self.records.append(entry)

    def _save(self, state):
        self.saved = {"acted": dict(state["acted"]), "sends": {k: list(v) for k, v in state["sends"].items()}}

    def tick(self, seconds: float = 5.0) -> None:
        self.now += seconds
        self.wall_now += seconds
        asyncio.run(self.watch.run_once())

    def outage_then_error(self) -> None:
        """Network goes down, the CLI gives up and prints its error."""
        self.tick(0)  # attach + first probe (up)
        self.net_up = False
        self.tick(60)  # a failed probe
        self.session.emit(SCREEN["claude"])
        self.tick(5)  # immediate probe on the error: still down


def test_continues_once_after_two_good_probes():
    h = Harness()
    h.outage_then_error()
    assert h.watch.pending
    h.net_up = True
    h.tick()
    assert h.sent == []  # one success is not enough
    h.tick()
    assert h.sent == [("p1", quick_menu.text("en-US", "network_resume_prompt"))]
    rec = h.records[0]
    assert rec["trigger"] == "auto" and rec["problems"] == ["network"] and rec["ok"] is True
    assert rec["name"] == "worker" and rec["workspace_path"] == "/ws"
    h.tick()
    h.tick()
    assert len(h.sent) == 1


def test_no_probe_failure_only_logs():
    h = Harness()
    h.tick(0)
    h.session.emit(SCREEN["claude"])  # text printed while the network is fine
    for _ in range(10):
        h.tick()
    assert h.sent == [] and h.records == [] and not h.watch.pending


def test_message_after_error_blocks_send():
    h = Harness()
    h.outage_then_error()
    h.message_after = True
    h.net_up = True
    h.tick()
    h.tick()
    assert h.sent == [] and not h.watch.pending


def test_new_turn_output_after_error_blocks_send():
    h = Harness()
    h.outage_then_error()
    h.tick(15)  # past the settle window
    h.session.emit("x" * (nr.NEW_TURN_CHARS + 1))
    h.net_up = True
    h.tick()
    h.tick()
    assert h.sent == []


def test_waits_for_idle_output():
    h = Harness()
    h.outage_then_error()
    h.idle = 1.0
    h.net_up = True
    h.tick()
    h.tick()
    assert h.sent == [] and h.watch.pending
    h.idle = 10.0
    h.tick()
    assert len(h.sent) == 1


def test_closed_session_is_dropped():
    h = Harness()
    h.outage_then_error()
    h.session.closed = True
    h.net_up = True
    h.tick()
    h.tick()
    assert h.sent == [] and not h.watch.pending


def test_self_vendor_sends_nothing():
    h = Harness(recovery="self")
    h.outage_then_error()
    h.net_up = True
    h.tick()
    h.tick()
    assert h.sent == [] and h.records == [] and not h.watch.pending


def test_setting_off_sends_nothing():
    h = Harness(enabled=False)
    h.outage_then_error()
    h.net_up = True
    h.tick()
    h.tick()
    assert h.sent == [] and h.records == []


def test_persisted_key_survives_restart():
    h = Harness()
    h.outage_then_error()
    pending = next(iter(h.watch.pending.values()))
    h.net_up = True
    h.tick()
    h.tick()
    assert len(h.sent) == 1
    # A new backend with the saved state sees the same error again.
    h2 = Harness(state=h.saved)
    h2.now, h2.wall_now = h.now, h.wall_now
    h2.tick(0)
    h2.watch.pending["s1"] = nr.Pending("s1", "p1", "claude", h2.now, pending.wall, pending.line)
    h2.net_up = False
    h2.tick()
    h2.net_up = True
    h2.tick()
    h2.tick()
    assert h2.sent == []


def test_cap_three_per_half_hour_then_needs_user():
    h = Harness()
    for _ in range(4):
        h.outage_then_error()
        h.net_up = True
        h.tick()
        h.tick()
        h.tick(60)
    assert len(h.sent) == 3
    assert h.records[-1]["ok"] is False and h.records[-1]["needs_user"] == ["network"]


def test_repeat_error_while_pending_is_ignored():
    h = Harness()
    h.outage_then_error()
    first = next(iter(h.watch.pending.values()))
    h.session.emit(SCREEN["claude"])
    assert next(iter(h.watch.pending.values())) is first


def test_unwatched_vendor_gets_no_tap():
    h = Harness()
    h.session.agent_key = "grok"
    h.tick(0)
    assert h.session.output_taps == []


# ── probe ────────────────────────────────────────────────────────────────────


class FakeStream:
    def __init__(self, reply: bytes = b"HTTP/1.1 200 Connection established\r\n"):
        self.written = b""
        self.reply = reply

    def write(self, data):
        self.written += data

    async def drain(self):
        pass

    async def readline(self):
        return self.reply

    def close(self):
        pass


async def test_probe_direct_connects_to_443():
    calls = []

    async def connect(host, port):
        calls.append((host, port))
        if host == "down.invalid":
            raise OSError("unreachable")
        s = FakeStream()
        return s, s

    assert await nr.probe_hosts(("down.invalid", "up.invalid"), env={}, open_connection=connect)
    assert sorted(calls) == [("down.invalid", 443), ("up.invalid", 443)]
    assert not await nr.probe_hosts(("down.invalid",), env={}, open_connection=connect)


async def test_probe_goes_through_https_proxy_with_connect():
    stream = FakeStream()
    calls = []

    async def connect(host, port):
        calls.append((host, port))
        return stream, stream

    env = {"HTTPS_PROXY": "http://proxy.invalid:3128"}
    assert await nr.probe_hosts(("api.example.invalid",), env=env, open_connection=connect)
    assert calls == [("proxy.invalid", 3128)]
    assert stream.written.startswith(b"CONNECT api.example.invalid:443 HTTP/1.1\r\n")
    stream.reply = b"HTTP/1.1 502 Bad Gateway\r\n"
    assert not await nr.probe_hosts(("api.example.invalid",), env=env, open_connection=connect)


async def test_probe_proxy_with_credentials_checks_port_only():
    stream = FakeStream()

    async def connect(host, port):
        return stream, stream

    user = "u" + "ser"
    env = {"https_proxy": f"http://{user}:{'p' * 4}@proxy.invalid:8080"}
    assert await nr.probe_hosts(("api.example.invalid",), env=env, open_connection=connect)
    assert stream.written == b""


# Live screen from codex 0.172.0 in a PTY (isolated CODEX_HOME, a local
# endpoint that dropped the stream mid-response): a retry, then the give-up.
# With no connection at all it shows "Reconnecting... waiting for network"
# and picks the turn up on its own once the endpoint answers again.
CODEX_LIVE_RETRY = ("•Reconnecting... 1/1(0s • esc to interrupt)\r\n"
                    "  └ Stream disconnected before completion: Transport error: network error: "
                    "error decoding response body\r\n")
CODEX_LIVE_GIVE_UP = (f"{CSI}31m■ stream disconnected before completion: Transport error: network error: "
                      f"error decoding response body{CSI}0m\r\n")


def test_codex_live_screen_continues_on_its_give_up_line_only():
    h = Harness()
    codex = registry.vendor("codex")
    spec = FakeSpec(network_error_patterns=codex.network_error_patterns, network_recovery=codex.network_recovery)
    h.session.agent_key = "codex"
    h.watch._vendor = lambda key: spec if key == "codex" else None
    h.tick(0)
    h.net_up = False
    h.tick(60)
    h.session.emit(CODEX_LIVE_RETRY)
    h.tick(5)
    assert not h.watch.pending  # still retrying on its own
    h.session.emit(CODEX_LIVE_GIVE_UP)
    h.tick(5)
    assert h.watch.pending
    h.net_up = True
    h.tick()
    h.tick()
    assert h.sent == [("p1", quick_menu.text("en-US", "network_resume_prompt"))]


# agy's TUI was not run live (its first start asks the user to accept its
# terms). The give-up line below is the one --print printed; the screen
# forms wrap it the way a TUI paints a line (indent, box border, a status
# glyph, colors, erase-line, CR). Its retries print no such line.
AGY_GIVE_UP = "There was a network issue connecting to the server, please try again."
AGY_TUI_FORMS = [
    f"  {CSI}31m✗ {AGY_GIVE_UP}{CSI}0m\r\n",
    f"│ {CSI}38;5;196m{AGY_GIVE_UP}{CSI}39m │\r\n",
    f"{CSI}2K{CSI}1G{CSI}1;31mError: {CSI}22m{AGY_GIVE_UP}{CSI}0m\r",
    f"╭──────╮\r\n│ ⚠ {AGY_GIVE_UP}\r\n╰──────╯\r\n",
]
AGY_RETRYING = [
    "Run: attempt 3 failed (unexpected EOF), retrying in 10.837674193s",
    "doRequest: error sending request: connect: connection refused",
    "Our servers are experiencing high traffic right now, please try again in a minute.",
    "request timed out; please try again",
]


@pytest.mark.parametrize("screen", AGY_TUI_FORMS)
def test_agy_give_up_line_matches_inside_tui_framing(screen):
    pats = nr.compiled(registry.vendor("antigravity").network_error_patterns)
    assert nr.match_line(pats, nr.strip_ansi(screen)) is not None


@pytest.mark.parametrize("line", AGY_RETRYING)
def test_agy_retry_and_other_errors_are_not_a_give_up(line):
    pats = nr.compiled(registry.vendor("antigravity").network_error_patterns)
    assert nr.match_line(pats, nr.strip_ansi(f"  {CSI}33m{line}{CSI}0m\r\n")) is None


def test_agy_tui_screen_continues_on_its_give_up_line_only():
    h = Harness()
    agy = registry.vendor("antigravity")
    spec = FakeSpec(network_error_patterns=agy.network_error_patterns, network_recovery=agy.network_recovery)
    h.session.agent_key = "antigravity"
    h.watch._vendor = lambda key: spec if key == "antigravity" else None
    h.tick(0)
    h.net_up = False
    h.tick(60)
    for line in AGY_RETRYING[:2]:
        h.session.emit(f"  {line}\r\n")
    h.tick(5)
    assert not h.watch.pending
    h.session.emit(AGY_TUI_FORMS[0])
    h.tick(5)
    assert h.watch.pending
    h.net_up = True
    h.tick()
    h.tick()
    assert h.sent == [("p1", quick_menu.text("en-US", "network_resume_prompt"))]
