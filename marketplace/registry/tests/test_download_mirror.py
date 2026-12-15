"""Public downloads redirect to the mirror for blobs the mirror manifest lists."""

from __future__ import annotations

import copy
import logging
import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from registry import blocklist
from registry.app import create_app
from registry.config import VERIFIER_ACCEPTING, Settings, load_settings
from registry.models import ExtensionVersion

from tests.fixtures import build_package, build_v2_package, contract_manifest, valid_manifest

MIRROR = "https://mirror.example.test/extensions"
ADMIN = "mirror-admin"  # noqa: S105 - test fixture token
PUBLISHER_TOKEN = "tok-" + "acme-mirror"
URL = "/api/extensions/acme/hello/1.0.0/download"
DIGEST = "ab" * 32


def _client(tmp_path: Path, *, base: str | None = MIRROR, manifest: bool = True) -> TestClient:
    settings = Settings(
        data_dir=tmp_path,
        verifier_kind=VERIFIER_ACCEPTING,
        require_signature=False,
        require_auth=False,
        admin_token=ADMIN,
        mirror_base_url=base,
        mirror_manifest=tmp_path / "mirror-verified.txt" if manifest else None,
    )
    client = TestClient(create_app(settings), follow_redirects=False)
    resp = client.post(
        "/api/publishers",
        json={"name": "acme", "token": PUBLISHER_TOKEN},
        headers={"X-Admin-Token": ADMIN},
    )
    assert resp.status_code == 201, resp.text
    return client


def _publish(client: TestClient, data: bytes, **params) -> None:
    resp = client.post(
        "/api/publish",
        params=params,
        headers={"Authorization": f"Bearer {PUBLISHER_TOKEN}"},
        files={"package": ("pkg.vsix", data, "application/zip")},
    )
    assert resp.status_code == 201, resp.text


def _v2_package(version: str) -> bytes:
    manifest = copy.deepcopy(contract_manifest())
    manifest.update(id="acme.files", publisher="acme", version=version)
    return build_v2_package(manifest)


def _session(client: TestClient) -> Session:
    return Session(client.app.state.registry.engine)


def _row(client: TestClient, version: str = "1.0.0") -> ExtensionVersion:
    with _session(client) as session:
        return session.exec(select(ExtensionVersion).where(ExtensionVersion.version == version)).one()


def _write_manifest(tmp_path: Path, text: str) -> None:
    path = tmp_path / "mirror-verified.txt"
    path.write_text(text)
    # A rewrite inside one mtime tick must still count as a change.
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))


def _list(tmp_path: Path, *rows: ExtensionVersion) -> None:
    _write_manifest(tmp_path, "".join(f"{r.package_key} {r.package_digest}\n" for r in rows))


def _downloads(client: TestClient) -> int:
    return client.get("/api/extensions/acme/hello").json()["download_count"]


@pytest.fixture()
def client(tmp_path) -> TestClient:
    return _client(tmp_path)


def test_listed_version_redirects_with_digest_and_no_store(client: TestClient, tmp_path: Path) -> None:
    _publish(client, build_package())
    row = _row(client)
    # The manifest copies package_digest as publish stores it: bare lowercase hex.
    assert re.fullmatch(r"[0-9a-f]{64}", row.package_digest)
    _list(tmp_path, row)

    resp = client.get(URL)
    assert resp.status_code == 302
    assert resp.headers["location"] == f"{MIRROR}/{row.package_key}"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["x-package-digest"] == row.package_digest
    assert _downloads(client) == 1


def test_redirect_counts_every_download(client: TestClient, tmp_path: Path) -> None:
    _publish(client, build_package())
    _list(tmp_path, _row(client))
    for _ in range(3):
        assert client.get(URL).status_code == 302
    assert _downloads(client) == 3


def test_prerelease_redirects(client: TestClient, tmp_path: Path) -> None:
    _publish(client, _v2_package("2.0.0-beta.1"))
    row = _row(client, "2.0.0-beta.1")
    assert row.channel == "pre-release"
    _list(tmp_path, row)
    resp = client.get("/api/extensions/acme/files/2.0.0-beta.1/download")
    assert resp.status_code == 302
    assert resp.headers["location"] == f"{MIRROR}/{row.package_key}"


def test_manifest_is_read_at_startup(tmp_path: Path, caplog) -> None:
    _write_manifest(tmp_path, f"acme/hello/1.0.0/universal/package.vsix {DIGEST}\n")
    with caplog.at_level(logging.INFO, logger="registry.mirror"):
        client = _client(tmp_path)
    assert "lists 1 packages" in caplog.text
    assert client.app.state.registry.mirror.digest_for("acme/hello/1.0.0/universal/package.vsix") == DIGEST


def test_manifest_change_is_picked_up(client: TestClient, tmp_path: Path) -> None:
    _publish(client, build_package())
    row = _row(client)
    assert client.get(URL).status_code == 200
    _list(tmp_path, row)
    assert client.get(URL).status_code == 302
    _write_manifest(tmp_path, "")
    assert client.get(URL).status_code == 200


def test_unlisted_version_streams(client: TestClient, tmp_path: Path) -> None:
    data = build_package()
    _publish(client, data)
    _publish(client, build_package(manifest=valid_manifest(version="1.1.0")))
    _list(tmp_path, _row(client, "1.1.0"))
    resp = client.get(URL)
    assert resp.status_code == 200
    assert resp.content == data
    assert "location" not in resp.headers
    assert _downloads(client) == 1


