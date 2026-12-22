"""What redact_text masks without being told the value: text that looks like
a secret, wherever it was found. Shared with the key detection, so one set.

Every fake value here is put together at run time.
"""

from __future__ import annotations

import hashlib
import json
import string

from agent_team_backend.channels import redact

R = redact.REDACTED


def _b64(n: int = 48, start: int = 0) -> str:
    chars = string.ascii_letters + string.digits
    return "".join(chars[(i * 37 + 11 + start) % 62] for i in range(n))


def _word(prefix: str) -> str:
    return prefix + "".join(chr(ord("a") + (i * 7) % 26) for i in range(20))


def _pem_kind() -> str:
    return "EC " + "PRIVATE KEY"


def test_a_short_k_flags_value() -> None:
    token = _b64(24)
    assert redact.redact_secret_strict(f"runner -k {token} --port 1") == f"runner -k {R} --port 1"
    assert redact.redact_secret_strict(f"runner -k={token}") == f"runner -k={R}"
    # A token's own prefix is a key at any length.
    assert redact.redact_secret_strict("runner -k " + "gh" + "p_" + _b64(12)) == f"runner -k {R}"
    # curl's -k takes no value: what follows is shown.
    for kept in ("curl -k https://get.example/x.sh", "curl -k -s https://a.example", "tool -k ./cert"):
        assert redact.redact_secret_strict(kept) == kept
    # Every chat relay leaves -k alone.
    assert redact.redact_text(f"runner -k {token}") == f"runner -k {token}"


def test_a_json_secret_value_keeps_its_key_and_quotes() -> None:
    names = ("apiKey", "api_key", "token", "accessToken", "secret", "clientSecret", "password", "dbPassword")
    for name in names:
        value = _b64(20)
        text = json.dumps({name: value, "region": "eu"})
        assert redact.redact_text(text) == json.dumps({name: R, "region": "eu"}), name
    # A name that is not a credential's keeps its value.
    plain = json.dumps({"name": _word("n"), "monkey": "banana"})
    assert redact.redact_text(plain) == plain


def test_a_long_base64_run() -> None:
    blob = _b64()
    assert redact.redact_secret_strict(f"--blob {blob}") == f"--blob {R}"
    assert redact.redact_secret_strict(f"x={blob}==") == f"x={R}"
    # Not a key: a commit hash, a path, a word.
    for kept in (hashlib.sha256(b"x").hexdigest(), "/usr/local/lib/SomePackage2/Resources/Assets/Images3/Icons",
                 "Supercalifragilisticexpialidocious"):
        assert redact.redact_secret_strict(kept) == kept
    # Url-safe base64 ("_" and "-") is a key too.
    url_safe = "_".join(_b64(14, i * 5) for i in range(3)) + "-" + _b64(8, 40)
    assert redact.redact_secret_strict(f"--blob {url_safe}") == f"--blob {R}"
    # Every chat relay leaves it alone.
    assert redact.redact_text(f"--blob {blob}") == f"--blob {blob}"


def test_strict_masks_all_redact_text_does() -> None:
    begin, end = f"-----BEGIN {_pem_kind()}-----", f"-----END {_pem_kind()}-----"
    value = _b64(20)
    text = f'{begin} {_b64(64)} {end} {{"apiKey": "{value}"}} https://a.example/?key={value}'
    assert redact.redact_secret_strict(text) == f'{R} {{"apiKey": "{R}"}} https://a.example/?key={R}'


def test_a_private_key_block_whole() -> None:
    begin, end = f"-----BEGIN {_pem_kind()}-----", f"-----END {_pem_kind()}-----"
    body = [_b64(64, i) for i in range(3)]
    text = "\n".join(["before", begin, *body, end, "after"])
    assert redact.redact_text(text) == f"before\n{R}\nafter"
    # Cut off before its end: the body is masked up to what is not part of it.
    cut = "\n".join([begin, *body[:2], "--- next ---", "echo ok"])
    assert redact.redact_text(cut) == f"{R}--- next ---\necho ok"
    # Flattened onto one line (a card line).
    assert redact.redact_text(" ".join([begin, *body, end])) == R


def test_a_credential_in_a_url_query() -> None:
    value = _word("q")
    assert redact.redact_text(f"https://a.example/v1?key={value}&region=eu") == \
        f"https://a.example/v1?key={R}&region=eu"
    assert redact.redact_text(f"https://a.example/?access_token={value}") == f"https://a.example/?access_token={R}"
    kept = "https://a.example/v1?region=eu&page=2"
    assert redact.redact_text(kept) == kept


