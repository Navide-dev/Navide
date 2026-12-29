"""A chat file whose download broke off is fetched again, from its start and a few times only;
the bot's token shows up neither in the log nor in the error."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

from agent_team_backend.channels import adapter_runtime
from agent_team_backend.channels.base import ChannelSendError, InboundAttachment, MediaTooLarge
from agent_team_backend.channels.discord import DiscordAdapter
from agent_team_backend.channels.slack import SlackAdapter
from agent_team_backend.channels.telegram import TelegramAdapter

# The environment may be borrowed: be sure that it is this tree's code that is tested.
assert Path(adapter_runtime.__file__).resolve().parents[2] == Path(__file__).resolve().parents[2]

SECRET = "AA" + "h7Kq" * 8  # made up here, shaped like the second half of a bot token
TOKEN = f"123456:{SECRET}"
URLS = {"discord": "https://cdn.discordapp.com/attachments/1/2/a.png", "slack": "https://files.slack.com/f/a.png"}


@pytest.fixture(autouse=True)
def no_waits(monkeypatch) -> None:
    monkeypatch.setattr(adapter_runtime, "DOWNLOAD_RETRY_WAITS_S", (0.0, 0.0), raising=False)


async def FILE(_request: httpx.Request) -> httpx.Response:  # noqa: N802 - what getFile answers
    return httpx.Response(200, json={"ok": True, "result": {"file_path": "photos/f.jpg", "file_size": 4}})


def _status(code: int) -> Any:
    async def answer(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(code, text="<html>an error page</html>")

    return answer


class Server:
    """Answers each request with the next step: a response, an error to raise, or a function."""

    def __init__(self, *steps: Any) -> None:
        self.steps = list(steps)
        self.urls: list[str] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        step = self.steps.pop(0)
        if callable(step):
            step = await step(request)
        if isinstance(step, Exception):
            raise step
        return step


def _bot(platform: str, server: Server) -> Any:
    bot: Any = {"telegram": lambda: TelegramAdapter(TOKEN, base_url="https://tg.test"),
                "discord": lambda: DiscordAdapter(SECRET),
                "slack": lambda: SlackAdapter(f"xapp-{SECRET}", f"xoxb-{SECRET}")}[platform]()
    bot._media_transport = httpx.MockTransport(server)
    if platform == "telegram":
        bot._client = httpx.AsyncClient(transport=httpx.MockTransport(server))
    return bot


async def _get(platform: str, server: Server, dest: Path, max_bytes: int = 100) -> int:
    att = InboundAttachment("photo", "", None, "image/jpeg", URLS.get(platform, "big"))
    return await asyncio.wait_for(_bot(platform, server).download(att, dest, max_bytes), 10)


def _tries(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "downloading a file failed" in r.getMessage()]


async def _cut_half_way(_request: httpx.Request) -> httpx.Response:
    async def body():
        yield b"half of an older and longer copy"
        raise httpx.ReadError("cut")

    return httpx.Response(200, content=body())


BROKEN_OFF = [httpx.ConnectError("no net"), httpx.ConnectTimeout(""), httpx.ReadTimeout(""), httpx.ReadError(""),
              httpx.RemoteProtocolError("closed"), _status(502), _status(503), _status(504),
              _cut_half_way]
NAMES = ["connect", "connect-timeout", "read-timeout", "read", "closed", "502", "503", "504", "half-way"]


@pytest.mark.parametrize("first", BROKEN_OFF, ids=NAMES)
async def test_a_file_that_broke_off_is_fetched_again_from_its_start(tmp_path: Path, caplog, first) -> None:
    server, dest = Server(FILE, first, httpx.Response(200, content=b"JPEG")), tmp_path / "f.jpg"
    assert await _get("telegram", server, dest) == 4
    assert dest.read_bytes() == b"JPEG"
    assert len(server.urls) == 3  # the path getFile gave is not asked for again
    line, = _tries(caplog)
    assert "telegram[default]" in line and "try 1 of 3" in line


@pytest.mark.parametrize("platform", ["discord", "slack"])
async def test_discord_and_slack_files_too(tmp_path: Path, caplog, platform: str) -> None:
    server, dest = Server(httpx.ReadError(""), httpx.Response(200, content=b"PNG")), tmp_path / "a.png"
    assert await _get(platform, server, dest) == 3 and dest.read_bytes() == b"PNG"
    assert f"{platform}[default]" in _tries(caplog)[0]


@pytest.mark.parametrize("first", [httpx.ConnectError("no net"), httpx.ReadTimeout(""),
                                   _status(502)], ids=["connect", "read", "502"])
async def test_asking_where_the_file_is_is_tried_again_too(tmp_path: Path, first) -> None:
    server, dest = Server(first, FILE, httpx.Response(200, content=b"JPEG")), tmp_path / "f.jpg"
    assert await _get("telegram", server, dest) == 4 and dest.read_bytes() == b"JPEG"


@pytest.mark.parametrize("broken", BROKEN_OFF, ids=NAMES)
async def test_it_is_given_up_on_after_three_tries_and_says_why(tmp_path: Path, caplog, broken) -> None:
    server, dest = Server(FILE, broken, broken, broken, httpx.Response(200, content=b"JPEG")), tmp_path / "f.jpg"
    with pytest.raises(ChannelSendError) as failed:
        await _get("telegram", server, dest)
    assert len(server.urls) == 4 and not dest.exists()
    assert not str(failed.value).rstrip().endswith(":")
    assert ["try 1 of 3" in _tries(caplog)[0], "try 3 of 3" in _tries(caplog)[2], len(_tries(caplog))] == [True, True, 3]


async def test_both_steps_share_the_three_tries(tmp_path: Path) -> None:
    cut = httpx.ReadError("")
    server = Server(cut, FILE, cut, cut, httpx.Response(200, content=b"JPEG"))
    with pytest.raises(ChannelSendError):
        await _get("telegram", server, tmp_path / "f.jpg")
    assert len(server.urls) == 4


async def test_a_server_that_does_not_answer_is_not_waited_for_long(tmp_path: Path, monkeypatch) -> None:
    async def silent(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        return httpx.Response(200)

    monkeypatch.setattr(adapter_runtime, "DOWNLOAD_ANSWERS_S", (0.1,) * 3, raising=False)
    server, dest = Server(FILE, silent, httpx.Response(200, content=b"JPEG")), tmp_path / "f.jpg"
    assert await _get("telegram", server, dest) == 4


async def test_the_last_try_waits_longer_for_a_slow_network(tmp_path: Path, monkeypatch) -> None:
    async def slow(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.4)
        return httpx.Response(200, content=b"JPEG")

    monkeypatch.setattr(adapter_runtime, "DOWNLOAD_ANSWERS_S", (0.1, 0.1, 5.0), raising=False)
    server, dest = Server(FILE, slow, slow, slow), tmp_path / "f.jpg"
    assert await _get("telegram", server, dest) == 4 and len(server.urls) == 4


async def test_the_last_try_waits_as_long_as_the_only_one_used_to() -> None:
    async with adapter_runtime.media_client() as client:
        assert adapter_runtime.DOWNLOAD_ANSWERS_S[-1] >= client.timeout.read == 120.0


async def test_an_answer_that_comes_as_the_wait_ends_is_tried_again(tmp_path: Path, monkeypatch) -> None:
    async def swallows_the_cancel(_request: httpx.Request) -> httpx.Response:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            pass
        return httpx.Response(200, content=b"LATE")

    monkeypatch.setattr(adapter_runtime, "DOWNLOAD_ANSWERS_S", (0.1,) * 3, raising=False)
    server, dest = Server(FILE, swallows_the_cancel, httpx.Response(200, content=b"JPEG")), tmp_path / "f.jpg"
    assert await _get("telegram", server, dest) == 4 and dest.read_bytes() == b"JPEG"


async def test_a_file_that_cannot_be_written_is_not_fetched_again(tmp_path: Path) -> None:
    server = Server(FILE, httpx.Response(200, content=b"JPEG"))
    with pytest.raises(OSError):
        await _get("telegram", server, tmp_path / "no-such-folder" / "f.jpg")
    assert len(server.urls) == 2


async def test_a_file_that_keeps_coming_may_take_longer_than_the_answer(tmp_path: Path, monkeypatch) -> None:
    async def body():
        for _ in range(4):
            await asyncio.sleep(0.1)
            yield b"x"

    monkeypatch.setattr(adapter_runtime, "DOWNLOAD_ANSWERS_S", (0.2,) * 3, raising=False)
    server = Server(FILE, httpx.Response(200, content=body()))
    assert await _get("telegram", server, tmp_path / "f.jpg") == 4 and len(server.urls) == 2


@pytest.mark.parametrize("status", [400, 403, 404, 500])
async def test_a_refused_file_is_not_fetched_again(tmp_path: Path, status: int) -> None:
    server = Server(FILE, _status(status))
    with pytest.raises(ChannelSendError, match=f"HTTP {status}"):
        await _get("telegram", server, tmp_path / "f.jpg")
    assert len(server.urls) == 2


async def test_a_file_too_large_is_not_fetched_again(tmp_path: Path) -> None:
    server, dest = Server(FILE, httpx.Response(200, content=b"x" * 50)), tmp_path / "f.jpg"
    with pytest.raises(MediaTooLarge):
        await _get("telegram", server, dest, 10)
    assert len(server.urls) == 2 and not dest.exists()


def _quoting(status: int) -> Any:
    async def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text=f"cannot get {request.url}")

    return answer


async def _json_quoting(request: httpx.Request) -> httpx.Response:
    return httpx.Response(400, json={"ok": False, "error_code": 400, "description": f"cannot get {request.url}"})


async def _error_with_url(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"cannot reach {request.url}")


@pytest.mark.parametrize("steps", [
    [FILE] + [_error_with_url] * 3, [FILE] + [_quoting(502)] * 3, [FILE, _quoting(404)],
    [_error_with_url] * 3, [_quoting(502)] * 3, [_quoting(400)], [_quoting(404)], [_json_quoting],
], ids=["file-error", "file-502", "file-404", "path-error", "path-502", "path-400", "path-404", "path-json-400"])
async def test_the_token_is_in_neither_the_log_nor_the_error(tmp_path: Path, caplog, steps) -> None:
    caplog.set_level(logging.DEBUG, logger="agent_team_backend")
    with pytest.raises(ChannelSendError) as failed:
        await _get("telegram", Server(*steps), tmp_path / "f.jpg")
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("agent_team_backend"))
    assert SECRET not in ours and "tg.test" not in ours
    assert SECRET not in str(failed.value)


@pytest.mark.parametrize("status", [400, 404, 500])
async def test_a_page_that_is_not_telegrams_answer_is_told_by_its_status_only(tmp_path: Path, status: int) -> None:
    async def long_page(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        lead = "x" * (200 - 20 - url.index(SECRET))  # the 200th character falls inside the token
        return httpx.Response(status, text=f"{lead}{url} was not found")

    with pytest.raises(ChannelSendError, match=f"HTTP {status}") as failed:
        await _get("telegram", Server(long_page), tmp_path / "f.jpg")
    assert SECRET[:8] not in str(failed.value) and "tg.test" not in str(failed.value)


async def test_a_path_that_cannot_be_used_is_not_repeated(tmp_path: Path) -> None:
    async def local_path(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "result": {"file_path": f"/data/123456_{SECRET}/f.jpg"}})

    with pytest.raises(ChannelSendError) as failed:
        await _get("telegram", Server(local_path), tmp_path / "f.jpg")
    assert SECRET not in str(failed.value)
