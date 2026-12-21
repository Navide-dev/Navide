"""The account-deletion page (account_delete_web.py): served on the console
whether or not the reset relay is set up, in three languages, calling
navide-server straight from the browser and nothing else."""

from __future__ import annotations

import base64
import hashlib
import re

import pytest
from fastapi.testclient import TestClient

from registry.account_delete_text import LANGS, TEXT, pick
from registry.account_delete_web import DELETE_SCRIPT, DELETE_SCRIPT_HASH
from registry.app import create_app
from registry.config import DEFAULT_ACCOUNT_API_ORIGIN, Settings, load_settings
from tests.phase2_helpers import cloud_settings

STORE = "https://marketplace.example.test"
DEV = "https://cloud.example.test"
LEGACY = "server.example.test"
PREFIX = "/registry"


def _client(tmp_path, **overrides) -> TestClient:
    settings = cloud_settings(
        tmp_path,
        require_auth=False,
        root_path=PREFIX,
        auth_return_url=f"https://{LEGACY}{PREFIX}/auth/callback",
        store_origin=STORE,
        developer_origin=DEV,
        legacy_hosts=(LEGACY,),
        **overrides,
    )
    return TestClient(create_app(settings), base_url=DEV, follow_redirects=False)


@pytest.fixture()
def dev(tmp_path) -> TestClient:
    return _client(tmp_path)


def test_page_is_served_without_the_reset_relay(dev) -> None:
    resp = dev.get("/account/delete")
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"
    assert '<meta name="robots" content="noindex, nofollow">' in resp.text


def test_only_the_page_script_runs_and_it_only_reaches_navide_server(dev) -> None:
    resp = dev.get("/account/delete")
    csp = resp.headers["content-security-policy"]
    assert csp.startswith("default-src 'none'")
    assert f"script-src {DELETE_SCRIPT_HASH}" in csp
    assert f"connect-src {DEFAULT_ACCOUNT_API_ORIGIN}" in csp
    [inline] = re.findall(r"<script>(.*?)</script>", resp.text, re.S)
    assert inline == DELETE_SCRIPT
    digest = base64.b64encode(hashlib.sha256(inline.encode()).digest()).decode()
    assert DELETE_SCRIPT_HASH == f"'sha256-{digest}'"
    assert f'data-api="{DEFAULT_ACCOUNT_API_ORIGIN}"' in resp.text


def test_forms_post_nowhere_and_cannot_be_sent_without_the_script(dev) -> None:
    page = dev.get("/account/delete").text
    [text] = re.findall(r'<section class="panel narrow" id="account-delete".*?</section>', page, re.S)
    assert "<form" in text
    assert "action=" not in text
    assert text.count("<button type=\"submit\" disabled>") == 2
    # Nothing typed comes back filled in.
    assert "value=" not in text


def test_the_registry_relays_no_deletion(dev) -> None:
    for step in ("request", "confirm"):
        assert dev.post(f"/account/delete/{step}", data={"email": "a@example.com"}).status_code in (404, 405)


@pytest.mark.parametrize("lang", LANGS)
def test_each_language_says_what_is_deleted_and_that_it_is_final(dev, lang) -> None:
    resp = dev.get("/account/delete", params={"lang": lang})
    text = TEXT[lang]
    assert f'<html lang="{lang}">' in resp.text
    assert text["heading"] in resp.text
    assert text["warn"] in resp.text
    for item in text["data_items"]:
        assert item in resp.text
    for message in text["errors"].values():
        assert message in resp.text


def test_every_language_has_the_same_words() -> None:
    for lang in LANGS:
        assert TEXT[lang].keys() == TEXT["en"].keys()
        assert TEXT[lang]["errors"].keys() == TEXT["en"]["errors"].keys()
        assert len(TEXT[lang]["data_items"]) == len(TEXT["en"]["data_items"])


@pytest.mark.parametrize(
    ("query", "accept", "expected"),
    [
        ("ja", "zh-TW", "ja"),
        ("", "zh-TW,zh;q=0.9", "zh-TW"),
        ("", "zh-CN", "zh-TW"),
        ("", "ja-JP,en;q=0.5", "ja"),
        ("", "fr-FR,ja;q=0.8,en;q=0.9", "en"),
        ("", "fr-FR", "en"),
        ("", "", "en"),
        ("xx", "ja;q=0", "en"),
    ],
)
def test_language_choice(query, accept, expected) -> None:
    assert pick(query, accept) == expected


def test_accept_language_picks_the_page_language(dev) -> None:
    resp = dev.get("/account/delete", headers={"accept-language": "ja-JP"})
    assert '<html lang="ja">' in resp.text


def test_api_origin_is_a_setting(tmp_path) -> None:
    dev = _client(tmp_path, account_api_origin="https://server-staging.example.test")
    resp = dev.get("/account/delete")
    assert "connect-src https://server-staging.example.test" in resp.headers["content-security-policy"]
    assert 'data-api="https://server-staging.example.test"' in resp.text


@pytest.mark.parametrize("value", ["ftp://a.example", "https://a.example/api", "https://a.example/"])
def test_invalid_api_origin_is_refused(tmp_path, value) -> None:
    with pytest.raises(ValueError):
        Settings(data_dir=tmp_path, account_api_origin=value)


def test_api_origin_loads_from_the_environment(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("REGISTRY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REGISTRY_TRUST_PROFILE", "self-hosted-dev")
    assert load_settings().account_api_origin == DEFAULT_ACCOUNT_API_ORIGIN
    monkeypatch.setenv("REGISTRY_ACCOUNT_API_ORIGIN", "https://server-staging.example.test/")
    assert load_settings().account_api_origin == "https://server-staging.example.test"
