"""Guard's skill check: ask before an agent runs what a flagged skill ships.

Its own switch under Guard (``store.skill_checks_enabled``). While it is off,
nothing here runs and every decision is exactly what it was without it. On, it
adds three rules, each of which asks on this computer:

- ``skill-script``: a command runs, or works on, a file of an installed skill
  in which the scan found something of high risk, or a file the scan could not
  check, and which the user has not marked as reviewed (skill_scan_state).
  Only reading a skill never asks; writing what was read to a file does.
- ``powershell-download-exec``: PowerShell runs what it downloads.
- ``secret-env-upload``: a secret variable goes into a request to another
  machine, as part of the address or the body.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from typing import Any

from .. import skill_scan
from .classify import SHELL_TOOLS, Verdict, _tool_command, _worse, classify, only_reads, prompt_subjects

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


#: What hides which file a command uses: expansion, loops, text run as code.
_OPAQUE_RE = re.compile(r"[`{}*?\[\]$]|<<|<\(|\s-[ce]\b|\b(?:for|while|until|eval|xargs|source)\b")
MAX_FOLLOWED = 20_000


def mentions(command: str, cwd: str) -> list[str]:
    """Every path written in a command whose use of files cannot be followed,
    as a glob; none for one that can be, or that only reads. This is the net
    under ``touched``: a shell has more ways to run a file than can be listed."""
    home = os.path.expanduser("~")
    text = re.sub(r"\$\{HOME\}|\$HOME\b", lambda _: home, command)
    if len(text) <= MAX_FOLLOWED and (not _OPAQUE_RE.search(text) or only_reads(text)):
        return []
    text = re.sub(r"\$?\{[^{}\s]*\}|\$\w+", "*", re.sub(r"[\"'\\]", "", text))
    words = {w for w in re.split(r"[\s;|&<>()`=]+", text) if "/" in w}
    return [os.path.normpath(os.path.join(cwd, os.path.expanduser(w))) for w in sorted(words)]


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
    written: list[str] = []
    rules: dict[str, str] = {}
    for command in commands:
        classify(name, {**tool_input, "command": command}, cwd=cwd, workspace=workspace, touched=touched)
        shell = name in SHELL_TOOLS or name.startswith("mcp__")
        if shell:
            written += mentions(command, cwd)
        low = command.lower()
        powershell = name == "powershell" or tool_input.get("dialect") == "powershell" or name.startswith("mcp__") \
            or "powershell" in low or "pwsh" in low
        if shell and powershell and skill_scan.downloads_and_runs(command):
            rules["powershell-download-exec"] = "PowerShell runs what it downloads"
        if shell and skill_scan.sends_secret(command):
            rules["secret-env-upload"] = "sends a secret variable to an outside web address"
    hit = skill_scan_state.flagged(_skills_store(), tuple(dict.fromkeys(touched)), written)
    if hit is not None:
        folder, reason = hit
        rules["skill-script"] = f"runs files of the skill {folder.name}, which {reason}"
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
