"""Admin-created publishers skip review, not the secret scan, and an admin
can rescan a published version (the disclosure is signed again; the review
status never moves)."""

from __future__ import annotations

import base64
import hashlib

from cryptography.hazmat.primitives import serialization
from sqlmodel import Session, select

from registry.models import ExtensionVersion, RegistryAudit
from registry.plugin_contract import disclosure_contract
from registry.signing import canonical_json, generate_keypair, sign_digest
from registry.similarity import check_extension_name
from tests.conftest import SignedEnv
from tests.fixtures import build_v2_package, contract_manifest

ADMIN = {"X-Admin-Token": "official-admin-token"}
# Built at run time so no credential-shaped literal sits in the repository.
FAKE_AWS_KEY = b"AKIA" + b"Z" * 16


def _manifest() -> dict:
    manifest = contract_manifest("fs-scopes-declared.json")
    manifest.update(id="acme.scoped", publisher="acme")
    return manifest


def _publish(env: SignedEnv, package: bytes):
    return env.client.post(
        "/api/publish",
        params={"signature": env.sign(hashlib.sha256(package).hexdigest()), "target": "universal"},
        files={"package": ("plugin.vsix", package, "application/zip")},
        headers={"Authorization": f"Bearer {env.token}"},
    )


def _leaky_package() -> bytes:
    return build_v2_package(_manifest(), extra_files={"dist/leak.js": b"const k = '" + FAKE_AWS_KEY + b"';\n"})


def _session(env: SignedEnv) -> Session:
    return Session(env.client.app.state.registry.engine)


def _forget_secret_scan(env: SignedEnv) -> None:
    """What a version published before the fix stores: no secret scan."""
    with _session(env) as session:
        for row in session.exec(select(ExtensionVersion)).all():
            row.review_report = {}
            session.add(row)
        session.commit()


def _verify(env: SignedEnv, value: dict, signature: str) -> None:
    key = serialization.load_pem_public_key(env.registry_signer_public_pem.encode("ascii"))
    key.verify(base64.b64decode(signature), canonical_json(value))


def _version(env: SignedEnv) -> dict:
    return env.client.get("/api/extensions/acme/scoped").json()["versions"][0]


def test_admin_publisher_publish_runs_the_secret_scan(signed_env: SignedEnv) -> None:
    assert _publish(signed_env, build_v2_package(_manifest())).status_code == 201
    scan = _version(signed_env)["registry"]["scan"]
    assert scan["secretScan"] == "clean"
    assert scan["secretFindings"] == 0
    assert scan["scannedAt"] is not None


def test_admin_publisher_findings_hold_the_upload_for_review(signed_env: SignedEnv) -> None:
    resp = _publish(signed_env, _leaky_package())
    assert resp.status_code == 201, resp.text
    assert resp.json()["review_status"] == "pending"
    # Not public and not signed until an admin decides.
    assert signed_env.client.get("/api/extensions/acme/scoped").status_code == 404
    items = signed_env.client.get("/api/admin/review", headers=ADMIN).json()["items"]
    assert [i["identity"] for i in items] == ["acme.scoped"]
    assert items[0]["secret_findings"] == [{"path": "dist/leak.js", "line": 1, "rule": "AWS access key id"}]
    version = _manifest()["version"]
    url = f"/api/admin/review/acme/scoped/{version}/approve"
    body = {"artifacts": items[0]["artifacts"]}
    assert signed_env.client.post(url, json=body, headers=ADMIN).status_code == 409
    body["acknowledge_secret_findings"] = True
    assert signed_env.client.post(url, json=body, headers=ADMIN).status_code == 200
    assert _version(signed_env)["registry"]["scan"]["secretScan"] == "findings"


def test_rescan_writes_the_secret_scan_back_and_signs_the_disclosure_again(signed_env: SignedEnv) -> None:
    assert _publish(signed_env, build_v2_package(_manifest())).status_code == 201
    _forget_secret_scan(signed_env)
    assert _version(signed_env)["registry"]["scan"]["secretScan"] == "not-run"
    version = _manifest()["version"]

    resp = signed_env.client.post(f"/api/admin/review/acme/scoped/{version}/rescan", headers=ADMIN)
    assert resp.status_code == 200, resp.text
    assert resp.json()["artifacts"] == [{"target": "universal", "review_status": "approved", "secret_findings": []}]

    row = _version(signed_env)
    assert row["registry"]["scan"]["secretScan"] == "clean"
    assert row["registry"]["review"]["status"] == "not-required"
    attestation = row["disclosure_envelope"]
    assert attestation["artifactDigest"] == row["registry_envelope"]["artifactDigest"]
    assert attestation["scanDigest"] == hashlib.sha256(
        disclosure_contract.canonical_contract_json(row["scan"]).encode("ascii")
    ).hexdigest()
    _verify(signed_env, attestation, row["disclosure_signature"])
    _verify(signed_env, row["registry_envelope"], row["registry_signature"])
    with _session(signed_env) as session:
        audits = session.exec(select(RegistryAudit).where(RegistryAudit.action == "version.rescan")).all()
    assert [(a.actor, a.target, a.detail) for a in audits] == [
        ("admin-token", f"package:acme.scoped@{version}", {"secret_findings": {"universal": 0}})
    ]


