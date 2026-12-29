"""A request to this machine connects directly; any other address keeps httpx's defaults.

The connection layer is faked, so nothing here opens a socket, and the proxy
settings httpx reads are replaced rather than taken from the environment.
"""

from __future__ import annotations

import ast
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpcore
import httpx
import pytest

import agent_team_backend
from agent_team_backend import (
    analyzer_ollama,
    editor_service,
    git_service,
    http_ssl,
    pane_name_service,
    push_delivery,
)
from agent_team_backend.cli_vendors.registry import VENDORS

LOCAL = "http://localhost:11434"
ELSEWHERE = "http://models.example:11434"
PROXY = "http://proxy.example:3128"


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """(route, url) of every request, answered without a connection."""
    seen: list[tuple[str, str]] = []

    async def answer(self: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        route = "proxy" if isinstance(self._pool, httpcore.AsyncHTTPProxy) else "direct"
        seen.append((route, str(request.url)))
        body = json.dumps({"response": "```text\nname\n```", "version": "0", "models": []})
        return httpx.Response(200, content=body.encode())

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", answer)
    monkeypatch.setattr(httpx._utils, "getproxies", lambda: {"http": PROXY, "https": PROXY})
    return seen


async def _ask_analyzer(url: str) -> None:
    await analyzer_ollama._generate(url, "m", "system", "prompt")


async def _pull_model(url: str) -> None:
    async for _ in analyzer_ollama.pull_model("m", url):
        pass


async def _name_pane(url: str) -> None:
    pane_name_service._cooldown.reset()
    await pane_name_service.generate_pane_name("fix the login page", url, "m")


async def _complete_code(url: str) -> None:
    await editor_service._generate(url, "m", "system", "prompt", 16)


async def _commit_message(url: str) -> None:
    async def context(_path: str) -> dict[str, Any]:
        return {"changes": [{"path": "a.txt"}]}

    async def recent(_path: str) -> list[str]:
        return []

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(git_service, "get_commit_context", context)
        patch.setattr(git_service, "get_recent_commit_messages", recent)
        patch.setattr(git_service.commit_message_prompt, "build_user_prompt", lambda *_a: "prompt")
        await git_service.generate_commit_message("/nowhere", url, "m")


async def _push(url: str) -> None:
    where = httpx.URL(url)
    channel = VENDORS["opencode"].push_channel
    assert channel is not None
    state = push_delivery.PaneChannel(
        pane_id="p1",
        agent_key="opencode",
        kind=push_delivery.KIND_HTTP,
        channel=replace(channel, host="127.0.0.1" if url == LOCAL else where.host),
        port=where.port or 0,
    )
    assert await push_delivery._push_http(state, "hello") == (True, "")


SITES = [_ask_analyzer, _pull_model, _name_pane, _complete_code, _commit_message, _push]


@pytest.mark.parametrize("site", SITES)
async def test_a_request_to_this_machine_connects_directly(site: Any, sent: list[tuple[str, str]]) -> None:
    await site(LOCAL)
    assert sent
    assert {route for route, _url in sent} == {"direct"}


@pytest.mark.parametrize("site", SITES)
async def test_a_request_elsewhere_still_uses_the_proxy(site: Any, sent: list[tuple[str, str]]) -> None:
    await site(ELSEWHERE)
    assert sent
    assert {route for route, _url in sent} == {"proxy"}


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:11434",
        "http://localhost:11434",
        "http://localhost",
        "http://LocalHost:11434/base/",
        "https://localhost:8443",
        "http://[::1]:11434",
        "http://[::1]",
        "http://127.0.0.1:11434/v1?x=1",
    ],
)
async def test_addresses_that_are_this_machine(url: str, sent: list[tuple[str, str]]) -> None:
    async with httpx.AsyncClient(mounts=http_ssl.local_mounts(url)) as client:
        await client.get(url)
    assert [route for route, _url in sent] == ["direct"]


@pytest.mark.parametrize(
    "url",
    [
        "http://0.0.0.0:11434",
        "http://127.0.0.2:11434",
        "http://127.1:11434",
        "http://[::ffff:127.0.0.1]:11434",
        "http://[::]:11434",
        "http://my-mac.local:11434",
        "http://localhost.example:11434",
        "http://127.0.0.1.example:11434",
        "http://localhost@models.example:11434",
        "http://models.example/localhost",
        "http://192.168.1.20:11434",
    ],
)
async def test_addresses_left_as_they_were(url: str, sent: list[tuple[str, str]]) -> None:
    assert http_ssl.local_mounts(url) is None
    async with httpx.AsyncClient(mounts=http_ssl.local_mounts(url)) as client:
        await client.get(url)
    assert [route for route, _url in sent] == ["proxy"]


