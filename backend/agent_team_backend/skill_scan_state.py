"""Scan results for the skills Navide lists, and which ones the user reviewed.

A review is bound to the content hash the user was shown: the same content is
not raised again, and any edit to it is. Reviews stay in navide.db on this
machine and are never synced (another device's copy may differ).
"""

from __future__ import annotations

import fnmatch
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from . import osplat, skill_scan
from .skills_store import SKILL_FILE, SkillConflictError, SkillNotFoundError, shipped_compiled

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


def _scan(folder: Path) -> skill_scan.Scan:
    return skill_scan.scan_directory(folder, shipped_compiled(folder))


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
            out.append({**_state(folder, _scan(folder), reviewed), "paths": paths})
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
    scan = _scan(folder)
    if scan.digest != digest:
        raise SkillConflictError("the skill changed after it was shown")
    with _lock:
        reviewed = _reviewed()
        reviewed.pop(real_path, None)
        reviewed[real_path] = digest
        reviewed = dict(list(reviewed.items())[-MAX_REVIEWED:])
        _db().kv_set(KV_REVIEWED, reviewed, now=int(time.time()))
    return _state(folder, scan, reviewed)


def forget_review(folder: Path) -> None:
    """A skill was installed here: a review of what was here before is over,
    whatever the digest leaves out (compiled files) included."""
    with _lock:
        reviewed = _reviewed()
        if reviewed.pop(str(folder.resolve()), None) is not None:
            _db().kv_set(KV_REVIEWED, reviewed, now=int(time.time()))


def read_file(store: Any, real_path: str, relative: str) -> dict[str, Any]:
    folder = _folder(store, real_path)
    try:
        return {"path": relative, **skill_scan.read_view(folder, relative)}
    except OSError as err:
        raise SkillNotFoundError(f"could not read {relative}") from err


def flagged(store: Any, paths: tuple[str, ...], patterns: Iterable[str] = ()) -> tuple[Path, str] | None:
    """The first listed skill that ``paths`` touch and the user should be asked
    about, with the reason: it has a high finding or a file that was not checked
    to the end, and in either case it is not marked as reviewed. A file the
    digest does not cover is asked about even then. ``patterns``: globs of
    paths a command may touch; one that reaches into a skill touches it."""
    globs = [_parts(p) for p in patterns]
    if not paths and not globs:
        return None
    fold = os.path.normcase if osplat.platform_id == "win32" else str.lower
    # As the path resolves, and as it is written once its folder is resolved:
    # a link in a skill leads out of it, and is still the skill's.
    places = {place for p in paths for place in _places(p)}
    reviewed: dict[str, str] | None = None
    for folder, listed in _listed(store).items():
        prefix = str(folder)
        inside = [p for p in places if fold(p) == fold(prefix) or fold(p).startswith(fold(prefix) + os.sep)]
        if not inside and not any(_reaches(g, _parts(name)) for g in globs for name in (prefix, *listed)):
            continue
        scan = _scan(folder)
        covered = {fold(f) for f in scan.covered}
        # Not in the digest, and not below a link that is.
        unknown = next((
            rel for p in inside if os.path.isfile(p)
            if skill_scan.ignored(rel := p[len(prefix) + 1:].replace(os.sep, "/"))
            or not any(fold(part) in covered for part in _ancestry(rel))
        ), "")
        if not scan.high and not scan.partial and not unknown:
            continue
        reviewed = _reviewed() if reviewed is None else reviewed
        if reviewed.get(str(folder)) == scan.digest:
            if not unknown:
                continue
        elif scan.high:
            first = next(f for f in scan.findings if f.level == skill_scan.HIGH)
            where = f"{first.path}:{first.line}" if first.line else first.path
            return folder, f"{skill_scan.SUMMARY[first.rule]} ({where})"
        compiled = (f.path for f in scan.findings if f.rule == "compiled-files")
        name = unknown or next(compiled, "") or min(scan.covered - scan.checked, default="")
        return folder, "has a file that was not checked" + (f" ({name})" if name else "")
    return None


def _parts(path: str) -> list[str]:
    return path.replace(os.sep, "/").lower().split("/")


def _reaches(pattern: list[str], folder: list[str]) -> bool:
    """Whether a glob, part by part, can name the folder or something in it."""
    for i, part in enumerate(folder):
        if i >= len(pattern):
            return False
        if "**" in pattern[i]:
            return True
        if not fnmatch.fnmatchcase(part, pattern[i]):
            return False
    return True


def _places(path: str) -> list[str]:
    out = [os.path.realpath(path)]
    head, tail = os.path.abspath(path), ""
    while (parent := os.path.dirname(head)) != head:
        tail = os.path.join(os.path.basename(head), tail) if tail else os.path.basename(head)
        head = parent
        out.append(os.path.join(os.path.realpath(head), tail))
    return out


def _ancestry(relative: str) -> list[str]:
    parts = relative.split("/")
    return ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]
