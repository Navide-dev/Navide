"""Images attached to a prompt, for the Formatted view's thumbnails.

A CLI log names an attached image by a local path (codex's local_images) or
carries it inline as base64 (claude's image blocks, codex's data URLs). An
inline one is written once to this machine's app data dir, named by its
hash, so every image step can point at a file. Nothing here leaves the
machine: `rich.image` reads back only a path a reader named this way, and
only into the window that asked.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import threading
from collections import OrderedDict
from pathlib import Path

#: An image larger than this is shown as its label only.
IMAGE_MAX_BYTES = 10 * 1024 * 1024
#: Paths the readers named, the only ones `rich.image` will read.
_KNOWN_MAX = 2000

_TYPES = {
    "image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg",
    "image/gif": "gif", "image/webp": "webp",
}
_MEDIA = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
_DATA_URL = re.compile(r"^data:(image/[a-z+.-]+);base64,(.*)$", re.IGNORECASE | re.DOTALL)

_known: "OrderedDict[str, None]" = OrderedDict()
_lock = threading.Lock()


def remember(path: str) -> str:
    """Let `rich.image` read ``path``; returns it."""
    with _lock:
        _known[path] = None
        _known.move_to_end(path)
        while len(_known) > _KNOWN_MAX:
            _known.popitem(last=False)
    return path


def _cache_dir() -> Path:
    from ..applog import app_data_dir

    return app_data_dir() / "rich-images"


def store_inline(media_type: str, data: str) -> str:
    """Write a base64 image to the cache once; its path, or "" when it is
    not an image this view shows (unknown type, malformed, too large)."""
    ext = _TYPES.get(str(media_type or "").lower())
    if not ext or not isinstance(data, str) or len(data) > IMAGE_MAX_BYTES * 4 // 3 + 4:
        return ""
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        return ""
    if not raw or len(raw) > IMAGE_MAX_BYTES:
        return ""
    folder = _cache_dir()
    path = folder / f"{hashlib.sha256(raw).hexdigest()}.{ext}"
    try:
        if not path.exists():
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
            os.replace(tmp, path)
    except OSError:
        return ""
    return str(path)


def store_data_url(url: str) -> str:
    """A `data:image/...;base64,` URL written to the cache, as store_inline."""
    m = _DATA_URL.match(str(url or ""))
    return store_inline(m.group(1), m.group(2)) if m else ""


def read(path: str) -> dict:
    """An image a reader named, as a data URL for an <img>."""
    with _lock:
        known = path in _known
    if not known:
        return {"ok": False, "error": "unknown-image"}
    media = _MEDIA.get(Path(path).suffix.lower().lstrip("."))
    if not media:
        return {"ok": False, "error": "not-an-image"}
    try:
        p = Path(path)
        if not p.is_file() or p.stat().st_size > IMAGE_MAX_BYTES:
            return {"ok": False, "error": "file-missing"}
        raw = p.read_bytes()
    except OSError:
        return {"ok": False, "error": "file-missing"}
    return {"ok": True, "data_url": f"data:{media};base64,{base64.b64encode(raw).decode('ascii')}"}
