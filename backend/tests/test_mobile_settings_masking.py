"""Names on a phone's settings: credentials written into them are masked while
Guard is on, and a masked name is never saved back. The credentials are made up
at run time; none is real."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agent_team_backend import app, mobile_settings, mobile_settings_lists, prompt_skills, share_links
from agent_team_backend.channels import secret_values
from agent_team_backend.mobile_mask import MASK

from .test_mobile_settings import (  # noqa: F401 - env, link, phone_key and routing are fixtures
    PHONE, _action_frame, _catalog, _find, _results, _sent, _set_frame, changes, env, link, phone_key, routing,
)

SECRET = "sk-" + "a1B2" * 8


@pytest.fixture(params=[True, False], ids=["guard on", "guard off"])
def guard_on(request, monkeypatch) -> bool:
    monkeypatch.setattr(secret_values, "on", lambda: request.param)
    return request.param


@pytest.fixture
def account(env, monkeypatch) -> list[str]:
    """One account whose name holds a credential; the names saved from the phone."""
    saved: list[str] = []

    async def no_window(_action: str) -> None:
        return None

    monkeypatch.setattr(mobile_settings_lists, "_profiles_changed", no_window)
    listed = {"profiles": [{"id": "p1", "agentKey": "claude", "name": f"Work {SECRET}"}], "defaults": {},
              "defaultNames": {}, "paneDefaults": {}, "slotOrder": {}, "homeOwners": {}}
    store = SimpleNamespace(rename=lambda _slot, name: saved.append(name), list=lambda: listed)
    monkeypatch.setattr(app, "cli_profiles_store", store, raising=False)
    return saved


async def test_a_credential_in_a_name_is_masked_while_guard_is_on(link, phone_key, account, guard_on) -> None:
    rows = _find(await _catalog(link), "cli_profiles")["rows"]
    row = next(r for r in rows if r["rowId"] == "claude/p1")
    shown = f"Work {MASK}" if guard_on else f"Work {SECRET}"
    assert row["label"] == row["values"]["label"] == shown


def test_a_bot_credential_in_a_name_is_masked_whatever_guards_switch_says(monkeypatch, guard_on) -> None:
    from agent_team_backend.channels import redact

    credential = "bot-" + "Ab3x" + "Y7qLm2Zp9Wd4"  # made up here
    monkeypatch.setattr(redact._filter, "_secrets", {credential})
    shown = mobile_settings._shown(f"Work {credential}")
    assert shown.startswith("Work ") and credential not in shown
    assert mobile_settings._writes_a_mask(f"Work {credential}", shown)


async def test_a_masked_name_is_not_saved_over_the_real_one(link, phone_key, account, guard_on) -> None:
    ms = link._mobile_settings  # refused whatever Guard says: the phone may have loaded it before
    for n, value in enumerate((f"Work {MASK}", f"Work 2 {MASK}")):
        await ms.on_set(_set_frame(phone_key, "cli_profiles.label", json.dumps(value), row_id="claude/p1",
                                   req_id=f"m-{n}"))
        assert _results(link)[-1] == {"phoneId": PHONE, "reqId": f"m-{n}", "state": "refused",
                                      "reason": "invalid_value"}
    assert account == []
    # Any other name is taken as before.
    await ms.on_set(_set_frame(phone_key, "cli_profiles.label", '"Home"', row_id="claude/p1", req_id="m-9"))
    assert _results(link)[-1]["state"] == "applied" and account == ["Home"]


def test_a_cut_share_link_is_not_saved_over_the_whole_one() -> None:
    link_url = f"{share_links.SHARE_BASE}/s/{'L' * 22}#k={'q' * 43}"  # the real shape, a made-up key
    cut = mobile_settings._masked(link_url)
    assert cut != link_url and MASK not in cut
    assert mobile_settings._writes_a_mask(link_url, f"Mine {cut}")
    # Without a credential or a link in it, any name may have an ellipsis.
    assert not mobile_settings._writes_a_mask("Work", "Work…")
    assert not mobile_settings._writes_a_mask(link_url, "Work")


async def test_a_model_name_is_shown_as_it_is(link, phone_key, routing, guard_on) -> None:
    long_name = "model-" + "a1b2c3d4" * 5  # reads like a key; masked, it could not be edited
    table = routing.read_global()
    table["categories"][0]["name"] = f"Images {SECRET}"
    table["categories"][0]["picks"][0]["model"] = long_name
    routing.save_global({"categories": table["categories"]})
    row = next(r for r in _find(await _catalog(link), "taskRouting")["rows"] if r["rowId"] == "0:0")
    assert row["values"]["model"] == long_name
    assert (SECRET in row["label"]) is not guard_on


def _secret_category(routing) -> None:
    table = routing.read_global()
    table["categories"][0]["name"] = f"Images {SECRET}"
    routing.save_global({"categories": table["categories"]})


async def test_a_name_on_a_change_card_is_masked_as_in_the_list(link, phone_key, routing, guard_on) -> None:
    long_name = "model-" + "a1b2c3d4" * 5
    _secret_category(routing)
    await link._mobile_settings.on_set(_set_frame(phone_key, "taskRouting.model", json.dumps(long_name), row_id="0:0"))
    assert _results(link)[-1]["state"] == "needs_confirm"
    label = _sent(link, "mobile.confirm")[-1]["items"][0]["label"]
    assert label.startswith(f"Images {MASK if guard_on else SECRET} · ")
    assert label.endswith(f" → {long_name}")  # what is approved has to be readable


async def test_a_name_on_a_row_actions_card_is_masked(link, phone_key, routing, guard_on) -> None:
    _secret_category(routing)
    await link._mobile_settings.on_action(_action_frame(phone_key, "taskRouting.removePick", row_id="0:0"))
    body = _sent(link, "mobile.confirm")[-1]["body"]
    assert body.startswith(f"Images {MASK if guard_on else SECRET} · ")


async def test_the_words_of_an_actions_own_card_are_masked(link, phone_key, guard_on) -> None:
    async def card(_ctx):
        return "Share", f"from {SECRET}", [{"id": "share.create", "label": f"{SECRET}.html"}]

    async def run(_ctx):
        return "done", "", ""

    action = mobile_settings.Action("share.create", "share-create", "b", run, card=card)
    ctx = mobile_settings.ActionContext(phone_id=PHONE, lang="en-US", row_id="", args={})
    assert await link._mobile_settings._action_card(action, ctx) is not None
    sent = _sent(link, "mobile.confirm")[-1]
    shown = MASK if guard_on else SECRET
    assert sent["body"] == f"from {shown}"
    assert sent["items"][0]["id"] == "share.create" and (SECRET in sent["items"][0]["label"]) is not guard_on


async def test_the_asking_panes_name_is_masked_on_a_card(link, phone_key, env, guard_on) -> None:
    await changes.propose("quota_failover.policy", "auto", actor={"kind": "pane", "pane": f"lead {SECRET}"},
                          reason="r")
    body = _sent(link, "mobile.confirm")[-1]["body"]
    assert "lead" in body and (SECRET in body) is not guard_on and (MASK in body) is guard_on


def test_a_name_is_masked_by_the_rules_of_a_prompt() -> None:
    value = "hunter" + "22"
    assert mobile_settings._masked(f"deploy --password {value}") == f"deploy --password {MASK}"


@pytest.mark.parametrize("name", ["quarterly report " * 100, "季度報告" * 400], ids=["words", "no spaces"])
def test_a_long_name_is_not_taken_for_a_masked_one(name: str) -> None:
    name = name.strip()
    assert len(name) > 1000 and mobile_settings._masked(name) == name
    assert not mobile_settings._writes_a_mask(name, name[:50] + "…")


@pytest.mark.parametrize("lang", sorted(prompt_skills.LANGUAGES))
def test_the_settings_own_words_are_never_masked(lang: str) -> None:
    for item in mobile_settings._all_items():
        if isinstance(item, mobile_settings.Setting):
            label = mobile_settings.setting_label(item.key, lang)
            for change in ("100000 → 200000", "unlimited → automatic"):
                assert mobile_settings._masked(f"{label}: {change}") == f"{label}: {change}"
