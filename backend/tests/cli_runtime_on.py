"""``pytest -p tests.cli_runtime_on``: run a suite with the Rust CLI runtime switch on.

Every registered vendor's reader class has its three record calls routed the
way ``cli_runtime.wrap`` routes a production reader, and the switch is turned
on, so the readers tests build directly (``QwenLogReader()``) answer through
the ``navide-cli-runtime`` process too. Vendors the runtime does not observe
(every CLI but qwen), and any call it cannot answer, stay on Python exactly as
in production.

A routed call that ends on Python would pass every test while proving nothing
about the runtime, so the run counts each call's outcome per CLI, prints the
counts at the end, and fails when a call fell back on a fault (a process that
died or stalled, an error answer), when a call declined a store (no
declaration on this build declines one), or when the runtime answered none of
the calls of a CLI the built process says it observes (its ``observes``
answer, asked of the binary directly), so a selection whose every call of
such a CLI is one the declaration hands to Python fails too: a selection run
with this plugin must include a call the runtime answers.

The runtime is built from the checkout's source first
(``tests/cli_runtime_build.py``); a run that cannot build it is an error, not
a skip.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

#: The stores the runtime declines by declaration (``Error::Unsupported``),
#: so that main's reader reads them and logs what it logs, with the reason. A
#: CLI that is not listed here must never decline; qwen's declaration declines
#: nothing, so the list is empty.
EXPECTED_UNSUPPORTED: dict[str, str] = {}

#: The CLIs the built process observes, from its own handshake answer: not
#: through the seam, so a seam that hands every call to Python still fails.
OBSERVED: set[str] = set()


def _route(cls: type) -> None:
    from agent_team_backend import cli_runtime

    for name, route in cli_runtime.ROUTES:
        original = cls.__dict__.get(name) or getattr(cls, name)

        def routed(self: Any, *args: Any, _original=original, _route=route, **kwargs: Any) -> Any:
            return _route(self, lambda *a, **k: _original(self, *a, **k), *args, **kwargs)

        setattr(cls, name, routed)


@pytest.hookimpl(trylast=True)
def pytest_configure(config: pytest.Config) -> None:
    from agent_team_backend import cli_runtime
    from agent_team_backend.cli_vendors.registry import VENDORS
    from tests import cli_runtime_build

    try:
        exe = cli_runtime_build.binary()
    except (pytest.skip.Exception, pytest.fail.Exception) as stopped:
        # A suite run with the switch on and nothing to switch to proves nothing.
        raise pytest.UsageError(f"cli_runtime_on needs navide-cli-runtime built from source: {stopped}") from None
    # A process that fails, stalls or prints something else is a setup error,
    # as a failed build is.
    try:
        asked = subprocess.run([str(exe), "serve"], input='{"id": 1, "op": "observes"}\n', capture_output=True,
                               text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as failed:
        raise pytest.UsageError(f"cli_runtime_on: navide-cli-runtime's handshake did not run: {failed}") from None
    observes = None
    if asked.returncode == 0:
        try:
            observes = json.loads(asked.stdout)["result"]
        except (ValueError, LookupError, TypeError):
            pass
    if not isinstance(observes, dict):
        raise pytest.UsageError(
            f"cli_runtime_on: navide-cli-runtime did not answer its handshake: exit status {asked.returncode}, "
            f"stdout {asked.stdout[:400]!r}, stderr {asked.stderr[-400:]!r}"
        )
    OBSERVED.update(key for key in observes if key != cli_runtime.RUNTIME_KEY)
    seen: set[type] = set()
    for spec in VENDORS.values():
        if spec.make_log_reader is None:
            continue
        cls = type(spec.make_log_reader())
        if cls not in seen:
            seen.add(cls)
            _route(cls)
    cli_runtime.reset_counts()
    cli_runtime.apply(True)


def unexpected(calls: dict[str, dict[str, int]]) -> list[str]:
    """Why the counted calls are not all the runtime's own answers."""
    problems = []
    for vendor, counts in sorted(calls.items()):
        if counts["fallback"]:
            problems.append(f"{vendor}: {counts['fallback']} call(s) fell back to Python on a fault")
        if counts["unsupported"] and vendor not in EXPECTED_UNSUPPORTED:
            problems.append(f"{vendor}: {counts['unsupported']} call(s) declined a store, which no declaration expects")
        if vendor in OBSERVED and not counts["rust"] and any(counts.values()):
            problems.append(
                f"{vendor}: the runtime answered none of the CLI's {sum(counts.values())} call(s); a selection run "
                "with this plugin must include a call the runtime answers"
            )
    return problems


def pytest_terminal_summary(terminalreporter: Any, exitstatus: int, config: pytest.Config) -> None:
    from agent_team_backend import cli_runtime

    calls = cli_runtime.status()["calls"]
    terminalreporter.section("Rust CLI runtime: who answered the routed reader calls")
    if not calls:
        terminalreporter.write_line("no routed call reached an observed CLI")
    for vendor, counts in calls.items():
        note = f"  ({EXPECTED_UNSUPPORTED[vendor]})" if counts["unsupported"] and vendor in EXPECTED_UNSUPPORTED else ""
        terminalreporter.write_line(
            f"{vendor:12} rust={counts['rust']:<6} unsupported={counts['unsupported']:<4} "
            f"unreadable={counts['unreadable']:<4} python={counts['python']:<4} deferred={counts['deferred']:<4} "
            f"fallback={counts['fallback']}{note}"
        )
    for problem in unexpected(calls):
        terminalreporter.write_line(f"UNEXPECTED {problem}", red=True)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    from agent_team_backend import cli_runtime

    if unexpected(cli_runtime.status()["calls"]) and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
