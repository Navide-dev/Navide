"""Scan results for the skills Navide lists, and which ones the user reviewed.

A review is bound to the content hash the user was shown: the same content is
not raised again, and any edit to it is. Reviews stay in navide.db on this
machine and are never synced (another device's copy may differ).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from . import skill_scan
from .skills_store import SKILL_FILE, SkillConflictError, SkillNotFoundError

log = logging.getLogger(__name__)

KV_REVIEWED = "skills.scan_reviewed"
MAX_REVIEWED = 1000
_lock = threading.Lock()


def _db() -> Any:
    from . import app

    return app.database


def _reviewed() -> dict[str, str]:
    raw = _db().kv_get(KV_REVIEWED, {})
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(raw, dict) else {}


def _folders(store: Any) -> list[Path]:
    """The real folder of every skill the Skills page lists, once each."""
    return list(_listed(store))


def _listed(store: Any) -> dict[Path, list[str]]:
    """Each skill's real folder, with the paths the Skills page knows it by."""
    from . import native_skills

    folders: dict[Path, list[str]] = {}
    entries: list[Path] = []
    try:
        entries = sorted(store.root.iterdir())
    except OSError:
        pass
    for entry in [*entries, *(Path(s.real_path) for s in native_skills.scan())]:
        try:
            real = entry.resolve()
            if (real / SKILL_FILE).is_file():
                folders.setdefault(real, []).append(str(entry))
        except OSError:
            continue
    return folders


def _state(folder: Path, scan: skill_scan.Scan, reviewed: dict[str, str]) -> dict[str, Any]:
    known = reviewed.get(str(folder))
    return {
        "real_path": str(folder),
        **scan.as_dict(),
        "reviewed": known == scan.digest,
        # Reviewed once, and edited since.
        "changed": known is not None and known != scan.digest,
    }


def scan_all(store: Any) -> list[dict[str, Any]]:
    reviewed = _reviewed()
    out = []
    for folder, paths in _listed(store).items():
        try:
            out.append({**_state(folder, skill_scan.scan_directory(folder), reviewed), "paths": paths})
        except OSError as err:
            log.warning("could not scan skill %s: %s", folder, err)
    return out


def _folder(store: Any, real_path: str) -> Path:
    """Only a skill Navide lists; an arbitrary path is refused."""
    for folder in _folders(store):
        if str(folder) == real_path:
            return folder
    raise SkillNotFoundError("this skill is not in the current list")


def mark_reviewed(store: Any, real_path: str, digest: str) -> dict[str, Any]:
    folder = _folder(store, real_path)
    scan = skill_scan.scan_directory(folder)
    if scan.digest != digest:
        raise SkillConflictError("the skill changed after it was shown")
    with _lock:
        reviewed = _reviewed()
        reviewed.pop(real_path, None)
        reviewed[real_path] = digest
        reviewed = dict(list(reviewed.items())[-MAX_REVIEWED:])
        _db().kv_set(KV_REVIEWED, reviewed, now=int(time.time()))
    return _state(folder, scan, reviewed)


def read_file(store: Any, real_path: str, relative: str) -> dict[str, Any]:
    folder = _folder(store, real_path)
    try:
        return {"path": relative, **skill_scan.read_view(folder, relative)}
    except OSError as err:
        raise SkillNotFoundError(f"could not read {relative}") from err


def flagged(store: Any, paths: tuple[str, ...]) -> tuple[Path, str] | None:
    """The first listed skill that ``paths`` touch and the user should be asked
    about, with the reason: it has a high finding, or the file touched was not
    checked to the end, and in either case it is not marked as reviewed. A file
    the digest does not cover is asked about even then."""
    if not paths:
        return None
    fold = os.path.normcase if os.name == "nt" else str.lower
    real = [fold(os.path.realpath(p)) for p in paths]
    reviewed: dict[str, str] | None = None
    for folder in _folders(store):
        prefix = fold(str(folder))
        inside = [p for p in real if p == prefix or p.startswith(prefix + os.sep)]
        if not inside:
            continue
        scan = skill_scan.scan_directory(folder)
        files = [p[len(prefix) + 1:].replace(os.sep, "/") for p in inside if os.path.isfile(p)]
        checked, covered = ({fold(f).replace(os.sep, "/") for f in names} for names in (scan.checked, scan.covered))
        unchecked = next((f for f in files if f not in checked), "")
        if not scan.high and not unchecked:
            continue
        reviewed = _reviewed() if reviewed is None else reviewed
        if reviewed.get(str(folder)) == scan.digest:
            unchecked = next((f for f in files if f not in covered), "")
            if not unchecked:
                continue
        elif scan.high:
            first = next(f for f in scan.findings if f.level == skill_scan.HIGH)
            where = f"{first.path}:{first.line}" if first.line else first.path
            return folder, f"{skill_scan.SUMMARY[first.rule]} ({where})"
        return folder, f"has a file that was not checked ({unchecked})"
    return None
