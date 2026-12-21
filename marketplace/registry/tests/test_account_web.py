"""The password-reset and account-deletion pages (account_web.py): plain
forms whose posts the registry relays, server to server, to navide-server's
/api/account/* on a stand-in navide-server on loopback."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from registry.app import create_app
from registry.config import Settings, load_settings
from tests.phase2_helpers import cloud_settings

STORE = "https://marketplace.example.test"
DEV = "https://cloud.example.test"
LEGACY = "server.example.test"
PREFIX = "/registry"


class FakeServer:
    """Records each request and answers with the configured status and body."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.status = 200
        self.body: dict = {"ok": True}
        self.headers: list[tuple[str, str]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                fake.requests.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "json": json.loads(self.rfile.read(length) or b"{}"),
                    }
                )
                payload = json.dumps(fake.body).encode()
                self.send_response(fake.status)
                self.send_header("Content-Type", "application/json")
                for name, value in fake.headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def fake():
    server = FakeServer()
    yield server
    server.close()


def _settings(tmp_path, **overrides) -> Settings:
    return cloud_settings(
        tmp_path,
        require_auth=False,
        root_path=PREFIX,
        auth_return_url=f"https://{LEGACY}{PREFIX}/auth/callback",
        store_origin=STORE,
        developer_origin=DEV,
        legacy_hosts=(LEGACY,),
        **overrides,
    )


def _clients(app) -> dict[str, TestClient]:
    return {
        name: TestClient(app, base_url=base, follow_redirects=False)
        for name, base in (("store", STORE), ("dev", DEV), ("legacy", f"https://{LEGACY}"))
    }


@pytest.fixture()
def hosts(tmp_path, fake):
    return _clients(create_app(_settings(tmp_path, account_upstream=fake.origin)))


@pytest.fixture()
def dev(hosts) -> TestClient:
    return hosts["dev"]


# -- the pages ---------------------------------------------------------------
@pytest.mark.parametrize("path", ["/account/reset", "/account/delete"])
def test_console_serves_the_pages_script_free(dev, path) -> None:
    resp = dev.get(path)
    assert resp.status_code == 200, resp.text
    csp = resp.headers["content-security-policy"]
    assert csp.startswith("default-src 'none'")
    assert "script-src" not in csp
    assert "<script" not in resp.text
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"
    assert resp.headers["cache-control"] == "no-store"
    assert f'action="{path}/request"' in resp.text
    assert f'action="{path}/confirm"' in resp.text


@pytest.mark.parametrize("path", ["/account/reset", "/account/delete"])
def test_store_and_legacy_send_the_pages_to_the_console_without_the_email(hosts, path) -> None:
    for name, prefix in (("store", ""), ("legacy", PREFIX)):
        for query in ("email=a%40example.com", "Email=a%40example.com&email=b%40example.com"):
            resp = hosts[name].get(f"{prefix}{path}?{query}")
            assert resp.status_code == 301, (name, resp.text)
            assert resp.headers["location"] == f"{DEV}{path}", (name, query)
        # Only the email goes; whatever else the link carried is kept.
        resp = hosts[name].get(f"{prefix}{path}?lang=ja&email=a%40example.com&e%6Dail=c")
        assert resp.headers["location"] == f"{DEV}{path}?lang=ja"


def test_email_in_the_query_fills_the_forms(dev) -> None:
    resp = dev.get("/account/reset", params={"email": "a@example.com"})
    assert resp.text.count('value="a@example.com"') == 2


def test_without_upstream_the_pages_are_not_served(tmp_path) -> None:
    dev = _clients(create_app(_settings(tmp_path)))["dev"]
    assert dev.get("/account/reset").status_code == 404
    assert dev.post("/account/delete/confirm", data={"email": "a@example.com", "code": "1"}).status_code == 404


