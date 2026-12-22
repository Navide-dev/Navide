"""Reading the CLI's own /usage report via ``claude -p /usage``.

The sample is the plain text Claude Code v2.1.245 prints for the print-mode
command — one line per window, no escape sequences, no repaints.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from agent_team_backend.cli_vendors import claude as cu

PRINTED_REPORT = """\
You are currently using your subscription to power your Claude Code usage

Current session: 61% used · resets Aug 26 at 5:29am (Asia/Taipei)
Current week (all models): 63% used · resets Aug 26 at 4:59am (Asia/Taipei)
Current week (Fable): 35% used · resets Aug 26 at 4:59am (Asia/Taipei)

What's contributing to your limits usage?
- Long sessions
"""
NOW = datetime(2026, 8, 25, 23, 20, tzinfo=ZoneInfo("Asia/Taipei"))


# ── parser ──────────────────────────────────────────────────────────────────


def test_reads_every_window_from_the_printed_report() -> None:
    windows = cu.parse_usage_panel(PRINTED_REPORT, now=NOW)

    assert [(w["kind"], w["label"], w["usedPercent"]) for w in windows] == [
        ("session", "Session (5h)", 61.0),
        ("weekly", "Weekly (all models)", 63.0),
        ("weekly-model", "Weekly (Fable)", 35.0),
    ]


def test_reset_times_become_timestamps_the_ui_can_count_down() -> None:
    session, weekly, fable = cu.parse_usage_panel(PRINTED_REPORT, now=NOW)

    # "resets Aug 26 at 5:29am (Asia/Taipei)" == 2026-08-25T21:29Z
    assert session["resetsAt"] == "2026-08-25T21:29:00Z"
    assert weekly["resetsAt"] == "2026-08-25T20:59:00Z"
    assert fable["resetsAt"] == "2026-08-25T20:59:00Z"


def test_other_model_windows_are_labelled_generically() -> None:
    report = (
        "Current session: 10% used · resets 6am (Asia/Taipei)\n"
        "Current week (Opus): 20% used · resets Aug 30 at 1pm (Asia/Taipei)\n"
        "Current week (Sonnet): 30% used · resets Aug 30 at 1pm (Asia/Taipei)\n"
    )

    windows = cu.parse_usage_panel(report, now=NOW)

    assert [(w["kind"], w["label"], w["usedPercent"]) for w in windows[1:]] == [
        ("weekly-model", "Weekly (Opus)", 20.0),
        ("weekly-model", "Weekly (Sonnet)", 30.0),
    ]
    # "resets 6am" — a bare clock time means the next one.
    assert windows[0]["resetsAt"] == "2026-08-25T22:00:00Z"


def test_an_unparseable_reset_is_dropped_not_guessed() -> None:
    """A localized or reworded phrase must cost the countdown, never produce a
    fabricated timestamp."""
    window = cu.parse_usage_panel("Current session: 50% used · resets bientôt\n", now=NOW)[0]

    assert window["usedPercent"] == 50.0
    assert window["resetsAt"] is None


def test_a_window_without_a_figure_is_dropped() -> None:
    report = (
        "Current session: resets 6am (Asia/Taipei)\n"
        "Current week (all models): 92% used · resets Aug 30 at 1pm (Asia/Taipei)\n"
    )

    assert [w["kind"] for w in cu.parse_usage_panel(report, now=NOW)] == ["weekly"]


def test_a_report_without_usage_yields_nothing() -> None:
    assert cu.parse_usage_panel("Unknown command: /usage\n") == []


# ── invocation ──────────────────────────────────────────────────────────────


class _FakeProc:
    def __init__(self, stdout: bytes = b"", stderr: bytes = b"", rc: int = 0,
                 hang: bool = False) -> None:
        self._stdout, self._stderr, self._hang = stdout, stderr, hang
        self.returncode = None if hang else rc
        self.pid = 4242
        self.stdin = None

    async def communicate(self):
        if self._hang:
            await asyncio.sleep(3600)
        return self._stdout, self._stderr

    async def wait(self):
        return self.returncode


def _fake_exec(monkeypatch, proc: _FakeProc) -> list[dict]:
    calls: list[dict] = []

    async def create(*argv, **kwargs):
        calls.append({"argv": argv, **kwargs})
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)
    return calls


async def test_the_report_is_requested_in_print_mode_without_mcp(monkeypatch) -> None:
    """One non-interactive command: print mode, the user's MCP servers left
    unstarted, nothing persisted. ``/usage`` is a local CLI command, so this
    reads the quota without consuming it."""
    calls = _fake_exec(monkeypatch, _FakeProc(stdout=PRINTED_REPORT.encode()))

    text = await cu.read_usage_panel("/bin/claude")

    assert text == PRINTED_REPORT
    assert calls[0]["argv"] == (
        "/bin/claude",
        "--strict-mcp-config",
        "--mcp-config", '{"mcpServers":{}}',
        "--no-session-persistence",
        "-p", "/usage",
    )
    assert calls[0]["start_new_session"] is True
    assert "ANTHROPIC_API_KEY" not in calls[0]["env"]


async def test_a_windows_shim_is_started_through_cmd(monkeypatch) -> None:
    """npm installs the CLI as `claude.cmd` on Windows, which CreateProcess
    cannot start — and this poll fires on a timer, so it would fail forever."""
    from agent_team_backend.osplat import _windows

    monkeypatch.setattr(cu.osplat, "paths", _windows.paths)
    calls = _fake_exec(monkeypatch, _FakeProc(stdout=PRINTED_REPORT.encode()))

    await cu.read_usage_panel(r"C:\npm\claude.cmd")

    assert calls[0]["argv"][:4] == ("cmd.exe", "/d", "/c", r"C:\npm\claude.cmd")
    assert calls[0]["argv"][4:] == cu.USAGE_ARGS


async def test_a_hung_cli_is_ended_and_reported_as_a_timeout(monkeypatch) -> None:
    signals: list[tuple[int, bool]] = []

    _fake_exec(monkeypatch, _FakeProc(hang=True))
    monkeypatch.setattr(cu, "USAGE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(cu, "PROBE_TERM_GRACE_S", 0.05)
    monkeypatch.setattr(cu, "_signal_probe", lambda pid, force: signals.append((pid, force)))

    with pytest.raises(RuntimeError, match="timed out after 0s"):
        await cu.read_usage_panel("/bin/claude")

    assert signals == [(4242, False), (4242, True)]


async def test_a_failing_cli_surfaces_its_first_stderr_line(monkeypatch) -> None:
    _fake_exec(monkeypatch, _FakeProc(
        stdout=PRINTED_REPORT.encode(), stderr=b"\nwarning: something broke\nmore\n", rc=1,
    ))

    with pytest.raises(RuntimeError, match=r"claude exited 1: warning: something broke$"):
        await cu.read_usage_panel("/bin/claude")


async def test_a_cli_that_does_not_know_print_usage_says_so(monkeypatch) -> None:
    """An older Claude Code has no print form of /usage; there is no fallback
    to the interactive UI, so the error must point at the update."""
    _fake_exec(monkeypatch, _FakeProc(stdout=b"Unknown slash command: /usage\n", rc=1))

    with pytest.raises(RuntimeError, match="needs updating.*Unknown slash command"):
        await cu.read_usage_panel("/bin/claude")


def test_probe_env_drops_credentials_and_home_relocations(monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-x")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/tmp/other")

    env = cu._panel_probe_env()

    assert "ANTHROPIC_API_KEY" not in env
    assert "CLAUDE_CONFIG_DIR" not in env
    assert env["TERM"] == "xterm-256color"


# ── fetch wrapper ───────────────────────────────────────────────────────────

# Grabbed at import time, before the conftest guard swaps the module attribute.
_REAL_FETCH = cu.fetch_claude_usage_via_cli


async def test_logged_out_is_reported_without_a_spawn(monkeypatch, tmp_path) -> None:
    """No credential means the CLI could only present its login wizard — at a
    full boot's cost, on every retry. That is knowable up front."""
    from agent_team_backend import ai_chat_cli_engine

    async def no_creds(home):
        return None

    def resolve_is_too_late(name):
        raise AssertionError("resolved the binary despite no credentials")

    monkeypatch.setattr(cu, "read_claude_credentials", no_creds)
    monkeypatch.setattr(ai_chat_cli_engine, "resolve_cli_binary", resolve_is_too_late)

    snap = await _REAL_FETCH(tmp_path)

    assert snap["status"] == "no-credentials"


