"""``--console-ctrl-c``: tell console programs to end, the way Ctrl+C does.

Windows has no SIGTERM. The one notice a console CLI can act on before it is
terminated is a console control event, and which event matters:

- CTRL_C_EVENT is what Claude Code runs its shutdown on (its SIGINT handler).
- CTRL_CLOSE_EVENT, which closing the pseudoconsole sends, is not: Claude
  Code registers its SIGHUP handler everywhere except on Windows (read in
  2.1.112, the last release shipped as plain JavaScript), so Windows ends it
  at once. winpty's PTY object also waits for the child to exit while it is
  being released, which would hold the backend on a CLI that does not leave.
- Writing \\x03 to the terminal is not an event at all for a program in raw
  mode, but a key press, which interrupts the turn instead of ending the CLI.

GenerateConsoleCtrlEvent reaches only the console the caller is attached to,
and a process has one console at a time. So this runs as a process of its own:
the backend keeps its console, and nothing it starts meanwhile can inherit a
pane's. It prints each pid whose console took the event, one per line.

Standard library only: it is dispatched before the backend's imports, because
the CLIs' grace is already running while it starts.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

CONSOLE_CTRL_C_FLAG = "--console-ctrl-c"

_CTRL_C_EVENT = 0


def _load_kernel32() -> Any:
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k.FreeConsole.argtypes = []
    k.FreeConsole.restype = wintypes.BOOL
    k.AttachConsole.argtypes = [wintypes.DWORD]
    k.AttachConsole.restype = wintypes.BOOL
    k.SetConsoleCtrlHandler.argtypes = [ctypes.c_void_p, wintypes.BOOL]
    k.SetConsoleCtrlHandler.restype = wintypes.BOOL
    k.GenerateConsoleCtrlEvent.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.GenerateConsoleCtrlEvent.restype = wintypes.BOOL
    return k


def send_ctrl_c(pids: Sequence[int], kernel32: Any) -> list[int]:
    """Raise CTRL_C_EVENT in the console of each pid; returns those reached."""
    reached: list[int] = []
    kernel32.FreeConsole()  # one console at a time: AttachConsole refuses otherwise
    for pid in pids:
        if not kernel32.AttachConsole(pid):
            continue  # gone, or it has no console
        try:
            # The event goes to every process on the console, this one
            # included. Set after each attach, and never ended by it: this
            # process has other consoles left to reach.
            kernel32.SetConsoleCtrlHandler(None, True)
            # Group 0 is every process on the console. Ctrl+C cannot be aimed
            # at a single group: the call succeeds and nothing is delivered.
            if kernel32.GenerateConsoleCtrlEvent(_CTRL_C_EVENT, 0):
                reached.append(pid)
        finally:
            kernel32.FreeConsole()
    return reached


def main(argv: Sequence[str]) -> int:
    for pid in send_ctrl_c([int(arg) for arg in argv], _load_kernel32()):
        print(pid)
    return 0
