"""Handle hygiene of the vendored pywinpty build (backend/vendor/pywinpty).

winpty-rs 1.0.6, which pywinpty 3.1.0 is built from, leaked six handles for
every PTY it opened and closed, and swapped this process's std handles on every
PTY it created. Each patch under backend/vendor/pywinpty/patches has a test
here that fails when that patch is left out; the vendor workflow proves it by
building the wheel once per omitted patch (see expectations.json there).

Runs only on Windows, against whatever `winpty` is installed: the backend's
locked wheel in the normal suite, a freshly built one in the vendor workflow.
It needs nothing but the standard library, pytest and winpty, so the vendor
workflow can run it without the backend's dependencies or conftest.
"""

from __future__ import annotations

import collections
import gc
import os
import platform
import subprocess
import sys
import textwrap
import time

import pytest

#: Where backend/pyproject.toml installs the vendored wheel. Anywhere else the
#: PyPI wheel, leaks included, is installed, and these tests would only fail.
VENDORED = (
    sys.platform == "win32"
    and sys.version_info[:2] == (3, 12)
    and platform.machine().upper() in ("AMD64", "ARM64")
)

pytestmark = pytest.mark.skipif(
    not VENDORED, reason="the vendored pywinpty wheel is for CPython 3.12 on Windows x64/arm64"
)

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _ntdll = ctypes.WinDLL("ntdll")
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll.NtQuerySystemInformation.argtypes = [
        wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)
    ]
    _ntdll.NtQuerySystemInformation.restype = ctypes.c_long
    _ntdll.NtQueryObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)
    ]
    _ntdll.NtQueryObject.restype = ctypes.c_long
    _kernel32.GetFileType.argtypes = [wintypes.HANDLE]
    _kernel32.GetFileType.restype = wintypes.DWORD
    _kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    _kernel32.GetStdHandle.restype = wintypes.HANDLE
    _kernel32.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
    _kernel32.SetStdHandle.restype = wintypes.BOOL

    class _HandleEntry(ctypes.Structure):
        """SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX."""

        _fields_ = [
            ("Object", ctypes.c_void_p),
            ("UniqueProcessId", ctypes.c_size_t),
            ("HandleValue", ctypes.c_size_t),
            ("GrantedAccess", wintypes.ULONG),
            ("CreatorBackTraceIndex", wintypes.USHORT),
            ("ObjectTypeIndex", wintypes.USHORT),
            ("HandleAttributes", wintypes.ULONG),
            ("Reserved", wintypes.ULONG),
        ]

    class _UnicodeString(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.USHORT),
            ("MaximumLength", wintypes.USHORT),
            ("Buffer", ctypes.c_void_p),
        ]


_SYSTEM_EXTENDED_HANDLE_INFORMATION = 64
_OBJECT_TYPE_INFORMATION = 2
_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
_FILE_TYPE_CHAR = 2
_FILE_TYPE_PIPE = 3
_STD_HANDLES = (-10, -11, -12)  # STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE

#: Open/close cycles per measurement. A leak of one handle per cycle shows as
#: CYCLES; the slack covers handles Python or Windows open lazily on their own.
CYCLES = 50
SLACK = 10

_COMSPEC = os.environ.get("ComSpec", r"C:\Windows\System32\cmd.exe")


def _own_handles() -> dict[int, int]:
    """This process's handles: value -> object type index."""
    size = 1 << 20
    while True:
        buf = ctypes.create_string_buffer(size)
        needed = wintypes.ULONG()
        status = _ntdll.NtQuerySystemInformation(
            _SYSTEM_EXTENDED_HANDLE_INFORMATION, buf, size, ctypes.byref(needed)
        ) & 0xFFFFFFFF
        if status == _STATUS_INFO_LENGTH_MISMATCH:
            size = max(size * 2, needed.value + (1 << 16))
            continue
        if status:
            raise OSError(f"NtQuerySystemInformation failed: 0x{status:08x}")
        break
    count = ctypes.c_size_t.from_buffer(buf).value
    entries = (_HandleEntry * count).from_buffer(buf, 2 * ctypes.sizeof(ctypes.c_size_t))
    pid = os.getpid()
    return {e.HandleValue: e.ObjectTypeIndex for e in entries if e.UniqueProcessId == pid}