def test_digest_mismatch_streams_and_warns(client: TestClient, tmp_path: Path, caplog) -> None:
    data = build_package()
    _publish(client, data)
    _write_manifest(tmp_path, f"{_row(client).package_key} {DIGEST}\n")
    with caplog.at_level(logging.WARNING):
        resp = client.get(URL)
    assert resp.status_code == 200
    assert resp.content == data
    assert "digest differs" in caplog.text
    assert _downloads(client) == 1


@pytest.mark.parametrize(
    "bad_line",
    [
        "not a manifest line at all",
        "acme/hello/1.0.0/universal/package.vsix not-a-digest",
        f"acme/hello/1.0.0/universal/package.vsix sha256:{DIGEST}",
    ],
)
def test_malformed_manifest_streams_and_warns(client: TestClient, tmp_path: Path, caplog, bad_line: str) -> None:
    _publish(client, build_package())
    row = _row(client)
    # One bad line voids the whole file, valid lines included.
    _write_manifest(tmp_path, f"{row.package_key} {row.package_digest}\n{bad_line}\n")
    with caplog.at_level(logging.WARNING):
        assert client.get(URL).status_code == 200
    assert "downloads stream" in caplog.text


def test_missing_or_unreadable_manifest_streams_and_warns(client: TestClient, tmp_path: Path, caplog) -> None:
    _publish(client, build_package())
    _list(tmp_path, _row(client))
    assert client.get(URL).status_code == 302
    (tmp_path / "mirror-verified.txt").unlink()
    with caplog.at_level(logging.WARNING):
        assert client.get(URL).status_code == 200
    assert "missing" in caplog.text
    (tmp_path / "mirror-verified.txt").write_bytes(b"\xff\xfe\x00")
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        assert client.get(URL).status_code == 200
    assert "unreadable" in caplog.text


def test_comments_and_blank_lines_are_ignored(client: TestClient, tmp_path: Path) -> None:
    _publish(client, build_package())
    row = _row(client)
    _write_manifest(tmp_path, f"# verified list\n\n{row.package_key}  {row.package_digest.upper()}\n")
    assert client.get(URL).status_code == 302


@pytest.mark.parametrize("missing", ["base", "manifest"])
def test_both_settings_are_needed(tmp_path: Path, missing: str) -> None:
    client = _client(tmp_path, base=None if missing == "base" else MIRROR, manifest=missing != "manifest")
    data = build_package()
    _publish(client, data)
    _list(tmp_path, _row(client))
    resp = client.get(URL)
    assert resp.status_code == 200
    assert resp.content == data


def test_yanked_version_streams(client: TestClient, tmp_path: Path) -> None:
    data = build_package()
    _publish(client, data)
    _list(tmp_path, _row(client))
    assert client.post(
        "/api/extensions/acme/hello/1.0.0/yank",
        headers={"Authorization": f"Bearer {PUBLISHER_TOKEN}"},
    ).status_code == 200
    resp = client.get(URL)
    assert resp.status_code == 200
    assert resp.content == data


def test_blocked_digest_is_refused_not_redirected(client: TestClient, tmp_path: Path) -> None:
    _publish(client, build_package())
    row = _row(client)
    _list(tmp_path, row)
    with _session(client) as session:
        blocklist.block_digests(session, [row.package_digest], reason="test", digest_reason=None, created_by="test")
        session.commit()
    resp = client.get(URL)
    assert resp.status_code == 403
    assert "location" not in resp.headers


def test_blocked_package_is_not_redirected(client: TestClient, tmp_path: Path) -> None:
    _publish(client, build_package())
    _list(tmp_path, _row(client))
    assert client.post(
        "/api/admin/blocklist",
        json={"kind": "package", "value": "acme.hello", "reason": "test"},
        headers={"X-Admin-Token": ADMIN},
    ).status_code == 201
    resp = client.get(URL)
    assert resp.status_code != 302
    assert "location" not in resp.headers


def test_testplace_build_is_never_redirected(client: TestClient, tmp_path: Path) -> None:
    _publish(client, _v2_package("1.0.0"), channel="testplace")
    _list(tmp_path, _row(client))
    assert client.get("/api/extensions/acme/files/1.0.0/download").status_code == 404
    # The testplace route is unchanged: it still asks for an account first.
    assert client.get("/api/testplace/acme/files/1.0.0/download").status_code == 401


# -- settings ---------------------------------------------------------------
def test_mirror_settings_from_environment(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("REGISTRY_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("REGISTRY_MIRROR_BASE_URL", raising=False)
    monkeypatch.delenv("REGISTRY_MIRROR_MANIFEST", raising=False)
    unset = load_settings()
    assert unset.mirror_base_url is None and unset.mirror_manifest is None
    monkeypatch.setenv("REGISTRY_MIRROR_BASE_URL", " https://mirror.example.test/extensions/ ")
    monkeypatch.setenv("REGISTRY_MIRROR_MANIFEST", " /data/mirror-verified.txt ")
    configured = load_settings()
    assert configured.mirror_base_url == MIRROR
    assert configured.mirror_manifest == Path("/data/mirror-verified.txt")
    monkeypatch.setenv("REGISTRY_MIRROR_BASE_URL", "")
    monkeypatch.setenv("REGISTRY_MIRROR_MANIFEST", "")
    blank = load_settings()
    assert blank.mirror_base_url is None and blank.mirror_manifest is None


@pytest.mark.parametrize("value", ["http://mirror.example.test/x", "mirror.example.test", "https://"])
def test_mirror_base_url_must_be_https(tmp_path: Path, value: str) -> None:
    with pytest.raises(ValueError):
        Settings(data_dir=tmp_path, mirror_base_url=value)
