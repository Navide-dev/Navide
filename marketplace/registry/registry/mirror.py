"""The list of package blobs verified on the public mirror.

A text file, one `<package_key> <sha256>` pair per line (blank lines and
`#` comments ignored), written by whoever copied the blobs and checked their
digests. A public download redirects only for a key listed here with the
digest the registry holds. The file is read at startup and again whenever
its mtime or size changes. A missing, unreadable or malformed file lists
nothing, so every download streams from storage, and logs one warning per
change of the file.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from pathlib import Path

_log = logging.getLogger(__name__)
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_UNREAD = object()


class MirrorManifest:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._stamp: object = _UNREAD
        self._digests: dict[str, str] = {}
        self._current()

    def digest_for(self, package_key: str) -> str | None:
        """The verified digest of a mirrored blob, or None when not listed."""
        return self._current().get(package_key)

    def _current(self) -> dict[str, str]:
        try:
            stat = os.stat(self._path)
            stamp: tuple[int, int] | None = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            stamp = None
        with self._lock:
            if stamp != self._stamp:
                self._stamp = stamp
                self._digests = self._load() if stamp is not None else {}
                if stamp is None:
                    _log.warning("mirror manifest %s is missing; downloads stream", self._path)
            return self._digests

    def _load(self) -> dict[str, str]:
        try:
            text = self._path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            _log.warning("mirror manifest %s is unreadable (%s); downloads stream", self._path, exc)
            return {}
        digests: dict[str, str] = {}
        for number, line in enumerate(text.splitlines(), start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) != 2 or not _DIGEST.match(parts[1].lower()):
                _log.warning(
                    "mirror manifest %s line %d is not '<package_key> <sha256>'; downloads stream",
                    self._path,
                    number,
                )
                return {}
            digests[parts[0]] = parts[1].lower()
        _log.info("mirror manifest %s lists %d packages", self._path, len(digests))
        return digests