def test_rescan_reports_findings_without_moving_the_review_status(signed_env: SignedEnv) -> None:
    assert _publish(signed_env, _leaky_package()).status_code == 201
    items = signed_env.client.get("/api/admin/review", headers=ADMIN).json()["items"]
    version = _manifest()["version"]
    approve = {"artifacts": items[0]["artifacts"], "acknowledge_secret_findings": True}
    assert signed_env.client.post(
        f"/api/admin/review/acme/scoped/{version}/approve", json=approve, headers=ADMIN
    ).status_code == 200
    _forget_secret_scan(signed_env)

    resp = signed_env.client.post(f"/api/admin/review/acme/scoped/{version}/rescan", headers=ADMIN)
    assert resp.status_code == 200, resp.text
    [artifact] = resp.json()["artifacts"]
    assert artifact["review_status"] == "approved"
    assert artifact["secret_findings"] == [{"path": "dist/leak.js", "line": 1, "rule": "AWS access key id"}]
    row = _version(signed_env)
    assert row["registry"]["scan"]["secretScan"] == "findings"
    assert row["registry"]["review"]["status"] == "approved"
    assert "AKIA" not in resp.text


def test_rescan_needs_the_admin_token(signed_env: SignedEnv) -> None:
    assert _publish(signed_env, build_v2_package(_manifest())).status_code == 201
    url = f"/api/admin/review/acme/scoped/{_manifest()['version']}/rescan"
    assert signed_env.client.post(url).status_code == 401
    assert signed_env.client.post(url, headers={"X-Admin-Token": "wrong"}).status_code == 401
    assert signed_env.client.post(url, headers={"Authorization": f"Bearer {signed_env.token}"}).status_code == 401


def test_rescan_of_a_version_with_nothing_published_is_refused(signed_env: SignedEnv) -> None:
    assert _publish(signed_env, _leaky_package()).status_code == 201  # pending
    url = f"/api/admin/review/acme/scoped/{_manifest()['version']}/rescan"
    assert signed_env.client.post(url, headers=ADMIN).status_code == 409


def test_admin_publisher_with_findings_is_not_held_by_name_similarity(signed_env: SignedEnv) -> None:
    # Another publisher's navide.scoped makes acme.navide-scoped a blocking
    # name for a reviewed submission; an admin-created publisher only gets
    # the secret scan, so acknowledging the finding publishes it.
    navide_private, navide_public = generate_keypair()
    navide_token = "tok-navide-" + "fixture"
    assert signed_env.client.post(
        "/api/publishers",
        json={"name": "navide", "public_key": navide_public, "token": navide_token},
        headers=ADMIN,
    ).status_code == 201
    other = _manifest()
    other.update(id="navide.scoped", publisher="navide")
    package = build_v2_package(other)
    assert signed_env.client.post(
        "/api/publish",
        params={"signature": sign_digest(navide_private, hashlib.sha256(package).hexdigest()), "target": "universal"},
        files={"package": ("plugin.vsix", package, "application/zip")},
        headers={"Authorization": f"Bearer {navide_token}"},
    ).status_code == 201
    assert [f.tier for f in check_extension_name("acme", "navide-scoped", [("navide", "scoped")])] == ["block"]

    manifest = _manifest()
    manifest.update(id="acme.navide-scoped")
    leaky = build_v2_package(manifest, extra_files={"dist/leak.js": b"const k = '" + FAKE_AWS_KEY + b"';\n"})
    resp = _publish(signed_env, leaky)
    assert resp.status_code == 201, resp.text
    assert resp.json()["review_status"] == "pending"
    [item] = signed_env.client.get("/api/admin/review", headers=ADMIN).json()["items"]
    assert item["similarity"] == [] and item["similarity_blocked"] is False
    resp = signed_env.client.post(
        f"/api/admin/review/acme/navide-scoped/{manifest['version']}/approve",
        json={"artifacts": item["artifacts"], "acknowledge_secret_findings": True},
        headers=ADMIN,
    )
    assert resp.status_code == 200, resp.text
    version = signed_env.client.get("/api/extensions/acme/navide-scoped").json()["versions"][0]
    assert version["registry"]["scan"]["secretScan"] == "findings"
    assert version["registry"]["scan"]["similarityWarning"] is False


def test_rescan_of_a_missing_stored_package_writes_nothing(signed_env: SignedEnv) -> None:
    assert _publish(signed_env, build_v2_package(_manifest())).status_code == 201
    _forget_secret_scan(signed_env)
    before = _version(signed_env)
    state = signed_env.client.app.state.registry
    with _session(signed_env) as session:
        [row] = session.exec(select(ExtensionVersion)).all()
        state.storage.delete(row.package_key)

    resp = signed_env.client.post(f"/api/admin/review/acme/scoped/{_manifest()['version']}/rescan", headers=ADMIN)
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"]["code"] == "ARTIFACT_MISSING"
    after = _version(signed_env)
    assert after["registry"]["scan"]["secretScan"] == "not-run"
    assert after["disclosure_envelope"] == before["disclosure_envelope"]
    assert after["scan"] == before["scan"]
    with _session(signed_env) as session:
        assert session.exec(select(RegistryAudit).where(RegistryAudit.action == "version.rescan")).all() == []
