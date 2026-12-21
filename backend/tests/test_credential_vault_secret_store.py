"""Slot copies of non-claude CLI logins live in the OS secret store.

macOS: a Navide-owned Keychain generic password per account. Linux: the
Secret Service through ``secret-tool`` when present, else the 0600 file plus a
user-facing notice. The Keychain and Secret Service are always fakes here, and
every secret value is assembled at runtime."""

from __future__ import annotations

import base64
import json
import shlex
import sys
from pathlib import Path

import pytest

from agent_team_backend.credential_vault import (
    CredentialVault,
    CredentialVaultError,
    LiveCredentials,
)
from tests.keychain_fake import security_g_output

SLOT = "acct-1"


def _fake_secret(tag: str) -> str:
    # Multi-line on purpose: codex's auth.json is pretty-printed. Fixture
    # files are written with newline="" so Windows keeps these exact bytes.
    return json.dumps({"tokens": {"access": "fake-" + tag + "-a", "refresh": "fake-" + tag + "-r"}}, indent=2)


class FakeSecurity:
    """In-memory generic-password store mimicking the ``security`` CLI,
    including the one-command-per-line rule of ``security -i``."""

    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self.calls: list[list[str]] = []
        self.fail_writes = False

    def __call__(self, args: list[str], input_text: str | None = None) -> tuple[int, str]:
        self.calls.append(list(args))
        if args == ["-i"]:
            body = (input_text or "").rstrip("\n")
            if "\n" in body:
                return 1, "unknown command"
            tokens = shlex.split(body)
        else:
            tokens = list(args)
        service = tokens[tokens.index("-s") + 1]
        cmd = tokens[0]
        if cmd == "find-generic-password":
            if service in self.items:
                return 0, security_g_output(self.items[service])
            return 44, ""
        if cmd == "add-generic-password":
            if self.fail_writes:
                return 45, "security: SecKeychainItemCreateFromContent: denied"
            if "-X" in tokens:
                self.items[service] = bytes.fromhex(tokens[tokens.index("-X") + 1]).decode()
            else:
                self.items[service] = tokens[tokens.index("-w") + 1]
            return 0, ""
        if cmd == "delete-generic-password":
            return (0, "") if self.items.pop(service, None) is not None else (44, "")
        return 1, ""


class FakeSecretTool:
    """In-memory Secret Service behind a ``secret-tool`` style runner."""

    def __init__(self, *, broken: bool = False) -> None:
        self.items: dict[str, str] = {}
        self.calls: list[list[str]] = []
        self.broken = broken

    def __call__(self, args: list[str], input_text: str | None = None) -> tuple[int, str]:
        self.calls.append(list(args))
        if self.broken:
            return 1, "secret-tool: Cannot autolaunch D-Bus without X11 $DISPLAY"
        cmd = args[0]
        rest = [a for a in args[1:] if not a.startswith("--label")]
        attrs = dict(zip(rest[0::2], rest[1::2]))
        key = attrs.get("service", "")
        if cmd == "store":
            self.items[key] = input_text or ""
            return 0, ""
        if cmd == "lookup":
            return (0, self.items[key]) if key in self.items else (1, "")
        if cmd == "clear":
            self.items.pop(key, None)
            return 0, ""
        return 1, ""


class Trash:
    def __init__(self) -> None:
        self.trashed: list[Path] = []

    def __call__(self, path: Path) -> None:
        self.trashed.append(path)
        path.unlink()


def _mac(tmp_path: Path) -> tuple[CredentialVault, FakeSecurity, Trash]:
    sec, trash = FakeSecurity(), Trash()
    vault = CredentialVault(
        root=tmp_path / "root", real_home=tmp_path / "home",
        security_runner=sec, platform="darwin", trash=trash,
    )
    return vault, sec, trash


def _linux(tmp_path: Path, tool: FakeSecretTool | None) -> tuple[CredentialVault, Trash]:
    trash = Trash()
    vault = CredentialVault(
        root=tmp_path / "root", real_home=tmp_path / "home",
        security_runner=lambda args, input_text=None: (1, ""),
        platform="linux", secret_tool_runner=tool, trash=trash,
    )
    return vault, trash