def _type_name(handle: int) -> str | None:
    buf = ctypes.create_string_buffer(4096)
    status = _ntdll.NtQueryObject(handle, _OBJECT_TYPE_INFORMATION, buf, len(buf), None)
    if status & 0xFFFFFFFF:
        return None  # closed since the snapshot
    name = _UnicodeString.from_buffer(buf)
    return ctypes.wstring_at(name.Buffer, name.Length // 2)


def _kind(handle: int, type_name: str) -> str:
    """The type name, with File split into pipe / char (console) / file.

    GetFileType is called only on handles opened during the measurement and
    still open after every PTY is gone: nothing is doing I/O on those, so it
    cannot block behind a pending synchronous read.
    """
    if type_name != "File":
        return type_name
    file_type = _kernel32.GetFileType(handle)
    if file_type == _FILE_TYPE_PIPE:
        return "pipe"
    if file_type == _FILE_TYPE_CHAR:
        return "char"
    return "file"


def _open_and_close_pty(winpty) -> None:
    pty = winpty.PTY(80, 24)
    pty.spawn(_COMSPEC, "/c exit 0")
    deadline = time.monotonic() + 10
    while pty.isalive() and time.monotonic() < deadline:
        time.sleep(0.02)
    del pty
    gc.collect()


@pytest.fixture
def restore_std_handles():
    """Put back this process's std handles: an unpatched build replaces them."""
    saved = [_kernel32.GetStdHandle(n) for n in _STD_HANDLES]
    yield saved
    for n, handle in zip(_STD_HANDLES, saved):
        _kernel32.SetStdHandle(n, handle)


@pytest.fixture(scope="module")
def leaked():
    """Handles left behind by CYCLES PTY open/close cycles, counted by kind."""
    winpty = pytest.importorskip("winpty")
    saved = [_kernel32.GetStdHandle(n) for n in _STD_HANDLES]
    try:
        # Warm up: the first PTY allocates this process's console, and Python
        # and Windows create a few objects lazily on first use.
        for _ in range(2):
            _open_and_close_pty(winpty)
        before = _own_handles()
        for _ in range(CYCLES):
            _open_and_close_pty(winpty)
        after = _own_handles()
    finally:
        for n, handle in zip(_STD_HANDLES, saved):
            _kernel32.SetStdHandle(n, handle)

    names: dict[int, str | None] = {}
    by_type_before = collections.Counter(before.values())
    by_type_after = collections.Counter(after.values())
    for handle, index in after.items():
        if index not in names:
            names[index] = _type_name(handle)
    type_delta = collections.Counter()
    for index, name in names.items():
        if name:
            type_delta[name] += by_type_after[index] - by_type_before[index]

    new = collections.Counter()
    for handle in after.keys() - before.keys():
        name = names.get(after[handle])
        if name:
            new[_kind(handle, name)] += 1
    return {"new": new, "type_delta": type_delta}


def test_pipe_handles_do_not_accumulate(leaked):
    """Patch 0001: client_pipe and its two duplicates are closed (3 per PTY)."""
    assert leaked["new"]["pipe"] <= SLACK, leaked


def test_console_handles_do_not_accumulate(leaked):
    """Patch 0002: CONOUT$ and CONIN$ are closed after use (2 per PTY)."""
    assert leaked["new"]["char"] <= SLACK, leaked


def test_event_handles_do_not_accumulate(leaked):
    """Patch 0003: the writer's OVERLAPPED event is closed (1 per PTY)."""
    assert leaked["type_delta"]["Event"] <= SLACK, leaked


def test_spawn_leaves_std_handles_alone(restore_std_handles):
    """Patch 0002: creating a PTY no longer installs CONIN$/CONOUT$ as this
    process's std handles, so the NUL stdin `isolate_stdin_from_children`
    sets up survives every pane."""
    winpty = pytest.importorskip("winpty")
    # Read inside the test body: pytest's fd capture re-dups fds 1 and 2
    # between setup and call, which moves the stdout/stderr handles itself.
    before = [_kernel32.GetStdHandle(n) for n in _STD_HANDLES]
    _open_and_close_pty(winpty)
    assert [_kernel32.GetStdHandle(n) for n in _STD_HANDLES] == before


def test_child_output_reaches_the_pseudoconsole(restore_std_handles):
    """Patch 0002: with this process's stdout redirected (pytest captures it),
    the child still writes to the pseudoconsole, because it is started with
    STARTF_USESTDHANDLES and NULL handles rather than inheriting ours."""
    winpty = pytest.importorskip("winpty")
    pty = winpty.PTY(80, 24)
    pty.spawn(_COMSPEC, "/c echo navide-handles-marker")
    assert "navide-handles-marker" in _read_until(pty, "navide-handles-marker")
    del pty
    gc.collect()


def test_input_and_output_round_trip(restore_std_handles):
    """Patch 0001 must not cut the pipe the pseudoconsole uses: input written
    after our copies of the client side are closed still reaches the child."""
    winpty = pytest.importorskip("winpty")
    pty = winpty.PTY(80, 24)
    pty.spawn(_COMSPEC)
    # cmd expands %OS% only when it runs the line, so the marker cannot
    # come from the console echoing what was typed.
    pty.write("echo navide-%OS%-trip\r\n")
    assert "navide-Windows_NT-trip" in _read_until(pty, "navide-Windows_NT-trip")
    pty.write("exit\r\n")
    del pty
    gc.collect()


def _read_until(pty, marker: str, timeout: float = 15.0) -> str:
    seen = ""
    deadline = time.monotonic() + timeout
    while marker not in seen and time.monotonic() < deadline:
        try:
            chunk = pty.read(blocking=False)
        except Exception:  # noqa: BLE001 - WinptyError: EOF
            break
        if chunk:
            seen += chunk
        else:
            time.sleep(0.02)
    return seen


#: Run in a child process: strict handle checks make any use of a closed handle
#: raise STATUS_INVALID_HANDLE, which kills the process, so the parent sees a
#: crash instead of a silent wait on a handle value Windows may have reused.
_STRICT_HANDLE_SCRIPT = textwrap.dedent(
    """
    import ctypes, gc, sys
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # ProcessStrictHandleCheckPolicy: RaiseExceptionOnInvalidHandleReference
    # | HandleExceptionsPermanentlyEnabled.
    flags = ctypes.c_uint32(3)
    if not kernel32.SetProcessMitigationPolicy(3, ctypes.byref(flags), 4):
        sys.exit(f"SetProcessMitigationPolicy failed: {ctypes.get_last_error()}")
    import winpty
    for _ in range(int(sys.argv[2])):
        pty = winpty.PTY(80, 24)
        pty.spawn(sys.argv[1], "/c exit 0")
        del pty  # at once: the PTY's threads may not be waiting yet
        gc.collect()
    print("strict-handle-run-complete")
    """
)


def test_process_handle_outlives_reader_threads():
    """Patch 0004: hProcess was closed by ConPTY's drop while PTYProcess's
    alive thread could still be about to wait on it. It is now closed only
    after that thread has been joined."""
    pytest.importorskip("winpty")
    result = subprocess.run(
        [sys.executable, "-c", _STRICT_HANDLE_SCRIPT, _COMSPEC, "100"],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0 and "strict-handle-run-complete" in result.stdout, (
        f"exit 0x{result.returncode & 0xFFFFFFFF:08x}\n{result.stdout}\n{result.stderr}"
    )