async def test_a_failed_read_is_priced_like_a_success_and_says_why(monkeypatch, tmp_path) -> None:
    """A read that started a whole Claude Code and still came back empty cost
    as much as a successful one; the retry cadence must reflect that, and the
    snapshot must carry the reason instead of a bare ``unavailable``."""
    from agent_team_backend import ai_chat_cli_engine

    async def creds(home):
        return {"accessToken": "x"}

    async def read_fails(binary):
        raise RuntimeError("claude -p /usage timed out after 90s")

    monkeypatch.setattr(cu, "read_claude_credentials", creds)
    monkeypatch.setattr(ai_chat_cli_engine, "resolve_cli_binary", lambda name: "/bin/claude")
    monkeypatch.setattr(cu, "read_usage_panel", read_fails)

    snap = await _REAL_FETCH(tmp_path)

    assert snap["status"] == "unavailable"
    assert snap["costlyRead"] is True
    assert snap["error"] == "claude -p /usage timed out after 90s"


async def test_a_read_with_no_windows_says_so(monkeypatch, tmp_path) -> None:
    from agent_team_backend import ai_chat_cli_engine

    async def creds(home):
        return {"accessToken": "x"}

    async def read_empty(binary):
        return "You are currently using your subscription\n"

    monkeypatch.setattr(cu, "read_claude_credentials", creds)
    monkeypatch.setattr(ai_chat_cli_engine, "resolve_cli_binary", lambda name: "/bin/claude")
    monkeypatch.setattr(cu, "read_usage_panel", read_empty)

    snap = await _REAL_FETCH(tmp_path)

    assert snap["status"] == "unavailable"
    assert snap["costlyRead"] is True
    assert "no usage windows" in snap["error"]


