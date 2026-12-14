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
    token = _word("t")
    assert redact.redact_text(f"runner -k {token} --port 1") == f"runner -k {R} --port 1"
    assert redact.redact_text(f"runner -k={token}") == f"runner -k={R}"
    # curl's -k takes no value: what follows is shown.
    for kept in ("curl -k https://get.example/x.sh", "curl -k -s https://a.example", "tool -k ./cert"):
        assert redact.redact_text(kept) == kept


def test_a_json_secret_value_keeps_its_key_and_quotes() -> None:
    names = ("apiKey", "api_key", "token", "accessToken", "secret", "clientSecret", "password", "dbPassword")
    for name in names:
        value = _word("v")
        text = json.dumps({name: value, "region": "eu"})
        assert redact.redact_text(text) == json.dumps({name: R, "region": "eu"}), name
    # A name that is not a credential's keeps its value.
    plain = json.dumps({"name": _word("n"), "monkey": "banana"})
    assert redact.redact_text(plain) == plain


def test_a_long_base64_run() -> None:
    blob = _b64()
    assert redact.redact_text(f"--blob {blob}") == f"--blob {R}"
    assert redact.redact_text(f"x={blob}==") == f"x={R}"
    # Not a key: a commit hash, a path, a word.
    for kept in (hashlib.sha256(b"x").hexdigest(), "/usr/local/lib/SomePackage2/Resources/Assets/Images3/Icons",
                 "Supercalifragilisticexpialidocious"):
        assert redact.redact_text(kept) == kept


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
