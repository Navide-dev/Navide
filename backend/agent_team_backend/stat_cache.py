"""Per-file memo of a small file's parsed contents, keyed on its stat.

For secrets read on hot paths (the hook header on every hook request, the
device key on every network snapshot): reading, decoding and parsing them on
the event loop each time sat in its stall stacks under swap pressure. A stat
is still made per call, so a file replaced, rewritten or re-permissioned is
read again on the next call.

Memory only: nothing here is written anywhere or logged.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Callable, TypeVar

T = TypeVar("T")

_lock = threading.Lock()
_entries: dict[tuple[str, str], tuple[tuple[int, int, int, int], Any]] = {}


def load(kind: str, path: Path, loader: Callable[[], T]) -> T:
    """``loader()``'s answer for ``path``, reused while the file's inode, size,
    mtime and mode are unchanged. A path that cannot be stat'ed is never
    cached: the loader runs and handles the absence its own way."""
    key = (kind, str(path))
    try:
        st = os.stat(path)
    except OSError:
        with _lock:
            _entries.pop(key, None)
        return loader()
    signature = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode)
    with _lock:
        hit = _entries.get(key)
    if hit is not None and hit[0] == signature:
        return hit[1]
    value = loader()
    with _lock:
        # Stored under the signature seen before the read: if the file changed
        # in between, the next call sees a different stat and reads again.
        _entries[key] = (signature, value)
    return value


def clear() -> None:
    with _lock:
        _entries.clear()
