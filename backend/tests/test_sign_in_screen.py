"""Which screens keep their text off the chats (login_panes.holds_sign_in): the
samples of src/renderer/src/lib/__tests__/signInScreen.test.ts."""

from __future__ import annotations

import pytest

from agent_team_backend import agent_messaging, login_panes
from agent_team_backend.channels import default_seams
from agent_team_backend.mcp_server import server as plan_mcp

# Made up, and put together here: no address or code stands in this file.
URL = "".join(["https", "://", "login.example.test", "/activate"])
CODE = "-".join(["WXYZ", "2345"])
DIGITS = "".join(["482", "913"])


def _trust(folder: str) -> str:
    return (f" You are in {folder}\n\n Trust this folder? Codex can read, edit, and run files here.\n\n"
            " › 1. Trust and continue\n   2. Open restricted")


KEPT_BACK = [
    f"Open this page:\n{URL}",
    "  " + "?".join(["cli", "state=abc"]),
    f"  {CODE}  ",
    "".join(["K7", "Q2", "ZP"]),
    "Your number: " + "".join(["482", "913"]),
    "".join(["abcd1234", "efgh5678", "ijkl9012"]),
    "Paste the code here",
    "Select login method:\n› 1. Account\n  2. Other",
    "You are not signed in.",
    "› 1. Buy more credits\n  2. Wait",
    "Upgrade to continue",
    "請輸入code",
    f"Use the url below to sign in\n{URL}",
    f"Finish signing in via your browser\n{URL}",
    DIGITS,
    " WXYZ\n 2345",
    " WXYZ-\n QRST",
    "Run /login",
    _trust("~/code/app") + "\n Paste code here",
    "?".join(["/oauth/authorize", "code=abc"]),
    "請輸入驗證碼", "请先登录", "認証が必要です", "로그인이 필요합니다",
]
LET_THROUGH = [
    " You are in /Users/alex/proj-20261226/v2\n\n Trust this folder? Codex can read, edit, and run files here, subject to your "
    "permission settings.\n\n › 1. Trust and continue\n   2. Open restricted",
    " Accessing workspace:\n /Users/alex/proj\n\n Quick safety check: Is this a project you created or one you trust? (Like your own "
    "code, a well-known\n open source project, or work from your team).\n\n Claude Code'll be able to read, edit, and execute files "
    "here.\n\n ❯ 1. Yes, I trust this folder\n   2. No, exit\n\n Enter to confirm · Esc to cancel",
    " Pick a theme\n ❯ 1. Dark\n   2. Light\n\n Enter to confirm",
    " Hooks need review\n 1 hook is new or changed.\n\n › 1. Review hooks\n   2. Trust all and continue\n\n Press enter to confirm or "
    "esc to go back",
    *map(_trust, ("~/code/app", "~/Code/app", "~/token-tool", "~/login", "~/upgrade-kit", "~/pay-app", "/Users/alex/code/app",
                  "/Users/alex/登入頁", "C:\\code\\app")),
]
#: An approval box whose command names an address, and what may stand above it.
BOX = f"Would you like to run the following command?\n $ curl {URL}?token=1\n› 1. Yes"
ABOVE = [
    ("", False),
    (" Claude Code v2.1.329\n Opus 5.5 · API Usage Billing\n ~/code/app\n", False),
    (f" {URL}\n", True),
    (f" Use the url below to sign in\n {URL}\n Paste code here if prompted\n", True),
    (f" Finish signing in via your browser\n {URL}\n", True),
    (f" {CODE}\n", True),
    (f" {DIGITS}\n", True),
    (" " + "".join(["K7", "Q2", "ZP"]) + "\n", True),
    (" WXYZ\n 2345\n", True),
]


@pytest.mark.parametrize("screen", KEPT_BACK)
def test_a_screen_that_may_hold_a_sign_in_is_kept_back(screen: str) -> None:
    assert login_panes.holds_sign_in(screen)


@pytest.mark.parametrize("screen", LET_THROUGH)
def test_a_launch_prompt_is_let_through(screen: str) -> None:
    assert not login_panes.holds_sign_in(screen)


@pytest.mark.parametrize("screen,kept", [
    (f"Would you like to run the following command?\n $ curl {URL}?token=1\n› 1. Yes", False),
    ('Would you like to run the following command?\n $ git commit -m "check the exit code"\n› 1. Yes', False),
    (f"Allow this device? Open {URL}\n {CODE}\n› 1. Allow", True),
    ("Enter the device code\n› 1. Allow", True),
    ("Buy more credits?\n› 1. Yes", True),
])
def test_in_an_approval_box_only_the_sign_in_itself_counts(screen: str, kept: bool) -> None:
    assert login_panes.holds_sign_in(screen, approval=True) is kept


@pytest.mark.parametrize("above,kept", ABOVE)
def test_only_the_approval_box_may_name_an_address(above: str, kept: bool) -> None:
    assert login_panes.holds_sign_in_around(above + BOX, BOX) is kept


def test_a_box_that_is_not_known_is_read_as_any_screen() -> None:
    assert login_panes.holds_sign_in_around(BOX, "")
    assert not login_panes.holds_sign_in_around(BOX[-20:], BOX)


@pytest.mark.parametrize("sign_in", [True, False])
async def test_a_switched_pane_on_a_sign_in_is_answered_at_the_computer_only(monkeypatch: pytest.MonkeyPatch, sign_in: bool) -> None:
    async def window(_workspace: str, _op: str, **_kw: object) -> dict[str, object]:
        return {"ok": True, "result": {"status": "awaiting", **({"signInOnScreen": True} if sign_in else {})}}

    agent_messaging._reset_for_test()
    agent_messaging.register("pw", "worker", "/ws/alpha", agent_key="codex")
    monkeypatch.setattr(plan_mcp, "_ui_request", window)
    try:
        info = await default_seams().awaiting_info("pw")
    finally:
        agent_messaging._reset_for_test()
    assert info["answerable"] is not sign_in
    assert (info["prompt"], info["options"]) == ("", [])