async def test_a_missing_binary_is_its_own_status(monkeypatch, tmp_path, caplog) -> None:
    """Nothing is spawned when there is no CLI, so this failure leaves no other
    trace: it needs a status the UI can act on and a log line naming the PATH
    that was searched. Folded into ``unavailable`` it read as "this provider
    has no usage API", which is the one thing it does not mean."""
    from agent_team_backend import ai_chat_cli_engine

    async def creds(home):
        return {"accessToken": "x"}

    monkeypatch.setattr(cu, "read_claude_credentials", creds)
    monkeypatch.setattr(ai_chat_cli_engine, "resolve_cli_binary", lambda name: "")
    monkeypatch.setenv("PATH", "/nowhere/bin")
    # fetch_claude goes through the guarded read; with no credentials read
    # and no binary found, the real one has nothing it could spawn.
    monkeypatch.setattr(cu, "fetch_claude_usage_via_cli", _REAL_FETCH)

    with caplog.at_level(logging.WARNING):
        snap = await cu.fetch_claude(tmp_path)

    assert snap["status"] == "cli-missing"
    assert "no claude binary" in caplog.text
    assert "/nowhere/bin" in caplog.text


def test_an_account_dir_probe_runs_on_that_dir(monkeypatch) -> None:
    """The live probe drops any inherited CLAUDE_CONFIG_DIR; an account-dir
    probe sets its own, so it asks that account and nobody else."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/inherited")
    assert "CLAUDE_CONFIG_DIR" not in cu._panel_probe_env()
    assert cu._panel_probe_env("/acct/config-dir")["CLAUDE_CONFIG_DIR"] == "/acct/config-dir"


# ── an account with no session window ───────────────────────────────────────

# What Claude Code 2.1.316 prints for a verified Ultra account, from a real
# report: there is no session row at all, and the activity section follows the
# weekly rows.
NO_SESSION_REPORT = """\
You are currently using your subscription to power your Claude Code usage

