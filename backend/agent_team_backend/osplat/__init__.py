"""The one place in the backend that asks which operating system this is.

Every other module imports a capability from here and uses it unconditionally.
That is the rule this package exists to make enforceable: `test_osplat.py`
asserts that no feature module outside `osplat/` branches on `sys.platform`,
so a new platform branch has to be written as an implementation rather than as
an `if` in the middle of a feature.

Selection happens once, at import. The alternative — resolving per call — buys
nothing (the answer cannot change while the process runs) and costs a branch
on paths that sample on a timer.
"""

from __future__ import annotations

import sys

from . import spec

if sys.platform == "darwin":
    from . import _darwin as _impl
elif sys.platform.startswith("linux"):
    from . import _linux as _impl
elif sys.platform == "win32":
    from . import _windows as _impl
else:  # pragma: no cover - BSDs and friends
    # Not "raise": an unknown POSIX is much closer to Linux than to nothing,
    # and every seam degrades to unavailable on its own if the guess is wrong.
    from . import _linux as _impl

#: Which implementation module was selected. Exposed for diagnostics and for
#: the tests that assert the selection, not for callers to branch on.
impl_name: str = _impl.__name__.rsplit(".", 1)[-1]

#: This machine's platform, normalised to the three the code has arms for.
#:
#: For the callers that legitimately need the *identity* rather than a
#: capability. Two shapes qualify: a lookup keyed by platform (the onboarding
#: registry declaring which entries exist where), and a user-facing string that
#: names something platform-specific ("a macOS permission dialog"). Reading
#: `sys.platform` for either would work but puts the branch back in the feature
#: module, which is what the ratchet in `test_osplat.py` exists to stop.
#:
#: What does *not* qualify is a difference in behaviour: two ways of opening a
#: PTY, of storing a secret, of measuring memory. Those want an implementation
#: in `_darwin`/`_linux`/`_windows` behind a Protocol, not an `if` here.
platform_id: str = (
    "darwin" if sys.platform == "darwin"
    else "win32" if sys.platform == "win32"
    else "linux"
)

paths: spec.Paths = _impl.paths
resource_probe: spec.ResourceProbe = _impl.resource_probe
process_tree: spec.ProcessTree = _impl.process_tree
terminal_backend: spec.TerminalBackend = _impl.terminal_backend

__all__ = [
    "impl_name",
    "paths",
    "process_tree",
    "resource_probe",
    "spec",
    "terminal_backend",
]

# ---- appended seams ----------------------------------------------------------

secret_files: spec.SecretFiles = _impl.secret_files

__all__ += ["secret_files"]

#: Windows errors from DPAPI that mean the stored bytes are broken, not that
#: the read failed: ERROR_INVALID_DATA and NTE_BAD_DATA (as HRESULT, either sign).
_CONTENT_WINERRORS = frozenset({13, 0x80090005, 0x80090005 - (1 << 32)})


def is_content_error(exc: BaseException) -> bool:
    """Whether a `secret_files.read_private` failure (or parsing what it read)
    means the file's content is broken, rather than a read that failed now
    (EMFILE, EACCES) and may succeed next time."""
    if isinstance(exc, (ValueError, KeyError, TypeError)):
        return True
    return isinstance(exc, OSError) and getattr(exc, "winerror", None) in _CONTENT_WINERRORS


__all__ += ["is_content_error"]

durable_secret_files: spec.DurableSecretFiles = _impl.durable_secret_files

__all__ += ["durable_secret_files"]

scheduler: spec.Scheduler = _impl.scheduler

__all__ += ["scheduler"]

scripts: spec.Scripts = _impl.scripts

#: Both shells' renderers, keyed by the name the consumer uses for them.
#:
#: For the one caller that has to write text for a shell this machine is not
#: running: Copilot's hook file declares a `bash` and a `powershell` spelling
#: side by side and chooses at fire time, so the file is correct wherever it
#: is read rather than only where it was written. Everything else wants
#: `scripts`, which is this machine's.
from . import _posix_paths, _windows  # noqa: E402

scripts_by_shell: dict[str, spec.Scripts] = {
    "bash": _posix_paths.scripts,
    "powershell": _windows.scripts,
}

__all__ += ["scripts", "scripts_by_shell"]

from . import cli_network  # noqa: E402

collect_cli_connections = {
    "darwin": cli_network.collect_lsof,
    "linux": cli_network.collect_ss,
    "win32": cli_network.unsupported,
}[platform_id]

