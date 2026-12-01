"""``--prewarm``: have Windows Defender check the backend's native files before
the backend needs them.

Measured on a Windows 11 arm64 VM (the 0.2.52 cold-start work): the first
time each .pyd/.dll is mapped as an image, Defender holds the load for its
TrustCheck (up to 3.3 s a file, 29 s across the .pyd files), and the backend's
imports map them one after another, so the first start after an install or an
update waited about 34 s for its first log line. The verdict is cached: later
starts pay none of it. Mapping a file with DONT_RESOLVE_DLL_REFERENCES gets
that verdict cached, and runs no DllMain and resolves no imports, so no code
of the file runs (LOAD_LIBRARY_AS_IMAGE_RESOURCE does not: Defender only
opens the file then). This maps every native file of the bundle that way,
several at once, so the scans overlap instead of queueing behind the imports.

A process of its own, started by the installer after an install or update and
by the app before the first start of a new version. It reads only the
bundle's ``_internal`` folder, listens on nothing, touches no data directory
and writes no user data. Any failure ends it quietly, with one line on
stderr: nothing ever waits for it.

It imports nothing but the standard library: importing the rest of the backend
would map, one by one, the very files it is meant to get ahead of.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

PREWARM_FLAG = "--prewarm"

#: Images mapped at once; Defender scans them on threads of its own.
_WORKERS = 8
#: A running prewarm keeps the backend's exe open, which an installer replacing
#: it would wait on: whatever is left after this is skipped.
_DEADLINE_S = 90.0
_DONT_RESOLVE_DLL_REFERENCES = 0x1
_BELOW_NORMAL_PRIORITY_CLASS = 0x4000


def native_files(root: str) -> list[str]:
    """Every .pyd and .dll under ``root``."""
    return sorted(
        os.path.join(folder, name)
        for folder, _dirs, names in os.walk(root)
        for name in names
        if name.lower().endswith((".pyd", ".dll"))
    )


def _map_windows(paths: list[str], deadline: float) -> int:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    k32.LoadLibraryExW.restype = wintypes.HMODULE
    k32.FreeLibrary.argtypes = [wintypes.HMODULE]
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    # Background work: the app or the installer in front of the user comes first.
    k32.SetPriorityClass(k32.GetCurrentProcess(), _BELOW_NORMAL_PRIORITY_CLASS)

    def map_once(path: str) -> bool:
        if time.monotonic() > deadline:
            return False
        handle = k32.LoadLibraryExW(path, None, _DONT_RESOLVE_DLL_REFERENCES)
        if not handle:
            return False
        k32.FreeLibrary(handle)
        return True

    with ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="prewarm") as pool:
        return sum(pool.map(map_once, paths))


#: How each platform maps its native files; a platform with none has nothing
#: to warm. Not an osplat seam on purpose: importing osplat loads native files.
_MAPPERS: dict[str, Callable[[list[str], float], int]] = {"win32": _map_windows}


def main() -> int:
    """Always 0: a prewarm that could not run changes nothing for anyone."""
    started = time.monotonic()
    mapper = _MAPPERS.get(sys.platform)
    root = getattr(sys, "_MEIPASS", None)  # the bundle's _internal folder
    if mapper is None or not root:
        print("prewarm: nothing to do for this build", file=sys.stderr)
        return 0
    try:
        paths = native_files(root)
        mapped = mapper(paths, started + _DEADLINE_S)
    except Exception as err:  # noqa: BLE001 — quiet by design; the type only, never a path
        print(f"prewarm: stopped ({type(err).__name__})", file=sys.stderr)
        return 0
    print(
        f"prewarm: mapped {mapped}/{len(paths)} native files in {time.monotonic() - started:.1f}s",
        file=sys.stderr,
    )
    return 0
