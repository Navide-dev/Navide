"""Behind the load balancer (TLS terminated there), the absolute URLs the site
builds must be https. Uvicorn only trusts X-Forwarded-Proto from the hosts in
--forwarded-allow-ips, so the container entrypoint has to set it; these tests
run the app through uvicorn's own proxy handling with the entrypoint's value."""

from __future__ import annotations

import base64
import logging
import os
import re
import shlex
import socket
import threading
import time
from pathlib import Path

import uvicorn
from fastapi.testclient import TestClient

from registry.app import create_app
from registry.config import VERIFIER_ACCEPTING, Settings
from tests.fixtures import build_package, valid_manifest

ENTRYPOINT = Path(__file__).parents[1] / "deploy" / "entrypoint.sh"
PREFIX = "/registry"


def _entrypoint_uvicorn_args() -> list[str]:
    text = ENTRYPOINT.read_text(encoding="utf-8")
    command = text[text.index("exec uvicorn") :].replace("\\\n", " ")
    return shlex.split(command.splitlines()[0])


def _forwarded_allow_ips_default(args: list[str]) -> str:
    value = args[args.index("--forwarded-allow-ips") + 1]
    match = re.fullmatch(r"\$\{REGISTRY_FORWARDED_ALLOW_IPS:-(.*)\}", value)
    assert match, value
    return match.group(1)


def _client_through_uvicorn(tmp_path, forwarded_allow_ips: str) -> TestClient:
    app = create_app(
        Settings(
            data_dir=tmp_path,
            verifier_kind=VERIFIER_ACCEPTING,
            require_signature=False,
            require_auth=False,
            root_path=PREFIX,
        )
    )
    config = uvicorn.Config(app, proxy_headers=True, forwarded_allow_ips=forwarded_allow_ips)
    config.load()
    client = TestClient(config.loaded_app)
    resp = client.post(
        f"{PREFIX}/api/publish",
        files={"package": ("pkg.vsix", build_package(manifest=valid_manifest()), "application/zip")},
    )
    assert resp.status_code == 201, resp.text
    return client


def _og(html: str, name: str) -> str:
    match = re.search(rf'<meta property="og:{name}" content="([^"]*)">', html)
    assert match, name
    return match.group(1)


def test_entrypoint_trusts_the_proxy_headers() -> None:
    args = _entrypoint_uvicorn_args()
    assert "--proxy-headers" in args
    assert _forwarded_allow_ips_default(args) == "*"
    # The prefix is still the app's own job (REGISTRY_ROOT_PATH), never uvicorn's.
    assert "--root-path" not in args


def test_forwarded_https_makes_absolute_urls_https(tmp_path) -> None:
    allow = _forwarded_allow_ips_default(_entrypoint_uvicorn_args())
    client = _client_through_uvicorn(tmp_path, allow)
    html = client.get(f"{PREFIX}/extensions/acme/hello", headers={"X-Forwarded-Proto": "https"}).text
    assert _og(html, "image") == f"https://testserver{PREFIX}/static/og-card.png"
    assert _og(html, "url") == f"https://testserver{PREFIX}/extensions/acme/hello"

    # Without the header (a direct hit on the container), nothing changes.
    plain = client.get(f"{PREFIX}/extensions/acme/hello").text
    assert _og(plain, "image") == f"http://testserver{PREFIX}/static/og-card.png"
    # Routing under the prefix and the health check are unaffected.
    assert client.get(f"{PREFIX}/api/health", headers={"X-Forwarded-Proto": "https"}).json() == {"status": "ok"}
    assert client.get("/api/health").json() == {"status": "ok"}


def test_uvicorn_default_would_ignore_the_forwarded_scheme(tmp_path) -> None:
    # The defect the entrypoint fixes: trusting only 127.0.0.1 (uvicorn's
    # default) leaves the load balancer's https unseen.
    client = _client_through_uvicorn(tmp_path, "127.0.0.1")
    html = client.get(f"{PREFIX}/extensions/acme/hello", headers={"X-Forwarded-Proto": "https"}).text
    assert _og(html, "image").startswith("http://")


def test_entrypoint_turns_off_uvicorns_access_log_but_keeps_the_registrys(tmp_path) -> None:
    # Uvicorn's access line carries the visitor's address; the registry keeps
    # no IPs, so the entrypoint turns it off. The registry's own access line
    # (registry/access_log.py, no client address) must still be written.
    args = _entrypoint_uvicorn_args()
    assert "--no-access-log" in args

    from registry.access_log import access_logger

    lines: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(record.getMessage())  # type: ignore[method-assign]
    logger = access_logger()
    logger.addHandler(handler)
    try:
        app = create_app(
            Settings(
                data_dir=tmp_path,
                verifier_kind=VERIFIER_ACCEPTING,
                require_signature=False,
                require_auth=False,
                root_path=PREFIX,
            )
        )
        config = uvicorn.Config(
            app,
            proxy_headers=True,
            forwarded_allow_ips=_forwarded_allow_ips_default(args),
            access_log=False,
        )
        config.load()
        client = TestClient(config.loaded_app)
        assert client.get(f"{PREFIX}/api/health", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 200
    finally:
        logger.removeHandler(handler)

    assert any(line.startswith("method=GET route=") for line in lines), lines
    assert not any("203.0.113.9" in line or "testclient" in line for line in lines), lines


def test_a_websocket_attempt_leaves_no_address_in_the_log(tmp_path) -> None:
    # --no-access-log does not cover the line uvicorn writes, address first,
    # when it answers a WebSocket upgrade. The registry has no WebSocket route,
    # so the entrypoint turns the protocol off.
    args = _entrypoint_uvicorn_args()
    app = create_app(
        Settings(data_dir=tmp_path, verifier_kind=VERIFIER_ACCEPTING, require_signature=False, require_auth=False)
    )
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=0,
        proxy_headers=True,
        forwarded_allow_ips=_forwarded_allow_ips_default(args),
        access_log=False,
        ws=args[args.index("--ws") + 1] if "--ws" in args else "auto",
    )
    lines: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(record.getMessage())  # type: ignore[method-assign]
    error_log = logging.getLogger("uvicorn.error")
    error_log.addHandler(handler)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        port = server.servers[0].sockets[0].getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), timeout=10) as conn:
            conn.sendall(
                b"GET /api/health HTTP/1.1\r\nHost: testserver\r\nX-Forwarded-For: 203.0.113.9\r\n"
                b"Connection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\n"
                b"Sec-WebSocket-Key: " + base64.b64encode(os.urandom(16)) + b"\r\n\r\n"
            )
            reply = conn.recv(1024)
        assert reply.startswith(b"HTTP/1.1 ") and not reply.startswith(b"HTTP/1.1 101")
    finally:
        server.should_exit = True
        thread.join(30)
        error_log.removeHandler(handler)

    assert not thread.is_alive()
    assert lines
    assert not any("203.0.113.9" in line for line in lines), lines
