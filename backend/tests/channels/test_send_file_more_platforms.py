"""send_file on Feishu, DingTalk, Matrix and Mattermost, over a fake HTTP transport
(nothing reaches a real platform, no bot credential is read; tokens are made up here)."""

from __future__ import annotations

import io
import json
from typing import Any, Callable

import httpx

from agent_team_backend.channels.base import Location
from agent_team_backend.channels.report import Caption

CARD = Caption("週報", "三項完成", "PDF 3 頁")


class Api:
    """Answers by path; records every request."""

    def __init__(self, routes: dict[str, Callable[[httpx.Request], httpx.Response]]) -> None:
        self.routes = routes
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for key, answer in self.routes.items():
            if request.url.path.endswith(key):
                return answer(request)
        return httpx.Response(404, json={"error": "no route"})

    def client(self, base: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=base, transport=httpx.MockTransport(self))

    def to(self, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path.endswith(path)]


def ok(body: Any) -> Callable[[httpx.Request], httpx.Response]:
    return lambda request: httpx.Response(200, json=body)


def form(request: httpx.Request) -> bytes:
    return request.read()


# --- Feishu ------------------------------------------------------------------------


def _feishu(api: Api):
    from agent_team_backend.channels.feishu import FeishuAdapter

    ad = FeishuAdapter("cli_" + "app", "sec" + "ret", base_url="https://feishu.test")
    ad._client = api.client("https://feishu.test")
    return ad


def _feishu_api() -> Api:
    sent = iter(range(1, 100))
    return Api({
        "/tenant_access_token/internal": ok({"code": 0, "tenant_access_token": "t-" + "x", "expire": 7200}),
        "/im/v1/images": ok({"code": 0, "data": {"image_key": "img_1"}}),
        "/im/v1/files": ok({"code": 0, "data": {"file_key": "file_1"}}),
        "/reply": lambda r: httpx.Response(200, json={"code": 0, "data": {"message_id": f"om_{next(sent)}"}}),
        "/im/v1/messages": lambda r: httpx.Response(200, json={"code": 0, "data": {"message_id": f"om_{next(sent)}"}}),
    })


async def test_feishu_sends_a_picture_as_an_image_message() -> None:
    api = _feishu_api()
    ids = await _feishu(api).send_file(Location("feishu", "default", "oc_1"), io.BytesIO(b"PNG"), "chart.png", CARD)
    assert b'name="image_type"\r\n\r\nmessage' in form(api.to("/im/v1/images")[0])
    posts = [json.loads(r.content) for r in api.to("/im/v1/messages")]
    assert posts[0]["msg_type"] == "image" and json.loads(posts[0]["content"]) == {"image_key": "img_1"}
    assert posts[1]["msg_type"] == "text" and CARD.plain() in json.loads(posts[1]["content"])["text"]
    assert ids == ["om_1", "om_2"]


async def test_feishu_sends_other_files_as_a_file_message_in_its_thread() -> None:
    api = _feishu_api()
    ad = _feishu(api)
    ids = await ad.send_file(Location("feishu", "default", "oc_1", "om_root"), io.BytesIO(b"%PDF-"), "report.pdf")
    body = form(api.to("/im/v1/files")[0])
    assert b'name="file_type"\r\n\r\npdf' in body and b'name="file_name"\r\n\r\nreport.pdf' in body
    assert b"%PDF-" in body
    reply = api.to("/im/v1/messages/om_root/reply")
    assert len(reply) == 1 and json.loads(json.loads(reply[0].content)["content"]) == {"file_key": "file_1"}
    assert ids == ["om_1"] and ad.upload_max_bytes == 30 * 1024 * 1024


async def test_feishu_sends_an_unknown_kind_as_a_stream() -> None:
    api = _feishu_api()
    await _feishu(api).send_file(Location("feishu", "default", "oc_1"), io.BytesIO(b"x"), "notes.txt")
    assert b'name="file_type"\r\n\r\nstream' in form(api.to("/im/v1/files")[0])