resolve_loopback_listeners = {
    "darwin": cli_network.listeners_lsof,
    "linux": cli_network.listeners_ss,
    "win32": cli_network.listeners_unsupported,
}[platform_id]

__all__ += ["collect_cli_connections", "resolve_loopback_listeners"]

from . import folder_birth  # noqa: E402

#: When a folder was created (None where it cannot be known): how the
#: convenience gate tells a CLI config folder made again from the same one.
folder_birth_time = {
    "darwin": folder_birth.from_stat,
    "linux": folder_birth.from_statx,
    "win32": folder_birth.from_stat,
}[platform_id]
__all__ += ["folder_birth_time"]

#: Whether this platform's default volumes treat two spellings differing only
#: in case as one path (APFS/HFS+ and NTFS do, Linux file systems do not). For
#: comparing paths that can no longer be stat'ed; a path that exists is better
#: compared by its (device, inode).
paths_ignore_case: bool = {"darwin": True, "linux": False, "win32": True}[platform_id]
__all__ += ["paths_ignore_case"]

# Whether the directory watcher reports a plain read (atime/attribute touch) as
# `modified`: ReadDirectoryChangesW does, inotify and FSEvents do not.
watch_reports_touch_as_modified: bool = {"darwin": False, "linux": False, "win32": True}[platform_id]
__all__ += ["watch_reports_touch_as_modified"]

# Whether this platform's OpenSSH can share one connection per host through a
# ControlMaster unix socket. Windows' OpenSSH port lacks it.
ssh_connection_sharing: bool = {"darwin": True, "linux": True, "win32": False}[platform_id]
__all__ += ["ssh_connection_sharing"]

# Whether a listening socket can be handed to a new event loop (a duplicate of
# it, served by a fresh loop on another thread). Windows' proactor loop ties a
# socket, and every duplicate of it, to the first loop's I/O completion port
# for good: the next loop's accept fails with WinError 87.
listener_can_change_loops: bool = {"darwin": True, "linux": True, "win32": False}[platform_id]
__all__ += ["listener_can_change_loops"]

import socket as _socket  # noqa: E402

#: The option a loopback listener sets so that no other socket can bind its
#: port while it holds it. POSIX SO_REUSEADDR never lets a second socket bind
#: a listening port (and lets a restarted process rebind past TIME_WAIT);
#: Windows' SO_REUSEADDR would let any local process share the port, so there
#: it is SO_EXCLUSIVEADDRUSE.
exclusive_listener_option: int = (
    _socket.SO_EXCLUSIVEADDRUSE if platform_id == "win32" else _socket.SO_REUSEADDR  # type: ignore[attr-defined]
)
__all__ += ["exclusive_listener_option"]

from . import memory_pressure as _memory_pressure  # noqa: E402

#: () -> this machine's memory pressure, available memory, swap, compressor and
#: load as a dict (None where the platform cannot say); see `memory_pressure`.
read_memory_pressure = {
    "darwin": _memory_pressure.read_darwin,
    "linux": _memory_pressure.read_linux,
    "win32": _memory_pressure.read_windows,
}[platform_id]

#: () -> every visible process as {pid, ppid, rss_bytes, name} (executable
#: name only), for the critical-level diagnostic snapshot. One subprocess.
list_processes = {
    "darwin": _memory_pressure.list_processes_posix,
    "linux": _memory_pressure.list_processes_posix,
    "win32": _memory_pressure.list_processes_windows,
}[platform_id]
__all__ += ["list_processes", "read_memory_pressure"]

#: Which environment variables name the user's temp folder, keyed by platform
#: (the caller can ask about a platform other than this one): POSIX programs
#: read TMPDIR, Windows programs TEMP and then TMP.
user_temp_env_keys: dict[str, tuple[str, ...]] = {
    "darwin": ("TMPDIR",),
    "linux": ("TMPDIR",),
    "win32": ("TEMP", "TMP"),
}
__all__ += ["user_temp_env_keys"]

# Whether watchdog answers an event-queue overflow by re-walking the watched
# tree on its reader thread: inotify does (GitHub #983); FSEvents and
# ReadDirectoryChangesW never re-walk.
watch_rewalks_on_overflow: bool = {"darwin": False, "linux": True, "win32": False}[platform_id]
__all__ += ["watch_rewalks_on_overflow"]

def move_to_trash(path: str) -> None:
    """Move a path to this platform's trash (Finder Trash, the freedesktop
    trash, the Recycle Bin). Raises when the volume has no usable trash."""
    from send2trash import send2trash

    send2trash(path)


__all__ += ["move_to_trash"]
