"""Loaded by every Python process a test starts (conftest puts this directory
first on PYTHONPATH): the real `security` is refused there too.

Raises PermissionError, the error a sandboxed exec gives, so a spawned backend
treats the Keychain as unavailable and carries on rather than crashing.

A backend is refused as well when it is started without the setting that keeps
it in HOME.
"""

import errno
import os
import subprocess


def _argv0(args) -> str:
    if isinstance(args, (str, bytes, os.PathLike)):
        first = os.fsdecode(args).strip().split(" ", 1)[0]
    else:
        args = list(args)
        first = os.fsdecode(args[0]) if args else ""
    return os.path.basename(first)


def _backend_without_setting(args, env) -> bool:
    """A real backend, started without the setting that keeps it in HOME."""
    if isinstance(args, (str, bytes, os.PathLike)):
        return False
    words = [os.fsdecode(arg) for arg in args]
    module = words[words.index("-m") + 1:][:1] if "-m" in words else []
    return (module in (["agent_team_backend"], ["tests.cli_regression.support.backend_entry"])
            and (os.environ if env is None else env).get("AGENT_TEAM_ISOLATED_HOME") != "1")


class _NoKeychainPopen(subprocess.Popen):
    def __init__(self, args, *rest, **kwargs):
        if _argv0(args) == "security" or _argv0(kwargs.get("executable") or "x") == "security":
            raise PermissionError(errno.EPERM, f"a test's child reached the real Keychain: {args!r}"[:200])
        if _backend_without_setting(args, kwargs.get("env")):
            raise RuntimeError("a test started a backend without AGENT_TEAM_ISOLATED_HOME=1; "
                               "it would use files in the account's own home")
        super().__init__(args, *rest, **kwargs)


subprocess.Popen = _NoKeychainPopen
