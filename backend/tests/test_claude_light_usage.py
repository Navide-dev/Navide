"""Reading Claude's quota through the CLI's ``get_usage`` request.

The figures decide automatic account switching, so an answer is used only when
it accounts for every window; anything else must reach the ``/usage`` report.
The CLI is a Python script here: no real Claude Code is ever started.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import sys

import psutil
import pytest

from agent_team_backend import ai_chat_cli_engine
from agent_team_backend.cli_vendors import claude as cu

# Grabbed at import time, before the conftest guard swaps the module attribute.
_REAL_FETCH = cu.fetch_claude_usage_via_cli

SESSION_RESET = "2026-08-25T21:29:59.412000+00:00"
WEEK_RESET = "2026-08-25T20:59:59.998000+00:00"
REPORT = """\
You are currently using your subscription to power your Claude Code usage

Current session: 61% used · resets Aug 26 at 5:29am (Asia/Taipei)
Current week (all models): 63% used · resets Aug 26 at 4:59am (Asia/Taipei)
Current week (Fable): 35% used · resets Aug 26 at 4:59am (Asia/Taipei)
"""


def _row(kind: str, percent, resets, model: str | None = None) -> dict:
    scope = {"model": {"id": None, "display_name": model}, "surface": None} if model else None
    return {"kind": kind, "group": "session" if kind == "session" else "weekly",
            "percent": percent, "resets_at": resets, "scope": scope}


def _reply() -> dict:
    """An account with every window. ``five_hour`` and the rows as the SDK's
    types describe them; the weekly rows as Claude Code 2.1.339 answered."""
    return {
        "session": {}, "subscription_type": "max", "rate_limits_available": True, "behaviors": None,
        "rate_limits": {
            "five_hour": {"utilization": 61, "resets_at": SESSION_RESET},
            "seven_day": {"utilization": 63, "resets_at": WEEK_RESET},
            "seven_day_opus": None, "seven_day_sonnet": None,
            "limits": [_row("session", 61, SESSION_RESET), _row("weekly_all", 63, WEEK_RESET),
                       _row("weekly_scoped", 35, WEEK_RESET, "Fable")],
            "model_scoped": [{"display_name": "Fable", "utilization": 35, "resets_at": WEEK_RESET}],
        },
    }


def _weekly_only() -> dict:
    reply = _reply()
    reply["rate_limits"]["five_hour"] = None
    del reply["rate_limits"]["limits"][0]
    return reply


@pytest.fixture(autouse=True)
def _fresh_backoff(monkeypatch):
    monkeypatch.setattr(cu, "_light_usage_off", {})


# ── reading the reply ───────────────────────────────────────────────────────


def test_the_windows_are_the_ones_the_report_gives() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    windows, absent = cu.parse_light_usage(_reply())

    now = datetime(2026, 8, 25, 23, 20, tzinfo=ZoneInfo("Asia/Taipei"))
    assert windows == cu.parse_usage_panel(REPORT, now=now)
    assert absent == []


def test_an_account_with_weekly_limits_only_says_so() -> None:
    windows, absent = cu.parse_light_usage(_weekly_only())

    assert [w["kind"] for w in windows] == ["weekly", "weekly-model"]
    assert absent == ["session"]


def test_a_nearly_and_a_fully_spent_window_keep_their_figures() -> None:
    reply = _reply()
    reply["rate_limits"]["limits"][0]["percent"] = 100
    reply["rate_limits"]["limits"][1]["percent"] = 99

    windows, _ = cu.parse_light_usage(reply)

    assert [w["usedPercent"] for w in windows] == [100.0, 99.0, 35.0]


def test_an_unused_window_may_have_no_reset_time() -> None:
    reply = _reply()
    reply["rate_limits"]["limits"][0].update(percent=0, resets_at=None)

    windows, _ = cu.parse_light_usage(reply)

    assert (windows[0]["usedPercent"], windows[0]["resetsAt"]) == (0.0, None)


def _limits(change):
    def apply(reply: dict) -> None:
        change(reply["rate_limits"])
    return apply


INCOMPLETE = {
    "signed out": lambda r: r.update(rate_limits_available=False, rate_limits=None),
    "limits not applicable": lambda r: r.update(rate_limits_available=False),
    "older figures, the server not asked": _limits(lambda l: l.pop("limits")),
    "empty rows": _limits(lambda l: l.update(limits=[])),
    "a row that is not an object": _limits(lambda l: l["limits"].append("x")),
    "no per-model list": _limits(lambda l: l.pop("model_scoped")),
    "percent missing": _limits(lambda l: l["limits"][1].pop("percent")),
    "percent null": _limits(lambda l: l["limits"][0].update(percent=None)),
    "percent as text": _limits(lambda l: l["limits"][0].update(percent="61")),
    "percent as a flag": _limits(lambda l: l["limits"][0].update(percent=True)),
    "percent out of range": _limits(lambda l: l["limits"][0].update(percent=140)),
    "percent not a number": _limits(lambda l: l["limits"][0].update(percent=float("nan"))),
    "reset missing": _limits(lambda l: l["limits"][1].pop("resets_at")),
    "reset unreadable": _limits(lambda l: l["limits"][1].update(resets_at="soon")),
    "reset without a zone": _limits(lambda l: l["limits"][1].update(resets_at="2026-08-25T20:59:00")),
    "weekly row missing": _limits(lambda l: l["limits"].pop(1)),
    "5-hour row missing": _limits(lambda l: l["limits"].pop(0)),
    "5-hour field missing": _limits(lambda l: (l.pop("five_hour"), l["limits"].pop(0))),
    "model row missing": _limits(lambda l: l["limits"].pop(2)),
    "model hidden from the list": _limits(lambda l: l.update(model_scoped=[])),
    "model without a name": _limits(lambda l: l["limits"][2].update(scope=None)),
    "named model without a row": _limits(lambda l: l.update(seven_day_opus={"utilization": 4, "resets_at": None})),
    "unknown row kind": _limits(lambda l: l["limits"].append(_row("monthly", 5, WEEK_RESET))),
    "row listed twice": _limits(lambda l: l["limits"].append(_row("weekly_all", 5, WEEK_RESET))),
}


@pytest.mark.parametrize("change", INCOMPLETE.values(), ids=INCOMPLETE.keys())
def test_an_incomplete_reply_is_refused_not_guessed(change) -> None:
    reply = copy.deepcopy(_reply())
    change(reply)

    with pytest.raises(cu.LightUsageError):
        cu.parse_light_usage(reply)


@pytest.mark.parametrize("reply", [None, [], "x", {}])
def test_a_reply_of_another_shape_is_refused(reply) -> None:
    with pytest.raises(cu.LightUsageError):
        cu.parse_light_usage(reply)


# ── the exchange, against a fake CLI ────────────────────────────────────────

# Answers once the request arrives, and only leaves when stdin closes, as the
# real CLI does.
ANSWERS = """
import json, sys
print(json.dumps({"type": "system", "subtype": "init", "tools": ["x" * 200000]}), flush=True)
print("not json", flush=True)
ask = json.loads(sys.stdin.readline())
assert ask["request"] == {"subtype": "get_usage", "skip_behaviors": True}
print(json.dumps({"type": "control_response", "response": {
    "subtype": "success", "request_id": ask["request_id"], "response": json.loads(sys.argv[1])}}), flush=True)
