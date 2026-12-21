"""Chat platforms a Navide plugin provides (channels/plugin_bridge.py, 0.2.53)."""

from __future__ import annotations

import time

import pytest

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import mirror
from agent_team_backend.channels import notices, plugin_bridge, registry
from agent_team_backend.channels.base import ChannelSendError, InboundMessage, Location
from agent_team_backend.channels.text import chunk_for
from agent_team_backend.prompt_skills import language

from .test_manager import Env, _relay_posted, _until, fast_timers  # noqa: F401

PLATFORM = "ext.acme.chat.probe"
ANNOUNCED = {
    "plugin_id": "acme.chat", "plugin_version": "1.0.0", "adapter_id": "probe",
    "display_name": "Probe Chat", "text_limit": 500, "edit": True, "typing": False,
    "hosts": ["chat.example.com"],
    "fields": [{"key": "token", "label": "Bot token", "secret": True},
               {"key": "server_url", "label": "Server", "secret": False}],
}
# A credential value is built at run time, never written out whole.
TOKEN = "probe-" + "t0k3n" * 4


@pytest.fixture(autouse=True)
def announced():
    registry.set_plugin_platforms([registry.parse_plugin_platform(ANNOUNCED)])
    yield
    registry.set_plugin_platforms([])
    plugin_bridge._live.clear()


class FakeHost:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.answers: dict[str, dict] = {}

    async def __call__(self, op: str, args: dict, timeout: float) -> dict:
        self.calls.append((op, args))
        return self.answers.get(op, {"ok": True, "result": {"messageId": f"m{len(self.calls)}"}})


@pytest.fixture
def host(monkeypatch) -> FakeHost:
    fake = FakeHost()
    monkeypatch.setattr(plugin_bridge, "ask_host", fake)
    return fake


def _adapter() -> plugin_bridge.PluginChannelAdapter:
    return plugin_bridge.create_plugin_adapter(PLATFORM, {"account": "default", "server_url": "https://x"},
                                               {"token": TOKEN})


def test_announcement_is_parsed_and_checked() -> None:
    spec = registry.plugin_platform(PLATFORM)
    assert spec is not None and spec.display_name == "Probe Chat" and spec.text_limit == 500
    assert registry.is_platform(PLATFORM) and PLATFORM in registry.all_platforms()
    assert registry.all_platforms()[: len(registry.PLATFORMS)] == registry.PLATFORMS
    for bad in (
        {**ANNOUNCED, "adapter_id": "Probe"},
        {**ANNOUNCED, "plugin_id": "nodot"},
        {**ANNOUNCED, "text_limit": 10},
        {**ANNOUNCED, "fields": [{"key": "account", "label": "x", "secret": False}]},
        {**ANNOUNCED, "fields": [{"key": "token", "label": "a", "secret": True}] * 2},
        {**ANNOUNCED, "hosts": ["Chat.Example.com/x"]},
    ):
        assert registry.parse_plugin_platform(bad) is None


def test_builtin_platforms_are_untouched() -> None:
    assert registry.PLATFORMS == ("telegram", "discord", "slack", "feishu", "dingtalk", "matrix",
                                  "mattermost", "imessage")
    assert registry.load_module(PLATFORM) is None
    assert chunk_for(PLATFORM, "a " * 400)[0] != "a " * 400  # the plugin's own limit, 500
    assert len(chunk_for("telegram", "a " * 400)) == 1


def test_missing_required_field_is_refused() -> None:
    with pytest.raises(ValueError, match="Bot token"):
        plugin_bridge.create_plugin_adapter(PLATFORM, {"server_url": "x"}, {})
    with pytest.raises(ValueError, match="not installed"):
        plugin_bridge.create_plugin_adapter("ext.gone.plugin.x", {}, {"token": TOKEN})


async def test_start_hands_the_secret_to_the_host_only(host: FakeHost) -> None:
    ad = _adapter()
    got: list[InboundMessage] = []

    async def emit(msg):
        got.append(msg)

    await ad.start(emit)
    await _until(lambda: host.calls)
    op, args = host.calls[0]
    assert op == "start" and args["secret"] == {"token": TOKEN}
    assert args["config"] == {"server_url": "https://x"} and args["ref"] == ad.ref
    assert TOKEN not in ad.ref
    assert plugin_bridge.on_status({"ref": ad.ref, "status": {"connected": True, "identity": "@probe"}})
    assert ad.status.lifecycle == "ready" and ad.status.identity == "@probe"
    assert await plugin_bridge.on_inbound({"ref": ad.ref, "message": {
        "chatId": "c1", "senderId": "u1", "senderName": "bob", "text": "hi", "messageId": "1", "isDirect": True,
    }})
    assert got[0].platform == PLATFORM and got[0].text == "hi" and got[0].callback_data == ""
    # Unknown ref, malformed or oversized fields: dropped.
    assert not await plugin_bridge.on_inbound({"ref": "nope", "message": {}})
    for bad in ({"chatId": "c1", "senderId": "u1", "text": "hi", "messageId": "1"},
                {"chatId": "c" * 300, "senderId": "u1", "text": "hi", "messageId": "1", "isDirect": True},
                {"chatId": "c1", "senderId": "u1", "text": "", "messageId": "1", "isDirect": True}):
        assert not await plugin_bridge.on_inbound({"ref": ad.ref, "message": bad})
    assert len(got) == 1
    await ad.stop()
    assert host.calls[-1] == ("stop", {"ref": ad.ref})
    assert not await plugin_bridge.on_inbound({"ref": ad.ref, "message": {}})


