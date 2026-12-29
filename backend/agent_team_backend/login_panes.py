"""Which panes are CLI sign-in panes, so their sign-in stays theirs.

A sign-in pane runs a CLI's own login flow. Its screen holds what that flow
prints — an authorization URL, a device code, the code the user pastes back —
and none of it may reach another pane, a chat or a log another agent reads.
Nor may anything but the user type into it: a wizard that takes typed input
(a menu choice, a pasted key) would otherwise let an agent finish the sign-in
on an account it controls.

A pane counts as one when its terminal was spawned with any sign-in marker:
the window's own ``login_pane`` (set for every sign-in pane it spawns), or the
backend's ``login_profile_id`` / ``live_login`` / ``account_dir_login``. The
marker is remembered when the terminal is created (terminals.py), so it holds
after the PTY exits or its window disconnects, until that pane id is reused
for an ordinary terminal (a restored pane) or the backend restarts. Read-only;
nothing here touches a credential.
"""

from __future__ import annotations

import re
from typing import Any

_LOGIN_MARKERS = ("login_pane", "login_profile_id", "live_login", "account_dir_login")

#: Pane ids whose latest terminal was spawned as a sign-in.
_known: set[str] = set()


def note(pane_id: str, metadata: dict[str, Any] | None) -> None:
    """Record what the terminal just spawned for ``pane_id`` is."""
    if not pane_id:
        return
    if any((metadata or {}).get(key) for key in _LOGIN_MARKERS):
        _known.add(pane_id)
    else:
        _known.discard(pane_id)


def is_login_pane(pane_id: str) -> bool:
    """True when ``pane_id``'s terminal was spawned as a CLI sign-in."""
    if not pane_id:
        return False
    if pane_id in _known:
        return True
    from . import app

    for tid, owner in list(app._PTY_OWNERS.items()):
        term = getattr(owner, "terminals", {}).get(tid)
        if term is None or term.pane_id != pane_id:
            continue
        metadata = term.metadata or {}
        if any(metadata.get(key) for key in _LOGIN_MARKERS):
            return True
    return False


def _reset_for_test() -> None:
    _known.clear()


#: "code" that is not a code: the programs' own names, and source code as the
#: launch prompts speak of it. Nor is the plan in Claude Code's opening a payment.
_NOT_A_CODE = re.compile(
    r"\bAPI Usage Billing\b|\b(?:claude|qwen|kimi|vs|open|own|source|run|runs|running|execute|executes|executing|edit|untrusted|malicious)"
    r"\s+code\b", re.IGNORECASE | re.ASCII)
#: A file's path, whose folders may have any name (~/code, ~/login). Not a lone
#: "/login", nor what may be the rest of an address.
_PATH = re.compile(r"(?<![\w:/.~\\-])(?:~[\\/]|[A-Za-z]:[\\/]|/(?=[^\s/]+/))\S*", re.ASCII)
#: The signs of a sign-in or a payment: the same rules, in the same order, as
#: src/renderer/src/lib/signInScreen.ts.
_SIGN_IN_SIGNS = (
    re.compile(r"https?:|\bwww\.|[?&][\w.-]+=", re.IGNORECASE | re.ASCII),
    re.compile(r"\bcodes?\b|passcode|password|\bpins?\b|\botp\b|verif", re.IGNORECASE | re.ASCII),
    re.compile(r"\b(?:sign(?:ed|ing)?|log(?:ged|ging)?)[ -]?(?:in|on|up)\b|\blogin\b|authoriz|authoris|authentic|\boauth\b"
               r"|credential|api[ -]?key|\btokens?\b", re.IGNORECASE | re.ASCII),
    re.compile(r"\bpay(?:ment|ing)?\b|\bpaid\b|billing|purchase|subscri|upgrade|\bcredits?\b|\bbuy\b|\bquota\b|usage limit",
               re.IGNORECASE | re.ASCII),
    re.compile("登入|登录|登錄|代碼|代码|驗證|验证|授權|授权|密碼|密码|付款|付費|付费|訂閱|订阅|購買|购买|額度|额度"),
    re.compile("ログイン|サインイン|認証|コード|パスワード|支払|로그인|인증|코드|비밀번호|결제"),
    re.compile(r"(?<![\w/.-])[A-Z0-9]{3,8}(?:-[A-Z0-9]{3,8})+(?![\w/.-])", re.ASCII),
    re.compile(r"(?<![\w/.-])(?=[A-Z]*\d)(?=\d*[A-Z])[A-Z0-9]{6,12}(?![\w/.-])", re.ASCII),
    re.compile(r"(?<![\w/.-])\d(?:[ -]?\d){5,8}(?![\w/.-])", re.ASCII),
    re.compile(r"(?<![\w/.~-])(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{20,}(?![\w/.-])", re.ASCII),
    re.compile(r"^[ \t│]*(?:(?=[A-Z0-9-]*\d)[A-Z0-9-]{4,12}|[A-Z0-9]{3,8}-)[ \t│]*$", re.ASCII | re.MULTILINE),
)


