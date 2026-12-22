"""Guard's skill check: ask before an agent runs what a flagged skill ships.

Its own switch under Guard (``store.skill_checks_enabled``). While it is off,
nothing here runs and every decision is exactly what it was without it. On, it
adds three rules, each of which asks on this computer:

- ``skill-script``: a command runs, or works on, a file of an installed skill
  in which the scan found something of high risk and which the user has not
  marked as reviewed (skill_scan_state). Only reading a skill never asks.
- ``powershell-download-exec``: PowerShell runs what it downloads.
- ``secret-env-upload``: a secret variable goes into a request to another
  machine, as part of the address or the body.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from .. import skill_scan
from .classify import SHELL_TOOLS, Verdict, _tool_command, _worse, classify, prompt_subjects

log = logging.getLogger(__name__)

RULE_IDS = ("skill-script", "powershell-download-exec", "secret-env-upload")
_warmed = threading.Event()


def _skills_store() -> Any:
    from .. import app

    return app.skills_store


def warm() -> None:
    """Scan every listed skill once in the background, so that the first
    command that touches one is not held up by it."""
    if _warmed.is_set():
        return
    _warmed.set()

    def run() -> None:
        from .. import skill_scan_state

        try:
            skill_scan_state.scan_all(_skills_store())
        except Exception:  # noqa: BLE001 - the check scans on demand anyway
            log.warning("guard: could not scan the skills ahead of time", exc_info=True)

    threading.Thread(target=run, name="skill-scan-warm", daemon=True).start()


def check(tool: str, tool_input: dict, *, cwd: str, workspace: str) -> Verdict | None:
    """The three rules' verdict on one tool call, or None."""
    from .. import skill_scan_state

    name = (tool or "").strip().lower()
    if name == "prompt":
        commands = prompt_subjects(str(tool_input.get("text") or ""))
        name, cwd = "shell", workspace
    else:
        command = _tool_command(tool_input)
        commands = [command] if command else []
    touched: list[str] = []
    rules: dict[str, str] = {}
    for command in commands:
        classify(name, {**tool_input, "command": command}, cwd=cwd, workspace=workspace, touched=touched)
        shell = name in SHELL_TOOLS or name.startswith("mcp__")
        low = command.lower()
        powershell = name == "powershell" or tool_input.get("dialect") == "powershell" or name.startswith("mcp__") \
            or "powershell" in low or "pwsh" in low
        if shell and powershell and skill_scan.downloads_and_runs(command):
            rules["powershell-download-exec"] = "PowerShell runs what it downloads"
        if shell and skill_scan.sends_secret(command):
            rules["secret-env-upload"] = "puts a secret variable into a request to another machine"
    hit = skill_scan_state.flagged(_skills_store(), tuple(dict.fromkeys(touched)))
    if hit is not None:
        folder, scan = hit
        first = next(f for f in scan.findings if f.level == skill_scan.HIGH)
        where = f"{first.path}:{first.line}" if first.line else first.path
        rules["skill-script"] = (
            f"runs files of the skill {folder.name}, which {skill_scan.SUMMARY[first.rule]} ({where})"
        )
    if not rules:
        return None
    ordered = [r for r in RULE_IDS if r in rules]
    return Verdict("critical", tuple(ordered), tuple(rules[r] for r in ordered), True)


def extend(store: Any, verdict: Verdict, tool: str, tool_input: dict, *, cwd: str, workspace: str) -> Verdict:
    """``verdict`` with this check's own added, when Guard and the check are
    both on. An error here leaves Guard's verdict as it was."""
    if not (store.enabled() and store.skill_checks_enabled()):
        return verdict
    try:
        warm()
        added = check(tool, tool_input, cwd=cwd, workspace=workspace)
    except Exception:  # noqa: BLE001
        log.warning("guard: skill check failed; the other rules stand", exc_info=True)
        return verdict
    return _worse(verdict, added) if added else verdict
