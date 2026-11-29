"""How much memory this machine has left, per platform (resource_monitor, plan mac-1129_572d9a S1).

Each reader returns a plain dict with the keys of `resource_monitor.Sample`;
a key the platform cannot answer is None. Never raises, never starts a
subprocess: it runs every 15 s, including on a machine deep in swap.

- Darwin: sysctls. ``kern.memorystatus_vm_pressure_level`` is the kernel's own
  verdict (1 normal, 2 warning, 4 critical), the one memorystatus acts on when
  it suspends apps; ``kern.memorystatus_level`` is the percent of memory
  available; ``vm.swapusage``; ``vm.compressor_bytes_used``.
- Linux: ``/proc/meminfo`` and the memory PSI in ``/proc/pressure/memory``.
- Windows: ``GlobalMemoryStatusEx``. No pressure verdict and no load average.

``list_processes_*`` are the exception to "no subprocess": one ``ps`` (or
``tasklist``) for the diagnostic snapshot, written only when the level turns
critical. Executable names only, never arguments: a command line can carry a
token.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import csv
import io
import os
import subprocess
from pathlib import Path
from typing import Any

_FIELDS = ("pressure", "total_bytes", "available_bytes", "swap_total_bytes", "swap_used_bytes",
           "compressed_bytes", "load1", "cpu_count")


def _empty() -> dict[str, Any]:
    return dict.fromkeys(_FIELDS)


def _load1() -> float | None:
    try:
        return round(os.getloadavg()[0], 2)
    except (AttributeError, OSError):
        return None


# ---- Darwin -----------------------------------------------------------------

_libc: Any = None

_DARWIN_PRESSURE = {1: "normal", 2: "warning", 4: "critical"}


class _XswUsage(ctypes.Structure):
    _fields_ = [("total", ctypes.c_uint64), ("avail", ctypes.c_uint64), ("used", ctypes.c_uint64),
                ("pagesize", ctypes.c_uint32), ("encrypted", ctypes.c_int)]


def _sysctl(name: str, value: Any) -> bool:
    global _libc
    try:
        if _libc is None:
            _libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
        size = ctypes.c_size_t(ctypes.sizeof(value))
        return _libc.sysctlbyname(name.encode(), ctypes.byref(value), ctypes.byref(size), None, 0) == 0
    except (OSError, AttributeError, TypeError):
        return False


def _sysctl_int(name: str, ctype: Any = ctypes.c_int) -> int | None:
    value = ctype()
    return int(value.value) if _sysctl(name, value) else None


def read_darwin() -> dict[str, Any]:
    out = _empty()
    level = _sysctl_int("kern.memorystatus_vm_pressure_level")
    out["pressure"] = _DARWIN_PRESSURE.get(level) if level is not None else None
    total = _sysctl_int("hw.memsize", ctypes.c_uint64)
    out["total_bytes"] = total
    percent = _sysctl_int("kern.memorystatus_level")
    if total and percent is not None:
        out["available_bytes"] = total * max(0, min(100, percent)) // 100
    swap = _XswUsage()
    if _sysctl("vm.swapusage", swap):
        out["swap_total_bytes"], out["swap_used_bytes"] = int(swap.total), int(swap.used)
    out["compressed_bytes"] = _sysctl_int("vm.compressor_bytes_used", ctypes.c_uint64)
    out["load1"] = _load1()
    out["cpu_count"] = os.cpu_count()
    return out


# ---- Linux ------------------------------------------------------------------

#: PSI avg10 percentages: "full" means every task waited on memory at once.
_PSI_CRITICAL_FULL = 10.0
_PSI_WARNING_SOME = 10.0


def parse_meminfo(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            out[key.strip()] = int(parts[0]) * (1024 if parts[1:2] == ["kB"] else 1)
    return out


def parse_psi(text: str) -> str | None:
    avg: dict[str, float] = {}
    for line in text.splitlines():
        kind, *fields = line.split()
        for field in fields:
            name, _, value = field.partition("=")
            if name == "avg10":
                try:
                    avg[kind] = float(value)
                except ValueError:
                    pass
    if not avg:
        return None
    if avg.get("full", 0.0) >= _PSI_CRITICAL_FULL:
        return "critical"
    if avg.get("some", 0.0) >= _PSI_WARNING_SOME:
        return "warning"
    return "normal"


def read_linux(proc: Path = Path("/proc")) -> dict[str, Any]:
    out = _empty()
    try:
        info = parse_meminfo((proc / "meminfo").read_text())
    except OSError:
        info = {}
    out["total_bytes"] = info.get("MemTotal")
    out["available_bytes"] = info.get("MemAvailable")
    if "SwapTotal" in info and "SwapFree" in info:
        out["swap_total_bytes"] = info["SwapTotal"]
        out["swap_used_bytes"] = max(0, info["SwapTotal"] - info["SwapFree"])
    try:
        out["pressure"] = parse_psi((proc / "pressure" / "memory").read_text())
    except OSError:
        pass
    out["load1"] = _load1()
    out["cpu_count"] = os.cpu_count()
    return out


# ---- Windows ----------------------------------------------------------------


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64)]


def read_windows() -> dict[str, Any]:
    out = _empty()
    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(_MemoryStatusEx)
    try:
        ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        ok = 0
    if ok:
        out["total_bytes"] = int(status.ullTotalPhys)
        out["available_bytes"] = int(status.ullAvailPhys)
        # The commit limit is RAM plus the page files; what is beyond RAM is the swap.
        swap_total = max(0, int(status.ullTotalPageFile) - int(status.ullTotalPhys))
        committed = int(status.ullTotalPageFile) - int(status.ullAvailPageFile)
        out["swap_total_bytes"] = swap_total
        out["swap_used_bytes"] = max(0, min(swap_total, committed - int(status.ullTotalPhys)))
    out["cpu_count"] = os.cpu_count()
    return out


# ---- the process list for a diagnostic snapshot -----------------------------

_LIST_TIMEOUT_S = 10.0


def parse_ps(text: str) -> list[dict[str, Any]]:
    """``ps -Ao pid=,ppid=,rss=,comm=`` rows; ``comm`` is reduced to its base name."""
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid, ppid, rss_kb = int(parts[0]), int(parts[1]), int(parts[2])
        except ValueError:
            continue
        rows.append({"pid": pid, "ppid": ppid, "rss_bytes": rss_kb * 1024,
                     "name": os.path.basename(parts[3].strip()) or parts[3].strip()})
    return rows


def list_processes_posix() -> list[dict[str, Any]]:
    """Every visible process as {pid, ppid, rss_bytes, name}; [] when ps failed."""
    try:
        out = subprocess.run(["ps", "-Ao", "pid=,ppid=,rss=,comm="], capture_output=True, text=True,
                             timeout=_LIST_TIMEOUT_S, env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_ps(out)


def parse_tasklist(text: str) -> list[dict[str, Any]]:
    """``tasklist /fo csv /nh`` rows: "name","pid","session","#","12,345 K"."""
    rows: list[dict[str, Any]] = []
    for rec in csv.reader(io.StringIO(text)):
        if len(rec) < 5:
            continue
        digits = "".join(ch for ch in rec[4] if ch.isdigit())
        try:
            pid = int(rec[1])
        except ValueError:
            continue
        rows.append({"pid": pid, "ppid": None, "rss_bytes": int(digits or 0) * 1024, "name": rec[0]})
    return rows


def list_processes_windows() -> list[dict[str, Any]]:
    try:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
                             timeout=_LIST_TIMEOUT_S).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_tasklist(out)