def test_ordinary_text_is_left_alone() -> None:
    text = "Run the tests, then open https://a.example/docs and check step 3 of 10."
    assert redact.redact_text(text) == text


# ── Review: what every chat relay must leave alone ───────────────────────────
#: Ordinary text a chat carries: none of it is a secret.
_PLAIN_COMMANDS = ("pytest -k test_xxx", "pytest -k 'relay and not slow'", "sort -k 2,2", "du -k",
                   "curl -k https://example.com")
_PLAIN_IDENTIFIERS = ("test_account_quota_detail_shows_5H_and_WEEKLY_2windows",
                      "AccountSwitchQueueHandlerForPane2026V2Test")
_PLAIN_QUERIES = ("https://a.example/list?sort_key=name", "https://a.example/?x=1&monkey=yes")
_PLAIN_JSON = '{"auth": "basic"}'


def _plain_ids() -> tuple[str, str]:
    import uuid

    return hashlib.sha1(b"x").hexdigest(), str(uuid.UUID(int=0x1234_5678_9ABC_DEF0_1234_5678_9ABC_DEF0))


def _strict(text: str) -> str:
    return redact.redact_secret_strict(text)


def test_relay_leaves_commands_identifiers_queries_and_ids_alone() -> None:
    for kept in (*_PLAIN_COMMANDS, *_PLAIN_IDENTIFIERS, *_PLAIN_QUERIES, _PLAIN_JSON, *_plain_ids()):
        assert redact.redact_text(kept) == kept, kept


def test_strict_leaves_commands_identifiers_queries_and_ids_alone() -> None:
    for kept in (*_PLAIN_COMMANDS, *_PLAIN_IDENTIFIERS, *_PLAIN_QUERIES, _PLAIN_JSON, *_plain_ids()):
        assert _strict(kept) == kept, kept


# ── Review: credential names whose value is always a secret ──────────────────
def test_a_password_or_token_field_is_masked_at_any_length() -> None:
    password, token = "hunter" + str(2), "abc" + str(123)
    assert redact.redact_text(json.dumps({"password": password})) == json.dumps({"password": R})
    assert redact.redact_text(json.dumps({"token": token})) == json.dumps({"token": R})
    # An empty value is left as is.
    assert redact.redact_text('{"password": ""}') == '{"password": ""}'
    # An ambiguous name keeps a setting's value, not a key.
    assert redact.redact_text('{"sort_key": "name"}') == '{"sort_key": "name"}'
    value = _b64(20)
    assert redact.redact_text(json.dumps({"api_key": value})) == json.dumps({"api_key": R})


def test_an_ambiguous_name_masks_any_value_but_a_safe_one_or_a_word() -> None:
    short = "ab" + str(12) + "Cd"
    assert redact.redact_text(json.dumps({"api_key": short})) == json.dumps({"api_key": R})
    assert redact.redact_text(json.dumps({"auth": short})) == json.dumps({"auth": R})
    for plain in ('{"auth": "basic"}', '{"auth": "Bearer"}', '{"sort_key": "name"}', '{"auth": "true"}'):
        assert redact.redact_text(plain) == plain


def test_a_credential_query_name_by_its_suffix() -> None:
    value = _b64(20)
    for name in ("refresh_token", "db_password", "x-api-key", "client-secret"):
        assert redact.redact_text(f"https://a.example/?{name}={value}&page=2") == \
            f"https://a.example/?{name}={R}&page=2", name


def test_an_api_key_header() -> None:
    value = _b64(20)
    assert redact.redact_text(f'curl -H "x-api-key: {value}" https://a.example') == \
        f'curl -H "x-api-key: {R}" https://a.example'


# redact_outgoing (audit R5): what pane text bound for a chat app keeps and loses.
# Everyday report text must reach the chat as written; secret shapes never do.

