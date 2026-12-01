"""Secret files read on every request are memoised on their stat, in memory.

The hook header (every hook request) and the device message key (every
network snapshot) were read, decoded and parsed from disk on the event loop
each time. They are now read once per file version: a rewrite, a replacement
or a permission change is picked up on the next call.
"""

from __future__ import annotations

import os
import stat

import pytest

from agent_team_backend import device_crypto, hook_auth, osplat, stat_cache
from agent_team_backend.applog import app_data_dir
from agent_team_backend.osplat import secret_files


@pytest.fixture(autouse=True)
def _fresh_cache():
    stat_cache.clear()
    yield
    stat_cache.clear()


def _count_reads(monkeypatch, obj, name) -> list[int]:
    reads = [0]
    real = getattr(obj, name)

    def counted(*args, **kwargs):
        reads[0] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(obj, name, counted)
    return reads


def test_hook_token_is_read_once_per_file_version(monkeypatch) -> None:
    first = hook_auth.token()
    reads = _count_reads(monkeypatch, hook_auth, "_read_file")
    assert [hook_auth.token() for _ in range(5)] == [first] * 5
    assert hook_auth.presented(first) and not hook_auth.presented(first + "x")
    assert reads[0] <= 1  # at most the re-read after hardening changed the mode

    path = app_data_dir() / hook_auth.FILENAME
    replacement = "r" * len(first)
    path.write_text(f"{hook_auth.HEADER}: {replacement}\n", encoding="utf-8")
    os.utime(path, ns=(1, 1))
    assert hook_auth.token() == replacement


@pytest.mark.skipif(osplat.platform_id == "win32", reason="POSIX modes")
def test_hook_file_widened_after_caching_is_hardened_again() -> None:
    hook_auth.token()
    hook_auth.token()
    path = app_data_dir() / hook_auth.FILENAME
    os.chmod(path, 0o644)
    hook_auth.token()
    assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0


def test_missing_hook_file_is_never_answered_from_cache() -> None:
    value = hook_auth.token()
    path = app_data_dir() / hook_auth.FILENAME
    path.unlink()
    new_value = hook_auth.token()
    assert new_value and new_value != value
    assert path.exists()


def test_device_key_is_parsed_once_per_file_version(monkeypatch) -> None:
    public = device_crypto.public_key()  # generates and writes the file
    assert device_crypto.public_key() == public  # reads it once
    reads = _count_reads(monkeypatch, secret_files, "read_private")
    assert [device_crypto.public_key() for _ in range(5)] == [public] * 5
    assert reads[0] == 0

    device_crypto.keys_path().unlink()
    regenerated = device_crypto.public_key()
    assert regenerated != public
    assert device_crypto.public_key() == regenerated


def test_cache_is_keyed_by_data_directory(monkeypatch, tmp_path) -> None:
    first = hook_auth.token()
    other = tmp_path / "other-data"
    other.mkdir()
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(other))
    assert hook_auth.token() != first
