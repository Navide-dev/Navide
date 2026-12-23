"""Generate apps/docs/mobile/vectors/mobile-mask-v1.json (plan 0-2-59_56ea32, 7.4).

The cases the desktop's mobile_mask and the relay's maskSecrets must agree on,
character for character. Every token-shaped value is filled in from a seed
label (SHA-256 of "navide/mobile-mask/v1/test-vector/<label>"), never typed
out, and the script fails on a case whose input is not its template filled in
that way: the vectors directory is exempt from the secret scan on that
condition.

Usage::

    uv --project backend run python backend/scripts/gen_mobile_mask_vectors.py          # write
    uv --project backend run python backend/scripts/gen_mobile_mask_vectors.py --check  # compare
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from agent_team_backend import mobile_mask

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "apps" / "docs" / "mobile" / "vectors" / "mobile-mask-v1.json"
LABEL_PREFIX = "navide/mobile-mask/v1/test-vector/"

#: Alphabets a fill draws from, each a deterministic stream from its label.
ALPHABETS = ("b64url", "alnum", "upper", "lower", "digits", "hex")


def stream(label: str, alphabet: str, chars: int) -> str:
    out = ""
    counter = 0
    while len(out) < chars:
        block = hashlib.sha256(f"{LABEL_PREFIX}{label}/{counter}".encode()).digest()
        counter += 1
        text = base64.urlsafe_b64encode(block).decode().rstrip("=")
        if alphabet == "alnum":
            text = re.sub(r"[^A-Za-z0-9]", "", text)
        elif alphabet == "upper":
            text = block.hex().upper()
        elif alphabet == "lower":
            text = re.sub(r"[^a-z]", "", text)
        elif alphabet == "hex":
            text = block.hex()
        elif alphabet == "digits":
            text = re.sub(r"[^0-9]", "", block.hex())
        out += text
    return out[:chars]


def fill(template: str, fills: dict[str, dict[str, Any]]) -> str:
    out = template
    for name, spec in fills.items():
        out = out.replace("{" + name + "}", stream(spec["seedLabel"], spec["alphabet"], spec["chars"]))
    return out


def f(label: str, chars: int, alphabet: str = "b64url") -> dict[str, Any]:
    assert alphabet in ALPHABETS
    return {"seedLabel": label, "alphabet": alphabet, "chars": chars}


# (name, template, fills, masked?)
CASES: list[tuple[str, str, dict[str, dict[str, Any]], bool]] = [
    # 1 PEM private key
    ("pem-full", "before\n-----BEGIN PRIVATE KEY-----\n{k}\n-----END PRIVATE KEY-----\nafter", {"k": f("pem", 64)}, True),
    ("pem-rsa", "-----BEGIN RSA PRIVATE KEY-----\n{k}\n-----END RSA PRIVATE KEY-----", {"k": f("pem-rsa", 64)}, True),
    ("pem-no-end", "key:\n-----BEGIN OPENSSH PRIVATE KEY-----\n{k}\nstill going", {"k": f("pem-open", 64)}, True),
    ("pem-public", "-----BEGIN PUBLIC KEY-----\n{k}\n-----END PUBLIC KEY-----", {"k": f("pem-pub", 30, "lower")}, False),
    # 2 sk-
    ("sk-ant", "use sk-ant-{t} here", {"t": f("sk-ant", 24)}, True),
    ("sk-proj", "sk-proj-{t}", {"t": f("sk-proj", 20)}, True),
    ("sk-short", "sk-{t}", {"t": f("sk-short", 15, "lower")}, False),
    # 3 GitHub tokens
    ("ghp", "token ghp_{t}", {"t": f("ghp", 24, "alnum")}, True),
    ("ghs-short", "ghs_{t}", {"t": f("ghs", 19, "lower")}, False),
    # 4 github_pat_
    ("github-pat", "github_pat_{t}", {"t": f("ghpat", 30, "alnum")}, True),
    ("github-pat-short", "github_pat_{t}", {"t": f("ghpat-s", 10, "lower")}, False),
    # 5 glpat-
    ("glpat", "glpat-{t}", {"t": f("glpat", 18, "alnum")}, True),  # under the 20 a GitHub scanner flags
    ("glpat-short", "glpat-{t}", {"t": f("glpat-s", 15, "lower")}, False),
    # 6 Slack
    ("xoxb", "xoxb-{t}", {"t": f("xoxb", 24, "alnum")}, True),
    ("xoxz", "xoxz-{t}", {"t": f("xoxz", 24, "lower")}, False),
    # 7 AWS access key id
    ("akia", "id AKIA{t} ok", {"t": f("akia", 16, "upper")}, True),
    ("akia-17", "AKIA{t}", {"t": f("akia-17", 17, "upper")}, False),
    # 8 Google API key
    ("aiza", "AIza{t}", {"t": f("aiza", 35)}, True),
    ("aiza-short", "AIza{t}", {"t": f("aiza-s", 34, "lower")}, False),
    # 9 JWT
    ("jwt", "eyJ{a}.{b}.{c}", {"a": f("jwt-a", 12, "alnum"), "b": f("jwt-b", 12, "alnum"), "c": f("jwt-c", 12, "alnum")}, True),
    ("jwt-short", "eyJ{a}.{b}", {"a": f("jwt-sa", 6, "lower"), "b": f("jwt-sb", 6, "lower")}, False),
    # 10 Navide tokens
    ("nvm", "nvm_{t}", {"t": f("nvm", 24, "alnum")}, True),
    ("nvs", "nvs_{t}", {"t": f("nvs", 20, "alnum")}, True),
    ("nvx", "nvx_{t}", {"t": f("nvx", 24, "lower")}, False),
    # 11 Bearer / Basic
    ("bearer", "Authorization: Bearer {t}", {"t": f("bearer", 24, "alnum")}, True),
    ("basic-lower-spaces", "basic   {t} end", {"t": f("basic", 16, "alnum")}, True),
    ("bearer-short", "Bearer {t}", {"t": f("bearer-s", 11, "lower")}, False),
    # 12 key = value
    ("api-key-eq", "api_key = {t}", {"t": f("apikey", 16, "alnum")}, True),
    ("password-quoted", 'password: "{t}"', {"t": f("pw", 12, "alnum")}, True),
    ("pwd-emoji-four-units", "pwd=😀😀", {}, True),
    ("pwd-emoji-two-units", "pwd=😀 end", {}, False),
    ("token-already-masked", "token=••••••", {}, False),
    ("token-too-short", "token: abc", {}, False),
    ("token-word-only", "the token is fine", {}, False),
    # 13 long opaque strings
    ("opaque-hash", "commit {t}", {"t": f("hash", 64, "hex")}, True),
    ("opaque-mixed", "id {t}", {"t": f("opaque", 44, "alnum")}, True),
    ("opaque-letters-only", "{t}", {"t": f("letters", 44, "lower")}, False),
    ("file-path", "/Users/someone/projects/navide/backend/agent_team_backend/mobile_e2e_vectors_2026.py", {}, False),
    # Mixed
    ("cjk-around", "金鑰是sk-ant-{t}請勿外流", {"t": f("cjk", 24)}, True),
    ("two-keys", "first ghp_{a} then xoxb-{b} done", {"a": f("two-a", 24, "alnum"), "b": f("two-b", 16, "alnum")}, True),
    ("mask-is-plain", "••••••", {}, False),
    ("empty", "", {}, False),
]


# (name, template, fills, unit, limit): mask first, then cut (never inside a mask).
CUT_CASES: list[tuple[str, str, dict[str, dict[str, Any]], str, int]] = [
    ("cut-inside-mask-utf16", "see sk-ant-{t} now", {"t": f("cut-a", 24)}, "utf16", 8),
    ("cut-after-mask-utf16", "see sk-ant-{t} now", {"t": f("cut-b", 24)}, "utf16", 12),
    ("cut-would-split-key-utf16", "head ghp_{t} tail", {"t": f("cut-c", 30, "alnum")}, "utf16", 12),
    ("cut-inside-mask-utf8", "金鑰 sk-ant-{t} 結束", {"t": f("cut-d", 24)}, "utf8", 16),
    ("cut-not-needed", "short ghp_{t}", {"t": f("cut-e", 24, "alnum")}, "utf16", 200),
    ("cut-plain-emoji-utf16", "😀😀😀😀😀", {}, "utf16", 5),
]


def build() -> dict[str, Any]:
    cases = []
    for name, template, fills, masked in CASES:
        text = fill(template, fills)
        out = mobile_mask.mask_secrets(text)
        if (out != text) != masked:
            raise SystemExit(f"mask case {name}: expected masked={masked}, got {out!r}")
        entry: dict[str, Any] = {"name": name}
        if fills:
            entry["template"] = template
            entry["fills"] = fills
        entry["input"] = text
        entry["output"] = out
        cases.append(entry)
    cut_cases = []
    for name, template, fills, unit, limit in CUT_CASES:
        text = fill(template, fills)
        cut = mobile_mask.mask_and_cut_utf16 if unit == "utf16" else mobile_mask.mask_and_cut_utf8
        out = cut(text, limit)
        if "•" in out.replace(mobile_mask.MASK, ""):
            raise SystemExit(f"cut case {name} split a mask: {out!r}")
        entry = {"name": name}
        if fills:
            entry["template"] = template
            entry["fills"] = fills
        entry.update(input=text, unit=unit, limit=limit, output=out)
        cut_cases.append(entry)
    return {
        "version": 1,
        "mask": mobile_mask.MASK,
        "ellipsis": mobile_mask.ELLIPSIS,
        "cutRule": "mask first, then cut to limit (utf16: UTF-16 code units; utf8: UTF-8 bytes) including the "
                   "ellipsis appended when cut; a cut that would land inside a mask moves back to the mask's start",
        "note": "測試專用：每個像金鑰的值都由 seedLabel 推導，非真實金鑰（Every token-shaped value is derived "
                "from its seedLabel; none is real). Spec: .agent-team/plans/0-2-59_56ea32.html 7.4. Generated by "
                "backend/scripts/gen_mobile_mask_vectors.py; do not edit by hand.",
        "fillRule": {
            "labelPrefix": LABEL_PREFIX,
            "stream": "concatenate, for counter = 0, 1, ...: block = SHA-256(labelPrefix + seedLabel + '/' + counter); "
                      "b64url: unpadded base64url(block); alnum: that without '-' and '_'; lower: only a-z of it; "
                      "upper: uppercase hex(block); hex: hex(block); digits: only 0-9 of hex(block); take the first chars characters",
        },
        "cases": cases,
        "cutCases": cut_cases,
    }


def assert_seed_derived(data: dict[str, Any]) -> None:
    """A case with fills must be its template filled in; a case without fills
    must not look like a credential at all once masking is disregarded (its
    masked output, if any, comes from structure such as "pwd=", not a value)."""
    for case in data["cases"] + data["cutCases"]:
        if "fills" in case:
            if fill(case["template"], case["fills"]) != case["input"]:
                raise SystemExit(f"mask case {case['name']}: input is not its template filled from seed labels")
        elif re.search(r"[A-Za-z0-9_-]{16,}", case["input"]) and case["name"] != "file-path":
            raise SystemExit(f"mask case {case['name']}: a token-shaped value must come from a seed label")


def render() -> str:
    data = build()
    assert_seed_derived(data)
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = render()
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT} is out of date; run {Path(__file__).name}", file=sys.stderr)
            return 1
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(text.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