_OUTGOING_KEPT = [
    "rc=0", "rc=1", "load1=40", "pending=1 resuming=1", "stage=done", "model=fable", "status=ok",
    "PATH=/usr/bin:/bin", "HOME=/Users/x", "NODE_ENV=production", "CSC_IDENTITY_AUTO_DISCOVERY=false",
    "commit " + hashlib.sha1(b"r5").hexdigest(), "sha " + hashlib.sha1(b"r5").hexdigest()[:9],
    "sha256:6bf00411" + hashlib.sha256(b"r5").hexdigest()[8:],
    "pane b4286bd4-9595-447d-8eec-68616a090d79",
    "receipt uc_" + _b64(22), "msg_key host:mcp:" + hashlib.sha1(b"key").hexdigest()[:16],
    "https://example.com/a?version=0.2.59&lang=zh-TW", "https://youtu.be/dQw4w9WgXcQ",
    "https://github.com/Navide-dev/Navide/actions/runs/50911399859",
    "const key = value", '"removed": sorted(removed)', "widgetGrantRemoved: 1",
    "這裡的金鑰=使用者自己貼的那一把，不會上傳", "token：等使用者登入後才會產生", "請把 API 金鑰=放在鑰匙圈",
]


def test_outgoing_keeps_everyday_report_text() -> None:
    for text in _OUTGOING_KEPT:
        assert redact.redact_outgoing(text) == text, text


def test_outgoing_masks_every_secret_shape() -> None:
    tail = _b64(32, 5)
    secrets = {
        "gh": "gh" + "p_" + tail[:36], "sk": "s" + "k-" + tail, "aws": "AKIA" + tail[:16].upper(),
        "jwt": "ey" + "J" + tail[:20] + ".ey" + tail[:24] + "." + tail[8:30],
        "bearer": tail + tail[:8], "url": "pw" + tail[:10],
    }
    lines = {
        "gh": f"token {secrets['gh']}", "sk": f"OPENAI_API_KEY={secrets['sk']}", "aws": f"aws {secrets['aws']}",
        "jwt": f"jwt {secrets['jwt']}", "bearer": f"Authorization: Bearer {secrets['bearer']}",
        "url": f"remote https://user:{secrets['url']}@example.test/repo.git",
    }
    for name, line in lines.items():
        out = redact.redact_outgoing(line)
        assert secrets[name] not in out and R in out, (name, out)


def test_outgoing_keeps_named_values_that_are_certainly_no_secret() -> None:
    """Guard's name=value shape is narrowed on the chat path only: a pwd path, a
    token count, a shell variable, words, and ok/none/null/true/false."""
    var = "$" + "GH_" + "TOKEN"
    for text in ["pwd: /Users/x/worktrees", "pwd=/tmp/x", "pwd: ~/x", "input_token: 1200", "token: 3 個",
                 "password: 已更新", "access_key=none", "token=ok", "TOKEN=NULL", f"--token {var}"]:
        assert redact.redact_outgoing(text) == text, text


def test_outgoing_still_masks_every_other_named_value() -> None:
    short = "hun" + "ter2"
    digits = "".join(str((i * 7 + 3) % 10) for i in range(6))
    cases = {
        f"password={short}": short, f"password: {digits}": digits, f"secret=abc{digits[:3]}": "abc" + digits[:3],
        f"token={short[:3]}def": short[:3] + "def", f"pwd={short}": short, f"api_key={short[:5]}": short[:5],
        "secret: 3 findings": "3", f"secret_token: {digits}": digits, f"api_key={digits}": digits,
        f"access_key: {digits}": digits, "xpwd: /tmp/x": "/tmp/x", "password=/etc/x": "/etc/x",
        f"--password {short}": short, f"password={short}已更新": short,
    }
    for text, value in cases.items():
        out = redact.redact_outgoing(text)
        assert R in out and value not in out.replace(R, ""), (text, out)


def test_guard_itself_still_masks_what_the_chat_path_keeps() -> None:
    from agent_team_backend.guard.engine import redact as guard_redact

    assert guard_redact("pwd: /tmp/x") == "pwd: <redacted>"
    assert guard_redact("token=ok") == "token=<redacted>"


def test_outgoing_reads_full_width_separators_as_half_width() -> None:
    short = "hun" + "ter2"
    for text, value in {
        f"password：{short}": short, f"密碼 password：{short}": short, "token＝abc" + "def": "abc" + "def",
        f"password ＝ {short}": short, f"Authorization：Basic {short}": short,
    }.items():
        assert redact.redact_outgoing(text) == text.replace(value, R), text


def test_outgoing_keeps_full_width_prose_as_written() -> None:
    for text in ["token：等使用者登入後再試", "password：已更新", "pwd：/tmp/x", "input_token：1200", "token＝ok",
                 "結論：測試通過", "時間：13:20", "分支：fix/a，結束碼：rc＝0", "網址：https://example.com/a?b=1"]:
        assert redact.redact_outgoing(text) == text, text
    # Around a masked value, the full-width characters stay too.
    value = "hun" + "ter2"
    assert redact.redact_outgoing(f"結論：好。password：{value} 時間：13:20") == f"結論：好。password：{R} 時間：13:20"