def _slot_file(vault: CredentialVault, agent_key: str = "codex") -> Path:
    return vault.slot_dir(agent_key, SLOT) / "auth.json"


# ── macOS Keychain ──────────────────────────────────────────────────────────


def test_mac_write_slot_goes_to_keychain_not_a_file(tmp_path: Path) -> None:
    vault, sec, _ = _mac(tmp_path)
    secret = _fake_secret("a")
    vault.write_slot("codex", SLOT, LiveCredentials(secret=secret))

    assert not _slot_file(vault).exists()
    service = "Navide CLI account codex-" + SLOT
    assert set(sec.items) == {service}
    # Stored as one line: `security -i` reads one command per line.
    assert "\n" not in sec.items[service]
    assert secret.split("fake-")[1] not in sec.items[service]
    assert vault.read_slot("codex", SLOT).secret == secret


def test_mac_large_secret_round_trips_in_parts_off_the_argv(tmp_path: Path) -> None:
    vault, sec, _ = _mac(tmp_path)
    secret = json.dumps({"blob": "x" * 9000, "token": "fake-" + "big"}, indent=2)
    vault.write_slot("codex", SLOT, LiveCredentials(secret=secret))
    service = "Navide CLI account codex-" + SLOT
    assert sec.items[service].startswith("navide-parts:")
    assert len(sec.items) > 2
    assert vault.read_slot("codex", SLOT).secret == secret

    # A shorter value replaces it whole and leaves no stale parts behind.
    small = _fake_secret("small")
    vault.write_slot("codex", SLOT, LiveCredentials(secret=small))
    assert set(sec.items) == {service}
    assert vault.read_slot("codex", SLOT).secret == small

    vault.write_slot("codex", SLOT, LiveCredentials(secret=secret))
    vault.write_slot("codex", SLOT, LiveCredentials(secret=None))
    assert sec.items == {}


#: The only (command, service) whose argv may carry a secret: Claude Code's own
#: live item past the `security -i` line (commander decision, 2026-12-16).
ARGV_SECRET_ALLOWLIST = {("add-generic-password", "Claude Code-credentials")}


def test_no_secret_reaches_an_argv_but_the_one_allowed_call(tmp_path: Path) -> None:
    """Every write carries the value on stdin — slot items short and long,
    claude's slot copy, app secrets, the Secret Service — except Claude Code's
    own live item when it outgrows the `security -i` line."""
    vault, sec, _ = _mac(tmp_path)
    secrets_written = []
    for n, size in enumerate((10, 2500, 9000)):
        secret = json.dumps({"k": "fake-" + str(n) + "-" + "z" * size})
        secrets_written.append(secret)
        vault.write_slot("codex", f"s{n}", LiveCredentials(secret=secret))
    claude = json.dumps({"claudeAiOauth": {"accessToken": "fake-" + "claude"}})
    big_claude = json.dumps({"claudeAiOauth": {"accessToken": "fake-" + "q" * 5000}})
    secrets_written += [claude, big_claude]
    vault.write_slot("claude", "c1", LiveCredentials(secret=big_claude))  # Navide's copy: parts
    vault.write_live("claude", LiveCredentials(secret=claude))
    vault.write_live("claude", LiveCredentials(secret=big_claude))  # the one exception
    assert vault.read_live("claude").secret == big_claude
    with pytest.raises(CredentialVaultError):
        vault._keychain_write("Navide secret x", big_claude)  # no other caller gets argv

    tool = FakeSecretTool()
    lvault, _ = _linux(tmp_path / "l", tool)
    lsecret = json.dumps({"k": "fake-" + "linux" * 2000})
    lvault.write_slot("codex", SLOT, LiveCredentials(secret=lsecret))

    def leaked(argv: list[str], secret: str) -> bool:
        encoded = base64.b64encode(secret.encode()).decode()
        joined = " ".join(argv)
        return any(piece in joined for piece in (secret, secret.encode().hex(), encoded[:40], "fake-"))

    allowed_hits = []
    for call in sec.calls:
        if call == ["-i"] or not any(leaked(call, s) for s in secrets_written):
            continue
        key = (call[0], call[call.index("-s") + 1])
        assert key in ARGV_SECRET_ALLOWLIST, call
        allowed_hits.append(key)
    assert allowed_hits == [("add-generic-password", "Claude Code-credentials")]
    for call in tool.calls:
        assert not leaked(call, lsecret), call


