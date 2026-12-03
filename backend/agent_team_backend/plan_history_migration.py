"""Hand the filesystem-driven plan snapshots over to the Plans plugin, safely.

The version history does not move: it stays in ``<plans dir>/.history/`` in the
format :mod:`navide_plugin_sdk.plan_versions` reads and writes, which the Plans
backend already uses for its own writes. So the migration rewrites nothing. It
checks, per workspace, that every history directory the plugin would take over
is one it can read (no symbolic link in the way, every version file readable),
and logs what it found. Older stage snapshots without an ``index.jsonl`` line
are left exactly as they are: retention treats them as permanent, and adding a
line would change that.

Core stops its own snapshots for a workspace only when the running first-party
Plans package claims ``plans.history`` *and* the check passed. A failed check
keeps core snapshotting the old way. The check is read-only, so it can run any
number of times; a success is remembered for the life of the process, a
failure is retried after :data:`RETRY_AFTER_S`.

The same check also runs once when a workspace opens (:func:`survey_on_open`),
in the background and only to log statistics, so the state of existing
histories is known before any Plans package takes them over.
"""

from __future__ import annotations

import logging
import os
import stat
import threading
import time
from pathlib import Path
from typing import Any

from navide_plugin_sdk import plan_history, plan_versions

log = logging.getLogger("agent_team_backend.plan_history_migration")

#: How long a failed check stands before the next plans change retries it.
RETRY_AFTER_S = 600.0

_lock = threading.Lock()
#: workspace path -> (passed, monotonic time of the check)
_results: dict[str, tuple[bool, float]] = {}
#: Workspaces surveyed at open in this backend process (survey_on_open).
_surveyed: set[str] = set()


def plugin_owns_history(workspace_path: str) -> bool:
    """Whether the Plans plugin, not core, records this workspace's snapshots."""
    from . import app

    if not app.plans_handoff_claimed("plans.history"):
        return False
    return ensure_migrated(workspace_path)


def ensure_migrated(workspace_path: str) -> bool:
    """Run the check unless it already passed (or failed recently); its result."""
    now = time.monotonic()
    with _lock:
        cached = _results.get(workspace_path)
        if cached is not None and (cached[0] or now - cached[1] < RETRY_AFTER_S):
            return cached[0]
    try:
        summary = check_history(workspace_path)
    except Exception as err:  # noqa: BLE001 — a failed check must only keep the old path
        log.warning(
            "plan history migration failed for %s: %s; core keeps recording snapshots",
            workspace_path, err,
        )
        passed = False
    else:
        passed = summary["unreadable"] == 0
        log.info(
            "plan history migration %s for %s: dirs=%d versions=%d indexed=%d legacy=%d unreadable=%d%s",
            "passed" if passed else "failed",
            workspace_path,
            summary["dirs"],
            summary["versions"],
            summary["indexed"],
            summary["legacy"],
            summary["unreadable"],
            "" if passed else "; core keeps recording snapshots",
        )
    with _lock:
        _results[workspace_path] = (passed, now)
    return passed


def survey_on_open(workspace_path: str) -> None:
    """Workspace registration funnel: run the same read-only check once per
    workspace per backend process, on a background thread, to gather how the
    existing histories look before any handoff. It only logs; it never decides
    the handoff (:func:`ensure_migrated` does) and never touches the core
    snapshots."""
    if not workspace_path:
        return
    with _lock:
        if workspace_path in _surveyed:
            return
        _surveyed.add(workspace_path)
    _start(workspace_path)


def _start(workspace_path: str) -> None:
    threading.Thread(
        target=_survey, args=(workspace_path,), name="plan-history-survey", daemon=True,
    ).start()


def _survey(workspace_path: str) -> None:
    try:
        summary = check_history(workspace_path)
    except Exception as err:  # noqa: BLE001 — a survey only ever logs
        log.warning("plan history survey failed for %s: %s", workspace_path, err)
        return
    if summary["dirs"] == 0 and summary["unreadable"] == 0:
        return  # no history in this workspace: nothing to report
    log.info(
        "plan history survey for %s: %s dirs=%d versions=%d indexed=%d legacy=%d unreadable=%d",
        workspace_path,
        "readable" if summary["unreadable"] == 0 else "not readable",
        summary["dirs"],
        summary["versions"],
        summary["indexed"],
        summary["legacy"],
        summary["unreadable"],
    )


def check_history(workspace_path: str) -> dict[str, Any]:
    """Read-only survey of every plan history directory in the workspace.

    Nothing is followed: a symbolic link at any level (the nested root,
    ``.agent-team``, ``plans``, ``.history``, a plan's directory, its index or
    a version file) or anything that is not a regular file or directory counts
    as unreadable and is not entered or opened, so a workspace cannot point
    the check outside itself or block it on a FIFO."""
    root = Path(workspace_path)
    summary = {"dirs": 0, "versions": 0, "indexed": 0, "legacy": 0, "unreadable": 0}
    for rel_root in ["", *plan_history.find_nested_plan_roots(root)]:
        history = _history_dir(root, rel_root, summary)
        if history is None:
            continue
        for child in sorted(history.iterdir()):
            kind = _kind(child)
            if kind == "dir":
                _check_plan_dir(child, summary)
            elif kind != "file":
                summary["unreadable"] += 1
    return summary


def _kind(path: Path) -> str:
    """``dir``, ``file``, ``missing`` or ``other`` (a link, FIFO, device...), by lstat."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "other"
    if stat.S_ISDIR(mode):
        return "dir"
    if stat.S_ISREG(mode):
        return "file"
    return "other"


def _history_dir(root: Path, rel_root: str, summary: dict[str, int]) -> Path | None:
    """``<root>/<rel_root>/.agent-team/plans/.history`` when every level is a
    real directory; ``None`` when one is missing, and ``None`` counted as
    unreadable when one is anything else."""
    path = root
    levels = [*Path(rel_root).parts, plan_history.PROJECT_DIR_NAME, plan_history._PLANS_DIR_NAME, plan_versions.HISTORY_DIR_NAME]
    for level in levels:
        path = path / level
        kind = _kind(path)
        if kind == "missing":
            return None
        if kind != "dir":
            summary["unreadable"] += 1
            return None
    return path


def _check_plan_dir(history_dir: Path, summary: dict[str, int]) -> None:
    summary["dirs"] += 1
    index = history_dir / plan_versions.INDEX_NAME
    index_kind = _kind(index)
    if index_kind not in ("missing", "file"):
        summary["unreadable"] += 1
    entries = plan_versions.read_index(history_dir) if index_kind == "file" else {}
    for child in history_dir.iterdir():
        if plan_versions.SNAPSHOT_NAME_RE.fullmatch(child.name) is None:
            continue
        summary["versions"] += 1
        if _kind(child) != "file" or not _openable(child):
            summary["unreadable"] += 1
            continue
        summary["indexed" if child.name in entries else "legacy"] += 1


def _openable(path: Path) -> bool:
    """Whether a regular file opens for reading, without following a link."""
    try:
        fd = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0),
        )
    except OSError:
        return False
    os.close(fd)
    return True


def _reset_for_tests() -> None:
    with _lock:
        _results.clear()
        _surveyed.clear()