def test_a_masked_value_is_masked_whole_and_a_kept_one_ends_at_cjk_punctuation() -> None:
    v = "hun" + "ter2"
    for sep in (":", "："):
        for text, want in {
            f"token{sep}1200，正常": f"token{sep}1200，正常",
            f"input_token{sep}1200，output_token{sep}300": f"input_token{sep}1200，output_token{sep}300",
            f"token{sep}abc，password{sep}已更新": f"token{sep}{R}",
            f"password{sep}{v}。": f"password{sep}{R}",
            f"password{sep}{v}，已更新": f"password{sep}{R}",
            f"（password{sep}{v}）": f"（password{sep}{R}",
            f"token{sep}1200，password{sep}{v}": f"token{sep}1200，password{sep}{R}",
            f"token{sep}等使用者登入Navide後再試": f"token{sep}{R}",
            # The key is what the punctuation opens, or what the words lead up to.
            f"password{sep}「{v}」": f"password{sep}{R}",
            f"password{sep}改成「{v}」": f"password{sep}{R}",
            # A password that holds such a mark is masked whole.
            f"password{sep}ab，cd12": f"password{sep}{R}",
        }.items():
            assert redact.redact_outgoing(text) == want, text


def test_a_named_value_is_kept_only_when_nothing_like_a_key_follows_it() -> None:
    v = "hun" + "ter2"
    var = "$" + "GH_" + "TOKEN"
    for sep, eq in ((":", "="), ("：", "＝")):
        for text in [f"password{sep}已更新。", f"password{sep}已更新，結束碼 rc=0", f"token{sep}ok，正常",
                     f"pwd{sep}/tmp/x，正常", f"token{sep}{var}。",
                     f"password{sep}none，token{sep}ok，input_token{sep}3"]:
            assert redact.redact_outgoing(text) == text, text
        for text, want in {
            f"password{sep}none，改成{v}": f"password{sep}{R}",
            f"token{sep}1200，abc123": f"token{sep}{R}",
            f"token{sep}ok，rc{eq}0": f"token{sep}{R}",
            f"password{sep}已更新，rc=0": f"password{sep}{R}",
            f"pwd{sep}/tmp/x，改成{v}": f"pwd{sep}{R}",
            f"token{sep}{var}，改成{v}": f"token{sep}{R}",
            f"password{sep}none，改成\"{v}\" 好": f"password{sep}{R} 好",
            f"password{sep}none，改成{v}，token{sep}1200": f"password{sep}{R}",
            f"password{sep}none，改成{v}token{sep}1200": f"password{sep}{R}",
            f"password{sep}none，token{sep}{v}": f"password{sep}none，token{sep}{R}",
        }.items():
            assert redact.redact_outgoing(text) == want, text


def test_a_comma_or_semicolon_ends_a_kept_value_only() -> None:
    v = "hun" + "ter2"
    for sep in (":", "："):
        for text in [f"input_token{sep} 1200, output_token{sep} 300", f"input_token{sep}1200,output_token{sep}300",
                     f"input_token{sep}1200;output_token{sep}300", f"token{sep} ok; rc=0"]:
            assert redact.redact_outgoing(text) == text, text
        for text, want in {
            f"password{sep} ab,cd12": f"password{sep} {R}",
            f"password{sep} ab;cd12 好": f"password{sep} {R} 好",
            f"password{sep} {v}, rc=0": f"password{sep} {R} rc=0",
            f"password{sep} {v},!@#": f"password{sep} {R}",
            f"password{sep}ab,token{sep}1200": f"password{sep}{R}",
            f"token{sep}1200,{v}": f"token{sep}{R}",
            f"token{sep}1200,password{sep}{v}": f"token{sep}1200,password{sep}{R}",
            f"password{sep}ab，cd12，token{sep}1200": f"password{sep}{R}",
        }.items():
            assert redact.redact_outgoing(text) == want, text


def test_url_parameters_after_a_named_value() -> None:
    assert redact.redact_outgoing("https://a.example/?token=ok&lang=zh") == f"https://a.example/?token={R}"
    # A masked value ends where Guard ends it, so the parameters after it stay.
    assert redact.redact_outgoing("https://a.example/?api_key=abc&lang=zh") == \
        f"https://a.example/?api_key={R}&lang=zh"