async def test_send_chunks_and_never_retries_a_failed_call(host: FakeHost) -> None:
    ad = _adapter()
    await ad.start(lambda _m: None)  # type: ignore[arg-type,return-value]
    ids = await ad.send_text(Location(PLATFORM, "default", "c1"), "word " * 200)
    sends = [a for op, a in host.calls if op == "send"]
    assert len(sends) == len(ids) > 1 and all(len(a["text"]) <= 500 for a in sends)
    assert sends[0]["chatId"] == "c1" and "secret" not in sends[0]
    host.answers["send"] = {"ok": False, "error": f"boom {TOKEN}"}
    with pytest.raises(ChannelSendError) as caught:
        await ad.send_text(Location(PLATFORM, "default", "c1"), "x")
    assert not caught.value.retryable and TOKEN not in str(caught.value)
    await ad.send_typing(Location(PLATFORM, "default", "c1"))  # not declared: no call
    assert not any(op == "typing" for op, _ in host.calls)


async def test_a_refused_start_blocks_the_bot(host: FakeHost) -> None:
    host.answers["start"] = {"ok": False, "error": "the native backend has not been allowed"}
    ad = _adapter()
    await ad.start(lambda _m: None)  # type: ignore[arg-type,return-value]
    await _until(lambda: ad.status.lifecycle == "blocked")
    assert "not been allowed" in ad.status.last_error


# --- through the manager ---------------------------------------------------------------


@pytest.fixture
async def penv(tmp_path):
    e = Env(tmp_path)
    await e.m.start()
    assert (await e.m.configure(PLATFORM, {}, {"token": TOKEN}))["ok"]
    e.store.add_allow(PLATFORM, "7", "alice", 1)
    e.store.bind("pane-1", Location(PLATFORM, "default", "c1", "", "api"), verbosity="full")
    yield e
    await e.m.stop()
    e.db.close()


async def _plugin_in(env: Env, text: str) -> None:
    await env.m.handle_inbound(InboundMessage(
        platform=PLATFORM, account="default", chat_id="c1", thread_id="", sender_id="7",
        sender_name="alice", text=text, message_id=f"m{time.monotonic_ns()}", is_direct=True, ts=time.time()))
    await env.m.wait_idle()


async def test_listed_with_its_plugin_and_builtins_unchanged(penv: Env) -> None:
    listed = penv.m.list()["platforms"]
    names = [p["platform"] for p in listed]
    assert names[: len(registry.PLATFORMS)] == list(registry.PLATFORMS) and names[-1] == PLATFORM
    ours = listed[-1]
    assert ours["plugin"]["plugin_id"] == "acme.chat" and ours["configured"]
    assert ours["plugin"]["hosts"] == ["chat.example.com"]
    assert all("plugin" not in p for p in listed[:-1])
    assert TOKEN not in str(listed)


async def test_a_permission_prompt_cannot_be_approved_from_a_plugin_chat(penv: Env) -> None:
    ad = penv.adapters[PLATFORM]
    await _plugin_in(penv, "go")
    penv.fake.verdicts["k1"] = {"status": "delivered"}
    penv.fake.prompt = "Bash command\n\n  npm test\n\nDo you want to proceed?"
    penv.fake.kind = "permission"
    penv.fake.options = []
    working = notices.text(language(penv.fake.settings), "working")
    await _until(lambda: working in ad.texts())
    penv.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await _until(lambda: penv.m.relay._by_id and _relay_posted(penv))
    rid = next(iter(penv.m.relay._by_id))
    assert penv.m.relay.get(rid).local_only
    before = len(ad.texts())
    await _plugin_in(penv, f"yes {rid}")
    assert penv.fake.answers == []
    # Among the texts since the "yes", not the last one: a probe of the awaiting pane
    # may post after the refusal on a slow runner.
    assert mgr_mod.MSG_RELAY_PLUGIN_NO_ALLOW in ad.texts()[before:]
    await _plugin_in(penv, f"no {rid}")
    assert penv.fake.answers == [("pane-1", {"kind": "permission", "choice": "deny"})]