#: The same for a CLI's own approval box: the command it asks about may name an
#: address or a token, so only what a sign-in or a payment itself says counts.
_IN_AN_APPROVAL = (
    re.compile(r"\b(?:one[- ]time|device|verification|confirmation|pairing|activation|access|authori[sz]ation|sign[- ]?in|log[- ]?in)"
               r"\s+code\b", re.IGNORECASE | re.ASCII),
    re.compile(r"\b(?:enter|paste|copy|type|use)\s+(?:the|this|your)\s+(?:[\w-]+\s+)?code\b", re.IGNORECASE | re.ASCII),
    re.compile(r"\b(?:sign|log)(?:ging|ing)?[ -]?in\s+(?:with|to|on|using|at|again|here)\b|\bnot (?:signed|logged) in\b"
               r"|\blogin method\b|\bin your browser\b", re.IGNORECASE | re.ASCII),
    re.compile(r"\b(?:buy|purchase|add)\s+(?:more\s+|top-up\s+)?credits?\b|\busage credits\b|\bpayment method\b"
               r"|\bupgrade (?:your|to a) .{0,30}plan\b", re.IGNORECASE | re.ASCII),
    _SIGN_IN_SIGNS[4],
    _SIGN_IN_SIGNS[5],
)
_ADDRESS = re.compile(r"https?:", re.IGNORECASE)
_ONE_TIME_CODE = re.compile(r"(?<![\w/.-])[A-Z0-9]{4,5}-[A-Z0-9]{4,5}(?![\w/.-])", re.ASCII)


def holds_sign_in(screen: str, *, approval: bool = False) -> bool:
    """Whether a pane's screen may hold what a sign-in or a payment shows: an
    address, a one-time code, or words about either. Its text then goes to no
    chat, whatever Guard's switch says. Leans to yes. *approval*: the text is a
    CLI's approval box for a tool (a command, a file), and nothing else."""
    screen = _PATH.sub(lambda path: path[0] if re.search(r"[?&=%#]", path[0]) else " ", screen)
    if approval:
        return any(sign.search(screen) for sign in _IN_AN_APPROVAL) or bool(
            _ADDRESS.search(screen) and _ONE_TIME_CODE.search(screen))
    text = _NOT_A_CODE.sub(" ", screen)
    return any(sign.search(text) for sign in _SIGN_IN_SIGNS)


def holds_sign_in_around(told: str, box: str) -> bool:
    """The same for the text a prompt is told with, when *box* is the approval
    box in it: only the box may name an address, not the lines above it."""
    if not box:
        return holds_sign_in(told)
    above = told[:-len(box)] if told.endswith(box) else "" if box.endswith(told) else told
    return holds_sign_in(box, approval=True) or holds_sign_in(above)
