"""A card sent away names a file without the user's folder (card_paths)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from agent_team_backend import card_paths, change_gate_text, mobile_gate_cards

WS = "/Users/someone/clients/acme/site"


@pytest.mark.parametrize(("path", "said"), [
    (f"{WS}/docs/a.html", "docs/a.html"),
    (f"{WS}/.agent-team/plans/a.html", ".agent-team/plans/a.html"),
    (WS, "~/\u2026/acme/site"),  # the workspace itself: its name alone would fit another
    (f"{WS}/../other/a.html", "~/clients/acme/site/../other/a.html"),
    (f"{WS}-old/docs/a.html", "~/\u2026/docs/a.html"),
    ("/Users/someone/Downloads/a.pdf", "~/Downloads/a.pdf"),
    ("/Users/someone/a.pdf", "~/a.pdf"),
    ("/home/someone/x/y/a.pdf", "~/\u2026/y/a.pdf"),
    ("C:\\Users\\someone\\Documents\\work\\a.pdf", "~/\u2026/work/a.pdf"),
    ("/Volumes/Acme/2026/work/a.pdf", "\u2026/work/a.pdf"),
    ("docs/a.html", "docs/a.html"),
    ("plan.html", "plan.html"),
])
def test_a_path_is_said_without_the_users_folder(path: str, said: str) -> None:
    assert card_paths.short_path(path, WS) == said


def test_same_named_files_in_two_folders_still_read_apart() -> None:
    a, b = (card_paths.short_path(f"/Users/someone/x/{d}/report.pdf", WS) for d in ("may", "june"))
    assert a != b


@pytest.mark.parametrize("field", sorted(card_paths.PATH_FIELDS - {"cwd"}))
def test_no_path_field_sends_the_users_folder_to_a_phone(field: str) -> None:
    for kind in ("share.create", "memory.update", "plugin_dev.reload", "plugin.install_file", "workspace.remove"):
        request = {"kind": kind, "workspace": WS, "items": [
            {"id": f"{WS}/a", "label": "/Users/someone/other/deep/a.html",
             "detail": {field: "/Users/someone/other/deep/a.html"}}]}
        words = json.dumps(mobile_gate_cards.card_words(request, "en-US"), ensure_ascii=False)
        title, body, items, _ids, wording = mobile_gate_cards.card_words(request, "en-US")
        assert "someone" not in json.dumps([title, body, items, wording]), words
        assert "deep/a.html" in json.dumps(items)


def test_a_command_keeps_what_it_runs_and_says_the_home_as_a_tilde() -> None:
    detail: dict[str, Any] = {"command": f"/usr/local/bin/npx -y files {WS} /Users/someone --dir=/Users/someone/b"}
    request = {"kind": "mcp_server.command", "items": [{"id": "x", "label": "x", "detail": detail}]}
    items = mobile_gate_cards.card_words(request, "en-US")[2]
    assert "/usr/local/bin/npx -y files ~/clients/acme/site ~ --dir=~/b" in items[0]["label"]
    assert detail["command"].startswith("/usr/local/bin/npx -y files /Users/someone")  # the request is whole
    assert "/Users/someone" in str(change_gate_text.window_card(request, "en"))


@pytest.mark.parametrize("rest", ["/a|sh", "/a/b/c/d;rm", "/a/../../b", "/a/b/$(rm x)/c"])
def test_nothing_of_a_command_is_folded_away(rest: str) -> None:
    detail = {"command": f"run /Users/someone{rest}"}
    request = {"kind": "execution.enable", "items": [{"id": "x", "label": "x", "detail": detail}]}
    assert card_paths.short(request)["items"][0]["detail"]["command"] == f"run ~{rest}"


@pytest.mark.parametrize("kind", ["plugin.agent_write", "plugin.browser_write", "plugin.git_account_bind"])
def test_the_lines_a_plugin_wrote_say_no_user_folder(kind: str) -> None:
    detail = {"text_lines": [WS, f"Workspace: {WS}"]}
    request = {"kind": kind, "items": [{"id": "x", "label": "x", "detail": detail}]}
    title, body, items, _ids, _wording = mobile_gate_cards.card_words(request, "en-US")
    assert "someone" not in json.dumps([title, body, items]) and "acme/site" in json.dumps(items)