# -- the relay ---------------------------------------------------------------
@pytest.mark.parametrize(
    ("form", "data", "upstream", "sent"),
    [
        ("/account/reset/request", {"email": "a@example.com"}, "/api/account/password-reset/request", {"email": "a@example.com"}),
        (
            "/account/reset/confirm",
            {"email": "a@example.com", "code": "123456", "next": "new-password"},
            "/api/account/password-reset/confirm",
            {"email": "a@example.com", "code": "123456", "next": "new-password"},
        ),
        (
            "/account/delete/request",
            {"email": "a@example.com", "password": "pw"},
            "/api/account/delete/request",
            {"email": "a@example.com", "password": "pw"},
        ),
        (
            "/account/delete/confirm",
            {"email": "a@example.com", "code": "123456"},
            "/api/account/delete/confirm",
            {"email": "a@example.com", "code": "123456"},
        ),
    ],
)
def test_each_form_is_relayed_as_json_without_an_origin(dev, fake, form, data, upstream, sent) -> None:
    resp = dev.post(form, data=data, headers={"x-forwarded-for": "198.51.100.7, 203.0.113.9"})
    assert resp.status_code == 200, resp.text
    [request] = fake.requests
    assert request["path"] == upstream
    assert request["json"] == sent
    assert request["headers"]["content-type"] == "application/json"
    assert "origin" not in request["headers"]
    assert "cookie" not in request["headers"]
    # Only the address the load balancer appended, so navide-server's
    # per-address limits key on the visitor, not on the registry.
    assert request["headers"]["x-forwarded-for"] == "203.0.113.9"


def test_reset_request_moves_on_to_the_code_form(dev) -> None:
    resp = dev.post("/account/reset/request", data={"email": "a@example.com"})
    assert "If an account uses this email" in resp.text
    assert 'value="a@example.com"' in resp.text


def test_reset_confirm_success(dev) -> None:
    resp = dev.post("/account/reset/confirm", data={"email": "a@example.com", "code": "1", "next": "new-password"})
    assert "Your password has been changed" in resp.text
    assert 'action="/account/reset/confirm"' not in resp.text


def test_delete_confirm_success(dev) -> None:
    resp = dev.post("/account/delete/confirm", data={"email": "a@example.com", "code": "1"})
    assert "Your account has been deleted" in resp.text
    assert 'action="/account/delete/confirm"' not in resp.text


@pytest.mark.parametrize(
    ("status", "code", "details", "headers", "message"),
    [
        (400, "INVALID_CODE", {}, [], "The code is wrong, already used or expired"),
        (400, "BAD_REQUEST", {"field": "next"}, [], "at least 8 characters"),
        (401, "AUTH_REJECTED", {}, [], "Email or password is wrong"),
        (429, "RATE_LIMITED", {}, [("Retry-After", "120")], "Too many tries"),
        (500, "INTERNAL", {}, [], "Something went wrong"),
    ],
)
def test_upstream_errors_show_a_message_and_keep_the_email(dev, fake, status, code, details, headers, message) -> None:
    fake.status = status
    fake.body = {"ok": False, "error": {"code": code, "message": "server text", "details": details}}
    fake.headers = headers
    resp = dev.post("/account/reset/confirm", data={"email": "a@example.com", "code": "1", "next": "x"})
    assert resp.status_code == (429 if status == 429 else 400 if status < 500 else 502)
    assert message in resp.text
    assert "server text" not in resp.text
    assert 'value="a@example.com"' in resp.text
    # A password never goes back into the page.
    assert 'value="x"' not in resp.text


def test_unreachable_upstream_is_a_502(tmp_path) -> None:
    dev = _clients(create_app(_settings(tmp_path, account_upstream="http://127.0.0.1:9")))["dev"]
    resp = dev.post("/account/delete/request", data={"email": "a@example.com", "password": "pw"})
    assert resp.status_code == 502
    assert "Something went wrong" in resp.text


def test_oversized_field_is_refused_without_calling_upstream(dev, fake) -> None:
    resp = dev.post("/account/reset/request", data={"email": "a" * 5000})
    assert resp.status_code == 400
    assert fake.requests == []


# -- settings ----------------------------------------------------------------
@pytest.mark.parametrize("value", ["ftp://127.0.0.1:1", "http://127.0.0.1:1/api", "http://127.0.0.1:1/"])
def test_invalid_account_upstream_is_refused(tmp_path, value) -> None:
    with pytest.raises(ValueError):
        Settings(data_dir=tmp_path, account_upstream=value)


def test_account_upstream_loads_from_the_environment(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("REGISTRY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REGISTRY_TRUST_PROFILE", "self-hosted-dev")
    monkeypatch.setenv("REGISTRY_ACCOUNT_UPSTREAM", "http://172.17.0.1:8080/")
    assert load_settings().account_upstream == "http://172.17.0.1:8080"