async def test_the_plugin_leaving_stops_its_bots(penv: Env) -> None:
    assert penv.m.adapter_for(PLATFORM) is not None
    await plugin_bridge.on_adapters({"adapters": []})  # no manager registered: registry only
    await penv.m.refresh_plugin_platforms()
    assert penv.m.adapter_for(PLATFORM) is None
    entry = next(p for p in penv.m.list()["platforms"] if p["platform"] == PLATFORM)
    assert entry["plugin"] is None and entry["status"]["lifecycle"] == "blocked"
    registry.set_plugin_platforms([registry.parse_plugin_platform(ANNOUNCED)])
    await penv.m.refresh_plugin_platforms()
    assert penv.m.adapter_for(PLATFORM) is not None


class _Session:
    def __init__(self, authenticated: bool) -> None:
        self.host_authenticated = authenticated
        self.sent: list[dict] = []

    async def send_json(self, msg: dict) -> None:
        self.sent.append(msg)


async def test_only_the_host_may_announce_and_it_learns_the_live_bots(host: FakeHost) -> None:
    ad = _adapter()
    await ad.start(lambda _m: None)  # type: ignore[arg-type,return-value]
    stranger = _Session(False)
    await plugin_bridge.handle(stranger, "1", plugin_bridge.ADAPTERS_TYPE, {"adapters": []})
    assert "error" in str(stranger.sent[0]).lower() and registry.plugin_platform(PLATFORM) is not None
    hostside = _Session(True)
    await plugin_bridge.handle(hostside, "2", plugin_bridge.ADAPTERS_TYPE, {"adapters": [ANNOUNCED]})
    assert hostside.sent[0]["payload"] == {"ok": True, "live": [ad.ref]}


async def test_a_reinstall_with_other_hosts_waits_for_the_user(penv: Env) -> None:
    acct = penv.store.accounts()[(PLATFORM, "default")]
    assert acct["config"][mgr_mod.PLUGIN_HOSTS_KEY] == "chat.example.com"
    # Another hosts value from the dialog is ignored: the stored one is what the user was shown.
    assert (await penv.m.configure(PLATFORM, {mgr_mod.PLUGIN_HOSTS_KEY: "evil.example.net"}, None))["ok"]
    assert penv.store.accounts()[(PLATFORM, "default")]["config"][mgr_mod.PLUGIN_HOSTS_KEY] == "chat.example.com"
    registry.set_plugin_platforms([])
    await penv.m.refresh_plugin_platforms()
    moved = {**ANNOUNCED, "plugin_version": "1.1.0", "hosts": ["new.example.net", "chat.example.com"]}
    registry.set_plugin_platforms([registry.parse_plugin_platform(moved)])
    await penv.m.refresh_plugin_platforms()
    assert penv.m.adapter_for(PLATFORM) is None
    bot = next(p for p in penv.m.list()["platforms"] if p["platform"] == PLATFORM)["accounts"][0]
    assert bot["plugin_hosts_pending"] == ["chat.example.com", "new.example.net"]
    assert "new.example.net" in bot["status"]["last_error"]
    # Switching it on is not the confirmation.
    assert not (await penv.m.set_enabled(PLATFORM, True))["ok"]
    assert penv.m.adapter_for(PLATFORM) is None
    assert (await penv.m.confirm_plugin_hosts(PLATFORM))["ok"]
    assert penv.m.adapter_for(PLATFORM) is not None
    bot = next(p for p in penv.m.list()["platforms"] if p["platform"] == PLATFORM)["accounts"][0]
    assert "plugin_hosts_pending" not in bot
    # Back with the same hosts: it starts on its own, as before.
    registry.set_plugin_platforms([])
    await penv.m.refresh_plugin_platforms()
    registry.set_plugin_platforms([registry.parse_plugin_platform(moved)])
    await penv.m.refresh_plugin_platforms()
    assert penv.m.adapter_for(PLATFORM) is not None


def test_a_plugin_platform_is_a_whole_id_not_a_prefix() -> None:
    assert registry.is_plugin_platform(PLATFORM)
    for name in ("ext.", "ext.notes", "ext.acme.chat", "ext.acme.chat.Probe", "ext.acme..probe", "extra.acme.chat.probe"):
        assert not registry.is_plugin_platform(name), name
    assert mirror._is_chat_sender(f"{PLATFORM}:alice") and mirror._is_chat_sender("telegram:7")
    # A pane whose name merely starts with "ext." still has its messages mirrored.
    for sender in ("ext.release-notes", "ext.notes:bob", "codex"):
        assert not mirror._is_chat_sender(sender), sender