@pytest.mark.parametrize("url", ["", "localhost:11434", "http://[::1", "http://localhost:port"])
def test_an_unreadable_address_is_left_as_it_was(url: str) -> None:
    assert http_ssl.local_mounts(url) is None


# Every place that opens a connection by URL either says how a local address is
# reached, or is listed here because its address is a remote service (or, for
# telemetry, because it already turns the proxy off itself).
REMOTE = {
    "api_key_accounts.py:_http_status",
    "channels/adapter_runtime.py:media_client",
    "channels/dingtalk.py:_http",
    "channels/discord.py:_http",
    "channels/feishu.py:_http",
    "channels/matrix.py:_http",
    "channels/mattermost.py:_http",
    "channels/slack.py:_http",
    "channels/telegram.py:_call",
    "channels/telegram.py:start",
    "cli_vendors/_protocols.py:fetch_claude_oauth",
    "cli_vendors/codex.py:fetch_codex",
    "cli_vendors/copilot.py:fetch_copilot",
    "cli_vendors/cursor.py:fetch_cursor",
    "cli_vendors/kilo.py:fetch_kilo",
    "cli_vendors/kimi.py:fetch_kimi",
    "cli_vendors/opencode.py:_fetch_opencode_minimax",
    "cli_vendors/pi.py:_fetch_pi_codex",
    "cli_vendors/pi.py:_fetch_pi_openrouter",
    "cli_vendors/qwen.py:fetch_qwen",
    "onboarding_deps.py:_http_json",
    "server_link.py:_dial",
    "share_links.py:_http_get",
    "share_links.py:_http_put",
    "skill_blobs.py:_download_to",
    "skill_blobs.py:_put_part",
    "skills_installer.py:_download",
    "stt_service.py:download_model",
    "telemetry.py:_request",
}
LOCAL_AWARE = {
    "analyzer_ollama.py:_client",
    "analyzer_ollama.py:pull_model",
    "editor_service.py:_generate",
    "git_service.py:generate_commit_message",
    "pane_name_service.py:generate_pane_name",
    "push_delivery.py:_push_http",
}
_HTTPX_CALLS = {"get", "post", "put", "patch", "delete", "head", "options", "request", "stream"}


def _opens_by_url(call: ast.Call) -> bool:
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    owner = func.value.id if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) else ""
    return (
        name in {"AsyncClient", "Client", "urlopen", "build_opener"}
        or (owner == "httpx" and name in _HTTPX_CALLS)
        or (owner == "websockets" and name == "connect")
    )


def _local_aware(call: ast.Call) -> bool:
    return any(
        kw.arg == "mounts" and isinstance(kw.value, ast.Call) and getattr(kw.value.func, "id", "") == "local_mounts"
        for kw in call.keywords
    )


def _scan(source: str, name: str) -> list[tuple[str, bool]]:
    """(file:function, says how a local address is reached) for each opening call."""
    found: list[tuple[str, bool]] = []

    def walk(node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            inside = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
            if isinstance(child, ast.Call) and _opens_by_url(child):
                found.append((f"{name}:{inside}", _local_aware(child)))
            walk(child, inside)

    walk(ast.parse(source), "")
    return found


def test_every_connection_says_how_a_local_address_is_reached() -> None:
    root = Path(agent_team_backend.__file__).parent
    found = [
        hit
        for path in sorted(root.rglob("*.py"))
        for hit in _scan(path.read_text(encoding="utf-8"), path.relative_to(root).as_posix())
    ]
    assert {site for site, aware in found if aware} == LOCAL_AWARE
    # A new entry here: pass mounts=local_mounts(url), or list it if it is only ever remote.
    assert {site for site, aware in found if not aware} == REMOTE


@pytest.mark.parametrize(
    "line",
    [
        "httpx.AsyncClient(timeout=1)",
        "httpx.Client()",
        "httpx.post('http://127.0.0.1:1')",
        "urllib.request.urlopen('http://localhost:1')",
        "urlopen('http://localhost:1')",
        "httpx.AsyncClient(mounts=None)",
    ],
)
def test_the_scan_sees_a_connection_that_does_not_say(line: str) -> None:
    assert _scan(f"def f():\n    {line}\n", "x.py") == [("x.py:f", False)]


def test_the_scan_accepts_one_that_does() -> None:
    assert _scan("def f(u):\n    httpx.AsyncClient(mounts=local_mounts(u))\n", "x.py") == [("x.py:f", True)]