sys.stdin.read()
"""
REFUSES = """
import json, sys
ask = json.loads(sys.stdin.readline())
print(json.dumps({"type": "control_response", "response": {
    "subtype": "error", "request_id": ask["request_id"], "error": "secret-looking text"}}), flush=True)
"""
EXITS = "import sys; sys.exit(1)"
# What an option parser does with a flag it does not know (--safe-mode there).
UNKNOWN_OPTION = """
import sys
sys.stderr.write("error: unknown option '--safe-mode'")
sys.exit(1)
"""
HANGS = "import time; time.sleep(60)"


@pytest.fixture
def cli(monkeypatch, tmp_path):
    """``cli(script, reply)`` installs the fake; ``cli.pids`` and
    ``cli.reports`` say what was started and how often /usage was read."""

    async def creds(home):
        return {"accessToken": "x"}

    pids: list[int] = []
    reports: list[int] = []
    spawn = asyncio.create_subprocess_exec

    async def spy(*args, **kwargs):
        proc = await spawn(*args, **kwargs)
        pids.append(proc.pid)
        return proc

    async def report(binary, config_dir=None):
        reports.append(1)
        return REPORT

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    monkeypatch.setattr(cu, "read_claude_credentials", creds)
    monkeypatch.setattr(ai_chat_cli_engine, "resolve_cli_binary", lambda name: sys.executable)
    monkeypatch.setattr(cu, "read_usage_panel", report)

    def install(script: str, reply: dict | None = None):
        monkeypatch.setattr(cu, "LIGHT_USAGE_ARGS", ("-c", script, json.dumps(reply)))
        return lambda: _REAL_FETCH(tmp_path)

    install.pids, install.reports = pids, reports
    return install


async def _gone(pid: int) -> bool:
    for _ in range(60):
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        await asyncio.sleep(0.05)
    return False


async def test_a_complete_reply_is_the_reading(cli, caplog) -> None:
    fetch = cli(ANSWERS, _weekly_only())

    with caplog.at_level(logging.INFO, logger=cu.log.name):
        snap = await fetch()

    assert snap["status"] == "ok"
    assert [w["usedPercent"] for w in snap["windows"]] == [63.0, 35.0]
    assert snap["absentWindows"] == ["session"]
    assert cli.reports == []
    assert "light query ok" in caplog.text
    assert await _gone(cli.pids[0])


async def test_a_cli_that_scanned_anyway_is_not_made_to_scan_twice(cli, caplog) -> None:
    reply = _reply()
    reply["behaviors"] = {"day": {}, "week": {}}
    fetch = cli(ANSWERS, reply)

    with caplog.at_level(logging.INFO, logger=cu.log.name):
        snap = await fetch()

    assert snap["status"] == "ok"
    assert cli.reports == []
    assert "light query answered with a full transcript scan" in caplog.text
    assert "light query ok" not in caplog.text


async def test_an_incomplete_reply_reads_the_report_and_says_why(cli, caplog) -> None:
    reply = _reply()
    del reply["rate_limits"]["model_scoped"]
    reply["account_email"] = "someone" + "@" + "example.com"
    fetch = cli(ANSWERS, reply)

    with caplog.at_level(logging.INFO, logger=cu.log.name):
        snap = await fetch()
        await fetch()

    assert snap["status"] == "ok"
    assert [w["usedPercent"] for w in snap["windows"]] == [61.0, 63.0, 35.0]
    assert "reading /usage: no per-model list in the answer" in caplog.text
    assert "example.com" not in caplog.text
    # One odd answer says nothing about the next read, or the next account's.
    assert len(cli.pids) == 2


@pytest.mark.parametrize("script, reason", [
    (REFUSES, "the CLI refused the request"),
    (EXITS, "the CLI ended without answering"),
    (UNKNOWN_OPTION, "the CLI ended without answering"),
    (HANGS, "no answer in 1s"),
], ids=["refuses", "exits", "unknown option", "hangs"])
async def test_a_cli_that_cannot_answer_reads_the_report_and_is_left_alone(
    cli, caplog, monkeypatch, script: str, reason: str
) -> None:
    monkeypatch.setattr(cu, "LIGHT_USAGE_TIMEOUT_S", 1.0 if script is HANGS else 30.0)
    fetch = cli(script)

    with caplog.at_level(logging.INFO, logger=cu.log.name):
        first = await fetch()
        second = await fetch()

    assert first["status"] == second["status"] == "ok"
    assert len(cli.reports) == 2
    # An exit can break the pipe before the reply is waited for.
    assert reason in caplog.text or (script in (EXITS, UNKNOWN_OPTION) and "the exchange failed" in caplog.text)
    assert "light query skipped" in caplog.text
    assert "secret-looking" not in caplog.text
    assert len(cli.pids) == 1
    assert await _gone(cli.pids[0])


async def test_the_light_query_is_tried_again_after_the_wait(cli, monkeypatch) -> None:
    monkeypatch.setattr(cu, "LIGHT_USAGE_RETRY_S", 0.0)
    fetch = cli(REFUSES)

    await fetch()
    await fetch()

    assert len(cli.pids) == 2


async def test_a_dead_login_still_reads_expired(cli, monkeypatch) -> None:
    async def dead(binary, config_dir=None):
        return "Login expired · Please run /login\n"

    fetch = cli(ANSWERS, {"rate_limits_available": False, "rate_limits": None, "behaviors": None})
    monkeypatch.setattr(cu, "read_usage_panel", dead)

    assert (await fetch())["status"] == "expired"


async def test_an_abandoned_read_leaves_no_cli_behind(cli) -> None:
    task = asyncio.create_task(cli(HANGS)())
    for _ in range(100):
        if cli.pids:
            break
        await asyncio.sleep(0.05)
    assert cli.pids, "the CLI never started"

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert await _gone(cli.pids[0])
    assert cli.reports == []


async def test_each_account_is_asked_in_its_own_folder(monkeypatch, tmp_path) -> None:
    asked: list[str | None] = []

    async def read(binary, config_dir=None):
        asked.append(config_dir)
        return _reply()

    monkeypatch.setattr(ai_chat_cli_engine, "resolve_cli_binary", lambda name: "/bin/claude")
    monkeypatch.setattr(cu, "read_light_usage", read)

    await _REAL_FETCH(tmp_path, "/acct/a")
    await _REAL_FETCH(tmp_path, "/acct/b")

    assert asked == ["/acct/a", "/acct/b"]


@pytest.mark.parametrize("folder", [None, "/acct/a"], ids=["home account", "account folder"])
async def test_both_reads_ask_as_the_same_account(monkeypatch, folder) -> None:
    """The same folder, environment and binary: only the arguments differ."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/inherited")
    calls: list[tuple] = []

    async def create(*argv, **kwargs):
        calls.append((argv[0], kwargs["env"], kwargs.get("cwd"), kwargs["start_new_session"]))
        raise OSError("not started")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)

    with pytest.raises(cu.LightUsageError):
        await cu.read_light_usage("/bin/claude", folder)
    with pytest.raises(OSError):
        await cu.read_usage_panel("/bin/claude", folder)

    assert calls[0] == calls[1]
    assert calls[0][1].get("CLAUDE_CONFIG_DIR") == folder
    assert "ANTHROPIC_API_KEY" not in calls[0][1]