def test_secret_tool_runner_passes_the_value_on_stdin(monkeypatch) -> None:
    import subprocess

    from agent_team_backend import credential_vault

    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"], seen["input"] = argv, kwargs.get("input")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(credential_vault.subprocess, "run", fake_run)
    value = "navide-b64:" + "fake-" + "value"
    credential_vault._secret_tool_runner_for("/usr/bin/secret-tool")(["store", "--label=x", "service", "x"], value)
    assert value not in " ".join(seen["argv"]) and seen["input"] == value


@pytest.mark.parametrize("env,frozen,expected", [
    ({}, False, False),                                   # source checkout / dev
    ({}, True, True),                                     # the packaged app
    ({"AGENT_TEAM_DATA_DIR": "/tmp/x"}, True, False),     # isolated backend
    ({"NAVIDE_DEV_WEB": "1"}, True, False),               # dev web mode
])
def test_secret_store_only_in_the_packaged_app(tmp_path: Path, monkeypatch, env, frozen, expected) -> None:
    import sys

    from agent_team_backend import credential_vault

    for name in ("AGENT_TEAM_DATA_DIR", "NAVIDE_DEV_WEB"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    assert credential_vault.is_packaged_production_app() is expected

    sec = FakeSecurity()
    monkeypatch.setattr(credential_vault, "_default_security_runner", sec)
    monkeypatch.setattr(credential_vault.sys, "platform", "darwin")
    trash = Trash()
    vault = CredentialVault(root=tmp_path / "root", real_home=tmp_path / "home", trash=trash)
    legacy = _slot_file(vault)
    legacy.parent.mkdir(parents=True)
    legacy.write_text(_fake_secret("old"), encoding="utf-8", newline="")

    assert (vault.migrate_slot_files_to_secret_store() == 1) is expected
    vault.write_slot("codex", "other", LiveCredentials(secret=_fake_secret("n")))
    if expected:
        assert set(sec.items) == {"Navide CLI account codex-" + SLOT, "Navide CLI account codex-other"}
    else:
        # Files exactly as before: nothing moved, nothing in the Keychain.
        assert sec.calls == [] and trash.trashed == []
        assert legacy.exists() and _slot_file(vault).exists()
        assert (vault.slot_dir("codex", "other") / "auth.json").exists()
        assert vault.slot_secrets_in_plain_file() is False


def test_mac_read_falls_back_to_legacy_file(tmp_path: Path) -> None:
    vault, sec, _ = _mac(tmp_path)
    legacy = _slot_file(vault)
    legacy.parent.mkdir(parents=True)
    secret = _fake_secret("legacy")
    legacy.write_text(secret, encoding="utf-8", newline="")

    assert vault.read_slot("codex", SLOT).secret == secret
    assert sec.items == {}  # a read never migrates


def test_mac_write_replaces_legacy_file_and_trashes_it(tmp_path: Path) -> None:
    vault, sec, trash = _mac(tmp_path)
    legacy = _slot_file(vault)
    legacy.parent.mkdir(parents=True)
    legacy.write_text(_fake_secret("old"), encoding="utf-8", newline="")

    new = _fake_secret("new")
    vault.write_slot("codex", SLOT, LiveCredentials(secret=new))
    assert trash.trashed == [legacy]
    assert vault.read_slot("codex", SLOT).secret == new


def test_mac_keychain_failure_raises_and_writes_no_file(tmp_path: Path) -> None:
    vault, sec, _ = _mac(tmp_path)
    sec.fail_writes = True
    with pytest.raises(CredentialVaultError):
        vault.write_slot("codex", SLOT, LiveCredentials(secret=_fake_secret("a")))
    assert not _slot_file(vault).exists()


def test_mac_clear_and_delete_remove_the_keychain_item(tmp_path: Path) -> None:
    vault, sec, _ = _mac(tmp_path)
    vault.write_slot("codex", SLOT, LiveCredentials(secret=_fake_secret("a")))
    vault.write_slot("codex", SLOT, LiveCredentials(secret=None))
    assert sec.items == {}
    assert vault.slot_is_empty("codex", SLOT)

    vault.write_slot("kimi", SLOT, LiveCredentials(secret=_fake_secret("k")))
    vault.delete_slot_secrets("kimi", SLOT)
    assert sec.items == {}


def test_mac_scoped_slot_merges_inside_the_keychain(tmp_path: Path) -> None:
    vault, sec, _ = _mac(tmp_path)
    one = json.dumps({"type": "oauth", "access": "fake-" + "one"})
    two = json.dumps({"type": "oauth", "access": "fake-" + "two"})
    vault.write_slot("opencode", SLOT, LiveCredentials(secret=one), scope="anthropic")
    vault.write_slot("opencode", SLOT, LiveCredentials(secret=two), scope="openai")
    assert not (vault.slot_dir("opencode", SLOT) / "auth.json").exists()
    assert json.loads(vault.read_slot("opencode", SLOT, scope="anthropic").secret) == json.loads(one)
    assert json.loads(vault.read_slot("opencode", SLOT, scope="openai").secret) == json.loads(two)


def test_mac_plain_file_notice_is_off(tmp_path: Path) -> None:
    vault, _, _ = _mac(tmp_path)
    assert vault.slot_secrets_in_plain_file() is False


# ── migration ───────────────────────────────────────────────────────────────


def test_migration_moves_verifies_trashes_and_is_idempotent(tmp_path: Path) -> None:
    vault, sec, trash = _mac(tmp_path)
    files = {}
    for agent_key, name in (("codex", "auth.json"), ("kimi", "kimi-code.json"), ("cursor", "credential.json")):
        path = vault.slot_dir(agent_key, SLOT) / name
        path.parent.mkdir(parents=True)
        files[agent_key] = (path, _fake_secret(agent_key))
        path.write_text(files[agent_key][1], encoding="utf-8", newline="")
    archived = vault.slot_dir("codex", "gone.deleted-1") / "auth.json"
    archived.parent.mkdir(parents=True)
    archived.write_text(_fake_secret("gone"), encoding="utf-8", newline="")

    assert vault.migrate_slot_files_to_secret_store() == 3

    for agent_key, (path, secret) in files.items():
        assert not path.exists()
        assert vault.read_slot(agent_key, SLOT).secret == secret
    assert sorted(trash.trashed) == sorted(p for p, _ in files.values())
    assert archived.exists()  # a deleted account's archive is left alone

    calls_before = len(sec.calls)
    assert vault.migrate_slot_files_to_secret_store() == 0
    assert trash.trashed.__len__() == 3
    assert len(sec.calls) == calls_before  # nothing left to look at


def test_migration_resumes_after_an_interrupted_run(tmp_path: Path) -> None:
    vault, sec, trash = _mac(tmp_path)
    path = _slot_file(vault)
    path.parent.mkdir(parents=True)
    secret = _fake_secret("half")
    path.write_text(secret, encoding="utf-8", newline="")
    # Interrupted after the Keychain write, before the file went to the Trash.
    sec.items["Navide CLI account codex-" + SLOT] = "navide-b64:" + base64.b64encode(secret.encode()).decode()

    assert vault.migrate_slot_files_to_secret_store() == 1
    assert trash.trashed == [path]
    assert vault.read_slot("codex", SLOT).secret == secret


def test_migration_keeps_a_file_it_cannot_verify(tmp_path: Path) -> None:
    vault, sec, trash = _mac(tmp_path)
    path = _slot_file(vault)
    path.parent.mkdir(parents=True)
    path.write_text(_fake_secret("a"), encoding="utf-8", newline="")

    # The store write fails: the file stays where it is.
    sec.fail_writes = True
    assert vault.migrate_slot_files_to_secret_store() == 0
    assert path.exists() and trash.trashed == []

    # The store already holds something else: neither copy is touched.
    sec.fail_writes = False
    other = _fake_secret("other")
    sec.items["Navide CLI account codex-" + SLOT] = "navide-b64:" + base64.b64encode(other.encode()).decode()
    assert vault.migrate_slot_files_to_secret_store() == 0
    assert path.exists() and trash.trashed == []
    assert vault.read_slot("codex", SLOT).secret == other


def test_migration_skips_claude_and_api_key_markers(tmp_path: Path) -> None:
    vault, sec, trash = _mac(tmp_path)
    claude_file = vault.slot_dir("claude", SLOT) / ".credentials.json"
    claude_file.parent.mkdir(parents=True)
    claude_file.write_text(_fake_secret("c"), encoding="utf-8", newline="")
    assert vault.migrate_slot_files_to_secret_store() == 0
    assert claude_file.exists()


async def test_migrate_slot_secrets_runs_under_the_switch_locks(tmp_path: Path) -> None:
    vault, sec, trash = _mac(tmp_path)
    path = _slot_file(vault)
    path.parent.mkdir(parents=True)
    path.write_text(_fake_secret("a"), encoding="utf-8", newline="")
    await vault.migrate_slot_secrets()
    assert trash.trashed == [path]


# ── Linux ───────────────────────────────────────────────────────────────────


def test_linux_with_secret_service_stores_there(tmp_path: Path) -> None:
    tool = FakeSecretTool()
    vault, _ = _linux(tmp_path, tool)
    secret = _fake_secret("l")
    vault.write_slot("codex", SLOT, LiveCredentials(secret=secret))
    assert not _slot_file(vault).exists()
    assert list(tool.items) == ["Navide CLI account codex-" + SLOT]
    # The secret goes on stdin, never on the argv.
    assert all(secret not in " ".join(call) for call in tool.calls)
    assert vault.read_slot("codex", SLOT).secret == secret
    assert vault.slot_secrets_in_plain_file() is False


def test_linux_without_secret_service_writes_0600_and_flags_the_notice(tmp_path: Path) -> None:
    vault, _ = _linux(tmp_path, None)
    secret = _fake_secret("f")
    vault.write_slot("codex", SLOT, LiveCredentials(secret=secret))
    path = _slot_file(vault)
    assert path.exists()
    if sys.platform != "win32":  # NTFS has no POSIX mode bits
        assert path.stat().st_mode & 0o777 == 0o600
    assert vault.read_slot("codex", SLOT).secret == secret
    assert vault.slot_secrets_in_plain_file() is True
    assert vault.migrate_slot_files_to_secret_store() == 0
    assert path.exists()


def test_linux_secret_service_failure_falls_back_to_the_file(tmp_path: Path) -> None:
    vault, _ = _linux(tmp_path, FakeSecretTool(broken=True))
    secret = _fake_secret("b")
    vault.write_slot("codex", SLOT, LiveCredentials(secret=secret))
    assert _slot_file(vault).exists()
    assert vault.read_slot("codex", SLOT).secret == secret
    assert vault.slot_secrets_in_plain_file() is True


# ── store-then-file read for retired slots (line C's qwen migration) ────────


def test_read_and_discard_slot_document_reach_both_places(tmp_path: Path) -> None:
    vault, sec, trash = _mac(tmp_path)
    # In the store (a copy this branch already moved) ...
    stored = _fake_secret("q1")
    vault._write_slot_document("qwen", "s1", stored)
    assert vault.read_slot_document("qwen", "s1", "credential.json") == stored
    # ... or still a file, named explicitly once the vendor stops declaring one.
    legacy = vault.slot_dir("qwen", "s2") / "credential.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text(_fake_secret("q2"), encoding="utf-8", newline="")
    assert vault.read_slot_document("qwen", "s2", "credential.json") == _fake_secret("q2")

    assert vault.discard_slot_document("qwen", "s1", "credential.json") is True
    assert vault.discard_slot_document("qwen", "s2", "credential.json") is True
    assert trash.trashed == [legacy]
    assert sec.items == {}
    assert vault.read_slot_document("qwen", "s1", "credential.json") is None
    assert vault.discard_slot_document("qwen", "s1", "credential.json") is False


# ── one-time Trash notice ───────────────────────────────────────────────────


class _Kv:
    def __init__(self) -> None:
        self.data: dict = {}

    def kv_get(self, key):
        return self.data.get(key)

    def kv_set(self, key, value, *, now):
        self.data[key] = value


async def test_migrate_slot_secrets_counts_trashed_files(tmp_path: Path) -> None:
    vault, sec, trash = _mac(tmp_path)
    assert await vault.migrate_slot_secrets() == 0
    path = _slot_file(vault)
    path.parent.mkdir(parents=True)
    path.write_text(_fake_secret("a"), encoding="utf-8", newline="")
    assert await vault.migrate_slot_secrets() == 1
    assert await vault.migrate_slot_secrets() == 0


def test_trash_notice_shows_exactly_once() -> None:
    from agent_team_backend.credential_vault import record_slot_trash_notice, take_slot_trash_notice

    db = _Kv()
    assert take_slot_trash_notice(db, now=1) is False
    record_slot_trash_notice(db, now=2)
    assert take_slot_trash_notice(db, now=3) is True
    assert take_slot_trash_notice(db, now=4) is False


async def test_trash_notice_handler_answers_once_after_the_move(monkeypatch) -> None:
    from agent_team_backend import app, ws_handlers
    from agent_team_backend.credential_vault import record_slot_trash_notice

    sent: list = []

    class _Session:
        async def send_json(self, data):
            sent.append(data)

    app.slot_migration_finished.set()
    record_slot_trash_notice(app.database, now=1)
    handler = ws_handlers.cli_profiles_sign_in_trash_notice
    await handler(_Session(), "m1", "cli_profiles.sign_in_trash_notice", {})
    await handler(_Session(), "m2", "cli_profiles.sign_in_trash_notice", {})
    assert [m["payload"]["show"] for m in sent] == [True, False]


# ── pre-login snapshot ──────────────────────────────────────────────────────


def test_pre_login_snapshot_goes_to_the_trash(tmp_path: Path) -> None:
    vault, _, trash = _mac(tmp_path)
    snap = vault._pre_login_snapshot_path("codex", SLOT)
    snap.parent.mkdir(parents=True)
    snap.write_text(json.dumps({"secret": "fake-" + "snap", "scope": None}), encoding="utf-8")
    vault.delete_slot_secrets("codex", SLOT)
    assert trash.trashed == [snap] and not snap.exists()


def test_pre_login_snapshot_trash_failure_still_ends_sign_in_and_retries_at_start(tmp_path: Path, caplog) -> None:
    state = {"broken": True}
    trashed: list[Path] = []

    def flaky(path: Path) -> None:
        if state["broken"]:
            raise OSError("no trash on this volume")
        trashed.append(path)
        path.unlink()

    vault = CredentialVault(
        root=tmp_path / "root", real_home=tmp_path / "home",
        security_runner=FakeSecurity(), platform="darwin", trash=flaky,
    )
    snap = vault._pre_login_snapshot_path("codex", SLOT)
    snap.parent.mkdir(parents=True)
    marker = "fake-" + "snapshot-secret"
    snap.write_text(json.dumps({"secret": marker, "scope": None}), encoding="utf-8")

    vault.delete_slot_secrets("codex", SLOT)
    assert not vault.login_pending("codex", SLOT)  # the sign-in ended normally
    leftover = snap.with_name(snap.name + ".trash-pending")
    assert leftover.exists()  # never a permanent delete
    assert marker not in caplog.text

    assert vault.trash_leftover_pre_login_snapshots() == 0  # still refused: kept
    assert leftover.exists()
    state["broken"] = False
    assert vault.trash_leftover_pre_login_snapshots() == 1  # next start
    assert trashed == [leftover] and not leftover.exists()
    assert vault.trash_leftover_pre_login_snapshots() == 0