Current week (all models): 30% used · resets Nov 6 at 11:59am (Asia/Taipei)
Current week (Fable): 0% used · resets Nov 6 at 12pm (Asia/Taipei)

What's contributing to your usage?
Approximate · sessions on this machine only · shares overlap

Last 24h · 4407 requests · 155 sessions
  78%  Run fewer sessions at once · up to 16 at once
"""
_HEADER, _, _REST = NO_SESSION_REPORT.partition("\n\n")
_WEEK_ROW = "Current week (all models): 30% used · resets Nov 6 at 11:59am (Asia/Taipei)"


def test_a_complete_report_with_no_session_row_confirms_the_window_is_absent() -> None:
    assert cu.usage_panel_absent_windows(NO_SESSION_REPORT) == ["session"]


def test_the_overage_header_is_the_same_report() -> None:
    report = NO_SESSION_REPORT.replace(
        "You are currently using your subscription to power your Claude Code usage",
        "You are currently using your overages to power your Claude Code usage.",
    )

    assert cu.usage_panel_absent_windows(report) == ["session"]


@pytest.mark.parametrize("report", [
    pytest.param(PRINTED_REPORT, id="session row present"),
    pytest.param(NO_SESSION_REPORT.replace(_WEEK_ROW, "Current session: 0% used\n" + _WEEK_ROW), id="idle session"),
    # The row is there but the figure is not: parse_usage_panel drops it, and
    # that must not read the same as a row that was never printed.
    pytest.param(NO_SESSION_REPORT.replace(_WEEK_ROW, "Current session: unavailable\n" + _WEEK_ROW), id="no figure"),
    pytest.param(NO_SESSION_REPORT.replace(_WEEK_ROW, "Current 5-hour window: 12% used\n" + _WEEK_ROW), id="renamed row"),
    pytest.param(_HEADER + "\n\nCurrent week (all models): 30% us", id="cut inside the weekly row"),
    pytest.param(_HEADER + "\n", id="cut after the header"),
    pytest.param(_REST, id="header lost"),
    pytest.param(_HEADER + "\n\n" + _WEEK_ROW + "\n", id="nothing after the weekly row"),
    pytest.param(_HEADER + "\n\nFailed to load usage data: HTTP 500\n", id="error text"),
    pytest.param("", id="empty"),
    pytest.param(NO_SESSION_REPORT.replace(_WEEK_ROW + "\n", ""), id="all-models row missing"),
    pytest.param(NO_SESSION_REPORT.replace(_WEEK_ROW, "Current week (all models): unavailable"), id="weekly without a figure"),
    pytest.param("Please run /login\n", id="not a report"),
])
def test_anything_short_of_a_complete_report_confirms_nothing(report: str) -> None:
    assert cu.usage_panel_absent_windows(report) == []


async def _read_panel(monkeypatch, tmp_path, report: str) -> dict:
    from agent_team_backend import ai_chat_cli_engine

    async def creds(home):
        return {"accessToken": "x"}

    async def read(binary):
        return report

    monkeypatch.setattr(cu, "read_claude_credentials", creds)
    monkeypatch.setattr(ai_chat_cli_engine, "resolve_cli_binary", lambda name: "/bin/claude")
    monkeypatch.setattr(cu, "read_usage_panel", read)
    return await _REAL_FETCH(tmp_path)


async def test_the_snapshot_says_the_session_window_is_absent(monkeypatch, tmp_path) -> None:
    snap = await _read_panel(monkeypatch, tmp_path, NO_SESSION_REPORT)

    assert snap["status"] == "ok"
    assert snap["absentWindows"] == ["session"]


async def test_a_snapshot_with_a_session_window_adds_nothing(monkeypatch, tmp_path) -> None:
    snap = await _read_panel(monkeypatch, tmp_path, PRINTED_REPORT)

    assert "absentWindows" not in snap


async def test_a_read_with_no_windows_names_what_the_cli_printed_without_secrets(
    monkeypatch, tmp_path, caplog
) -> None:
    """"printed no usage windows" alone left an account unreadable for a week
    with nothing to go on. The CLI's first line says why (a login prompt, an
    error), so it goes into the error and the log — with anything that could
    identify or authenticate the account taken out first."""
    from agent_team_backend import ai_chat_cli_engine

    # Fakes assembled at runtime: no secret-shaped literal lives in the repo.
    token = "sk-" + "ant-" + "oat01-" + "Q" * 40
    email = "someone" + "@" + "example.com"
    slot = "33fa" + "8a5d"
    uuid = "6032b1c4-" + "1111-2222-3333-" + "444455556666"

    async def creds(home):
        return {"accessToken": "x"}

    async def read_odd(binary):
        return (
            "\n\x1b[31mInvalid API key · Please run /login"
            f" ({email}) token={token} slot {slot} session {uuid}\x1b[0m\n"
            "second line\n"
        )

    monkeypatch.setattr(cu, "read_claude_credentials", creds)
    monkeypatch.setattr(ai_chat_cli_engine, "resolve_cli_binary", lambda name: "/bin/claude")
    monkeypatch.setattr(cu, "read_usage_panel", read_odd)

    with caplog.at_level(logging.INFO, logger=cu.log.name):
        snap = await _REAL_FETCH(tmp_path)

    assert snap["status"] == "unavailable"
    assert "no usage windows" in snap["error"]
    assert "Invalid API key · Please run /login" in snap["error"]
    assert "Invalid API key · Please run /login" in caplog.text
    assert "second line" not in snap["error"]
    for leaked in (token, "oat01", email, "someone", slot, uuid, "\x1b"):
        assert leaked not in snap["error"]
        assert leaked not in caplog.text


# ── a dead login is reported as such, not as "no readable windows" ─────────

DEAD_LOGIN_LINES = [
    "Failed to authenticate: this login reached its time limit and cannot be renewed. "
    "Run `claude auth login` to sign in again",
    "Login reached its time limit · Please run /login",
    "OAuth token revoked · Please run /login",
    "Login expired · Please run\n/login",
]


@pytest.mark.parametrize("line", DEAD_LOGIN_LINES)
def test_a_dead_login_is_recognized(line: str) -> None:
    assert cu.usage_login_dead(line) is True


@pytest.mark.parametrize("line", [PRINTED_REPORT, "claude -p /usage timed out after 90s", ""])
def test_anything_else_is_not_a_dead_login(line: str) -> None:
    assert cu.usage_login_dead(line) is False


@pytest.mark.parametrize("fails", [True, False])
async def test_a_dead_login_reads_expired(monkeypatch, tmp_path, fails: bool) -> None:
    from agent_team_backend import ai_chat_cli_engine

    async def creds(home):
        return {"accessToken": "x"}

    async def read(binary, config_dir=None):
        if fails:
            raise RuntimeError("claude -p /usage failed (exit 1): " + DEAD_LOGIN_LINES[0])
        return DEAD_LOGIN_LINES[1] + "\n"

    monkeypatch.setattr(cu, "read_claude_credentials", creds)
    monkeypatch.setattr(ai_chat_cli_engine, "resolve_cli_binary", lambda name: "/bin/claude")
    monkeypatch.setattr(cu, "read_usage_panel", read)

    snap = await _REAL_FETCH(tmp_path)

    assert snap["status"] == "expired"
    assert snap["costlyRead"] is True
    assert "time limit" in snap["error"]
