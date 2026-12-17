"""Every outbound HTTPS call that goes through urllib or http.client uses the
trust store a packaged build can find (server_link._tls_context: the default
roots plus certifi's bundle). Without it a packaged backend's share link
upload failed with CERTIFICATE_VERIFY_FAILED: OpenSSL's compiled-in CA path
does not exist on the user's machine."""

from __future__ import annotations

import io
import ssl
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import onboarding_deps, server_link, share_links, skill_blobs, skills_installer, sync_objects

from .test_skill_blobs import SMALL, _run, _write, key, store  # noqa: F401 - fixtures


class _Response(io.BytesIO):
    status = 200

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


@pytest.fixture
def contexts(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The context each fake urlopen call was handed."""
    seen: list[Any] = []

    def urlopen(req: Any, timeout: Any = None, context: Any = None) -> _Response:
        seen.append(context)
        return _Response(b'{"ok": true}')

    monkeypatch.setattr(share_links, "urlopen", urlopen)
    return seen


def _is_the_shared_store(context: Any) -> None:
    assert context is server_link._tls_context()
    # Verification stays on: certifi is added to the trusted roots, nothing is relaxed.
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True


def test_a_share_upload_uses_the_shared_trust_store(contexts: list[Any]) -> None:
    share_links._http_put("https://bucket.example/obj?sig=1", b"sealed")
    [context] = contexts
    _is_the_shared_store(context)


def test_a_share_download_uses_the_shared_trust_store(contexts: list[Any]) -> None:
    share_links._http_get("https://bucket.example/obj?sig=1")
    [context] = contexts
    _is_the_shared_store(context)


def test_skill_blobs_upload_and_download_use_the_shared_trust_store(key, store, tmp_path: Path, monkeypatch) -> None:
    seen: list[Any] = []
    real = skill_blobs.urlopen

    def urlopen(req: Any, timeout: Any = None, context: Any = None) -> Any:
        seen.append(context)
        return real(req, timeout=timeout)  # the fake store is plain http

    monkeypatch.setattr(skill_blobs, "urlopen", urlopen)
    src = _write(tmp_path / "src.bin", 1024 * 5)
    ref = skill_blobs.hash_file(src)
    _run(skill_blobs.upload(store.request, src, ref, SMALL))
    uploads = len(seen)
    _run(skill_blobs.download(store.request, ref, tmp_path / "dest.bin", SMALL))
    assert uploads >= 1 and len(seen) > uploads
    for context in seen:
        _is_the_shared_store(context)


def test_a_sync_object_connection_uses_the_shared_trust_store() -> None:
    conn = sync_objects.HttpPool()._open(("https", "bucket.example", 443))
    _is_the_shared_store(conn._context)  # noqa: SLF001
    plain = sync_objects.HttpPool()._open(("http", "127.0.0.1", 9))
    assert not hasattr(plain, "_context")


def test_a_skill_download_from_github_uses_the_shared_trust_store(monkeypatch: pytest.MonkeyPatch) -> None:
    handlers: list[Any] = []

    class Opener:
        def open(self, req: Any, timeout: Any = None) -> _Response:
            return _Response(b"{}")

    def build_opener(*given: Any) -> Opener:
        handlers.extend(given)
        return Opener()

    monkeypatch.setattr(skills_installer, "build_opener", build_opener)
    skills_installer._download("https://api.github.com/repos/a/b", 1024)
    [https] = [h for h in handlers if isinstance(h, skills_installer.HTTPSHandler)]
    _is_the_shared_store(https._context)  # noqa: SLF001
    assert any(isinstance(h, skills_installer._NoRedirect) for h in handlers)


def test_a_version_lookup_uses_the_shared_trust_store(monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.request

    seen: list[Any] = []

    def urlopen(req: Any, timeout: Any = None, context: Any = None) -> _Response:
        seen.append(context)
        return _Response(b'{"info": {"version": "1.2.3"}}')

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert onboarding_deps._http_json("https://pypi.org/pypi/x/json") == {"info": {"version": "1.2.3"}}
    [context] = seen
    _is_the_shared_store(context)
