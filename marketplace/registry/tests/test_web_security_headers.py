"""The website is script-free: every HTML page carries a Content-Security-Policy
without script-src, and no template can carry script. The one exception is the
detail page's Copy buttons, allowed by their script's hash and nothing else."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from registry.app import create_app
from registry.copy_button import COPY_SCRIPT_HASH
from tests.fixtures import build_package, valid_manifest
from tests.phase2_helpers import cloud_settings, make_client, sign_in

TEMPLATES = Path(__file__).parents[1] / "registry" / "web_templates"


def _directives(policy: str) -> dict[str, str]:
    out = {}
    for part in policy.split(";"):
        name, _, value = part.strip().partition(" ")
        out[name] = value
    return out


def _publish(client: TestClient) -> None:
    resp = client.post(
        "/api/publish",
        files={"package": ("pkg.vsix", build_package(manifest=valid_manifest()), "application/zip")},
    )
    assert resp.status_code == 201, resp.text


def test_html_pages_carry_a_script_free_policy(client: TestClient) -> None:
    _publish(client)
    for path in ("/", "/?q=hello", "/removed"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        policy = _directives(resp.headers["content-security-policy"])
        assert policy["default-src"] == "'none'"
        assert "script-src" not in policy
        assert policy["style-src"] == "'self'"
        assert policy["img-src"] == "'self' data:"
        assert policy["frame-ancestors"] == "'none'"
        assert policy["base-uri"] == "'none'"
        assert policy["form-action"].split()[0] == "'self'"


def test_detail_page_allows_only_the_copy_script_by_hash(client: TestClient) -> None:
    _publish(client)
    resp = client.get("/extensions/acme/hello")
    headers = resp.headers.get_list("content-security-policy")
    assert len(headers) == 1
    policy = _directives(headers[0])
    assert policy["script-src"] == COPY_SCRIPT_HASH
    assert policy["default-src"] == "'none'"
    assert policy["style-src"] == "'self'"
    assert policy["frame-ancestors"] == "'none'"
    assert policy["base-uri"] == "'none'"


def test_rendered_copy_script_matches_the_policy_hash(client: TestClient) -> None:
    # A whitespace change in the template would make the CSP silently block the
    # script and hide the Copy buttons: hash what the page actually serves.
    import base64
    import hashlib

    _publish(client)
    resp = client.get("/extensions/acme/hello")
    scripts = re.findall(r"<script>(.*?)</script>", resp.text, re.DOTALL)
    assert len(scripts) == 1
    digest = base64.b64encode(hashlib.sha256(scripts[0].encode("utf-8")).digest()).decode("ascii")
    served = f"'sha256-{digest}'"
    assert served == COPY_SCRIPT_HASH
    assert _directives(resp.headers["content-security-policy"])["script-src"] == served


def test_form_action_allows_the_cli_loopback_and_navide_auth(tmp_path) -> None:
    client = make_client(cloud_settings(tmp_path))
    sign_in(client)
    resp = client.get("/publisher/claim")
    form_action = _directives(resp.headers["content-security-policy"])["form-action"].split()
    assert form_action == ["'self'", "http://127.0.0.1:*", "https://auth.example.test"]


def test_json_api_and_package_assets_keep_their_own_headers(client: TestClient) -> None:
    _publish(client)
    assert "content-security-policy" not in client.get("/api/extensions").headers
    asset = client.get("/extensions/acme/hello/1.0.0/assets/icon.png")
    assert asset.headers.get("content-security-policy", "").startswith("default-src 'none'; sandbox")


def test_policy_is_added_under_a_root_path(tmp_path) -> None:
    from registry.config import VERIFIER_ACCEPTING, Settings

    client = TestClient(
        create_app(
            Settings(
                data_dir=tmp_path,
                verifier_kind=VERIFIER_ACCEPTING,
                require_signature=False,
                require_auth=False,
                root_path="/registry",
            )
        )
    )
    assert "frame-ancestors 'none'" in client.get("/registry/").headers["content-security-policy"]


def test_templates_contain_no_script() -> None:
    inline_handler = re.compile(r"\son[a-z]+\s*=", re.IGNORECASE)
    for template in TEMPLATES.glob("*.html"):
        text = template.read_text(encoding="utf-8")
        if template.name == "detail.html":
            # Only the hashed Copy script, injected from registry.copy_button.
            assert text.count("<script>{{ copy_script }}</script>") == 1
            text = text.replace("<script>{{ copy_script }}</script>", "")
        if template.name == "account_delete.html":
            # Only the hashed deletion script, injected from registry.account_delete_web.
            assert text.count("<script>{{ delete_script }}</script>") == 1
            text = text.replace("<script>{{ delete_script }}</script>", "")
        assert "<script" not in text.lower(), template.name
        assert "javascript:" not in text.lower(), template.name
        assert not inline_handler.search(text), template.name
