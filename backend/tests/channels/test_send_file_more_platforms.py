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


# --- DingTalk ----------------------------------------------------------------------


def _dingtalk(api: Api):
    from agent_team_backend.channels.dingtalk import DingTalkAdapter

    ad = DingTalkAdapter("cid", "sec" + "ret", robot_code="robot1", base_url="https://dt.test",
                         oapi_url="https://oapi.dt.test")
    ad._client = api.client("https://dt.test")
    return ad


def _dingtalk_api(upload: Callable[[httpx.Request], httpx.Response] | None = None) -> Api:
    return Api({
        "/v1.0/oauth2/accessToken": ok({"accessToken": "at-" + "x", "expireIn": 7200}),
        "/media/upload": upload or ok({"errcode": 0, "media_id": "@media1"}),
        "/robot/groupMessages/send": ok({"processQueryKey": "q1"}),
        "/robot/oToMessages/batchSend": ok({"processQueryKey": "q2"}),
    })


async def test_dingtalk_uploads_then_sends_a_sample_file_to_the_group() -> None:
    api = _dingtalk_api()
    ids = await _dingtalk(api).send_file(Location("dingtalk", "default", "cidGroup"), io.BytesIO(b"%PDF-"),
                                         "report.pdf", CARD)
    up = api.to("/media/upload")[0]
    assert up.url.host == "oapi.dt.test" and up.url.params["type"] == "file"
    assert up.url.params["access_token"] == "at-x" and b'name="media"; filename="report.pdf"' in form(up)
    sent = [json.loads(r.content) for r in api.to("/robot/groupMessages/send")]
    assert sent[0]["msgKey"] == "sampleFile" and sent[0]["openConversationId"] == "cidGroup"
    assert json.loads(sent[0]["msgParam"]) == {"mediaId": "@media1", "fileName": "report.pdf", "fileType": "pdf"}
    assert sent[1]["msgKey"] == "sampleMarkdown" and ids == ["q1", "q1"]


async def test_dingtalk_sends_a_picture_to_a_direct_chat_as_an_image_upload() -> None:
    api = _dingtalk_api()
    await _dingtalk(api).send_file(Location("dingtalk", "default", "user:u1"), io.BytesIO(b"PNG"), "a.png")
    assert api.to("/media/upload")[0].url.params["type"] == "image"
    sent = json.loads(api.to("/robot/oToMessages/batchSend")[0].content)
    assert sent["userIds"] == ["u1"] and sent["msgKey"] == "sampleFile"


async def test_dingtalk_refused_upload_is_a_send_error() -> None:
    import pytest

    from agent_team_backend.channels.base import ChannelSendError

    api = _dingtalk_api(ok({"errcode": 40004, "errmsg": "invalid media type"}))
    with pytest.raises(ChannelSendError, match="40004"):
        await _dingtalk(api).send_file(Location("dingtalk", "default", "cidGroup"), io.BytesIO(b"x"), "a.bin")
    assert api.to("/robot/groupMessages/send") == []


# --- Matrix ------------------------------------------------------------------------


def _matrix(api: Api):
    from agent_team_backend.channels.matrix import MatrixAdapter

    ad = MatrixAdapter("https://hs.test", "tok" + "en")
    ad._client = api.client("https://hs.test/_matrix/client/v3")
    return ad


def _matrix_api() -> Api:
    sent = iter(range(1, 100))
    return Api({
        "/_matrix/media/v3/upload": ok({"content_uri": "mxc://hs.test/abc"}),
        "": lambda r: httpx.Response(200, json={"event_id": f"$e{next(sent)}"}),
    })


async def test_matrix_uploads_then_posts_an_image_event_in_the_thread() -> None:
    api = _matrix_api()
    ids = await _matrix(api).send_file(Location("matrix", "default", "!room:hs", "$root"), io.BytesIO(b"PNG"),
                                       "chart.png", CARD)
    up = api.to("/_matrix/media/v3/upload")[0]
    assert up.url.params["filename"] == "chart.png" and up.headers["content-type"] == "image/png"
    assert up.content == b"PNG"
    events = [json.loads(r.content) for r in api.requests if "/send/m.room.message/" in r.url.path]
    assert events[0]["msgtype"] == "m.image" and events[0]["url"] == "mxc://hs.test/abc"
    assert events[0]["info"] == {"mimetype": "image/png", "size": 3}
    assert events[0]["m.relates_to"]["event_id"] == "$root"
    assert events[1]["msgtype"] == "m.text" and ids == ["$e1", "$e2"]


async def test_matrix_sends_a_video_and_a_plain_file_by_kind() -> None:
    api = _matrix_api()
    ad = _matrix(api)
    await ad.send_file(Location("matrix", "default", "!room:hs"), io.BytesIO(b"v"), "demo.mp4")
    await ad.send_file(Location("matrix", "default", "!room:hs"), io.BytesIO(b"%PDF-"), "report.pdf")
    events = [json.loads(r.content) for r in api.requests if "/send/m.room.message/" in r.url.path]
    assert [e["msgtype"] for e in events] == ["m.video", "m.file"]
    assert "m.relates_to" not in events[1]


async def test_matrix_refused_upload_is_a_send_error() -> None:
    import pytest

    from agent_team_backend.channels.base import ChannelSendError

    api = Api({"/_matrix/media/v3/upload": lambda r: httpx.Response(413, json={"errcode": "M_TOO_LARGE"})})
    with pytest.raises(ChannelSendError):
        await _matrix(api).send_file(Location("matrix", "default", "!room:hs"), io.BytesIO(b"x"), "a.bin")


# --- Mattermost --------------------------------------------------------------------


def _mattermost(api: Api):
    from agent_team_backend.channels.mattermost import MattermostAdapter

    ad = MattermostAdapter("https://mm.test", "tok" + "en")
    ad._client = api.client("https://mm.test/api/v4")
    return ad


async def test_mattermost_uploads_then_posts_the_file_with_the_card_in_the_thread() -> None:
    api = Api({"/api/v4/files": ok({"file_infos": [{"id": "f1"}]}), "/api/v4/posts": ok({"id": "p1"})})
    ids = await _mattermost(api).send_file(Location("mattermost", "default", "ch1", "root1"),
                                           io.BytesIO(b"%PDF-"), "report.pdf", CARD)
    up = form(api.to("/api/v4/files")[0])
    assert b'name="channel_id"\r\n\r\nch1' in up and b'name="files"; filename="report.pdf"' in up
    post = json.loads(api.to("/api/v4/posts")[0].content)
    assert post == {"channel_id": "ch1", "file_ids": ["f1"], "message": CARD.plain(), "root_id": "root1"}
    assert ids == ["p1"]


async def test_mattermost_refused_upload_is_a_send_error() -> None:
    import pytest

    from agent_team_backend.channels.base import ChannelSendError

    api = Api({"/api/v4/files": lambda r: httpx.Response(413, json={"message": "too large"})})
    with pytest.raises(ChannelSendError):
        await _mattermost(api).send_file(Location("mattermost", "default", "ch1"), io.BytesIO(b"x"), "a.bin")
    assert api.to("/api/v4/posts") == []
