"""rich.history reads a conversation from its first row for the readers that
watermark their store.

Antigravity, Cursor, OpenCode, Goose and Hermes keep a row watermark in
``seen_keys`` and treat a store's rows at first sight as history, so the live
scan never replays them. rich.history replays parse_activity with a fresh key
set, which used to make every read a first sight: 0 turns, however much the
pane had said (Antigravity measured: 0 turns read fresh, 2 rows read from the
start). Each reader now names the keys that read its store from the start.

Pinned per vendor on its shared regression fixture (the real store format):
a turn written before the pane was bound comes back, prompt and reply; a turn
committed into the store's WAL since the last read is not hidden by the cache;
and the live first-sight rule is unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_team_backend import app, login_panes
from tests.cli_regression.support.vendor_data import VendorData

VENDORS = ["antigravity", "cursor", "opencode", "goose", "hermes"]


def _pb(number: int, value: bytes) -> bytes:
    """A length-delimited protobuf field (every length here is < 128)."""
    tag = number << 3 | 2
    head = bytes([tag]) if tag < 0x80 else bytes([tag & 0x7F | 0x80, tag >> 7])
    return head + bytes([len(value)]) + value


def _second_turn(data: VendorData, vendor: str) -> None:
    """The shared fixtures of these two carry no prompt row: write one more
    turn, prompt and reply, in the store's own format (the shapes the vendor
    tests decode)."""
    (con,) = data.connections.values()
    if vendor == "antigravity":
        con.execute("INSERT INTO steps VALUES (1, 14, 3, ?, ?)",
                    (b"", _pb(19, _pb(2, b"second prompt"))))
        con.execute("INSERT INTO steps VALUES (2, 15, 3, ?, ?)",
                    (b"", _pb(20, _pb(1, b"second reply"))))
    else:
        con.execute("INSERT INTO blobs VALUES ('u2', ?)", (json.dumps({"role": "user", "content": [
            {"type": "text", "text": "<user_query>\nsecond prompt\n</user_query>"}]}).encode(),))
        con.execute("INSERT INTO blobs VALUES ('a2', ?)", (json.dumps(
            {"role": "assistant", "content": [{"type": "text", "text": "second reply"}]}).encode(),))
    con.commit()


@pytest.fixture()
def materialize(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, set_home):
    made: list[VendorData] = []

    def make(vendor: str) -> VendorData:
        data = VendorData(vendor, tmp_path, monkeypatch, set_home)
        for phase in ("initial", "response", "complete"):
            data.apply(phase)
        monkeypatch.setattr(app, "_live_scans", {(str(data.workspace), data.fixture["sessionId"]): {
            "vendor": vendor, "session_id": data.fixture["sessionId"],
            "session_file": str(data.path), "panes": {"pane-h"},
        }})
        made.append(data)
        return data

    app._history_cache.clear()
    login_panes._reset_for_test()
    yield make
    for data in made:
        data.close()


@pytest.mark.parametrize("vendor", VENDORS)
async def test_turns_written_before_the_pane_opened_are_read_back(materialize, vendor: str) -> None:
    data = materialize(vendor)

    page = await app.scan_session_history(pane_id="pane-h")

    assert page["ok"] is True, page
    assert [t["reply"] for t in page["turns"]] == [data.fixture["expected"]["reply"]]
    if vendor in ("antigravity", "cursor"):
        _second_turn(data, vendor)  # into the open WAL: the db file itself is unchanged
        page = await app.scan_session_history(pane_id="pane-h")
        assert [(t["prompt"], t["reply"]) for t in page["turns"]][-1] == ("second prompt", "second reply")
    else:
        assert page["turns"][0]["prompt"]


@pytest.mark.parametrize("vendor", VENDORS)
def test_the_live_first_sight_still_skips_history(materialize, vendor: str) -> None:
    data = materialize(vendor)
    reader = next(r for r in app._readers if r.vendor == vendor)

    assert reader.parse_activity(data.path, set()) == []


async def test_a_store_longer_than_one_pass_is_read_whole(
    materialize, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend.cli_vendors import goose

    data = materialize("goose")
    monkeypatch.setattr(goose, "_MAX_MESSAGES_PER_PASS", 1)

    page = await app.scan_session_history(pane_id="pane-h")

    assert [t["reply"] for t in page["turns"]] == [data.fixture["expected"]["reply"]]
