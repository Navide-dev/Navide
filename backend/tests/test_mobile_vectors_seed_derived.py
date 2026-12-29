"""The three mobile test-vector files are exempt from the secret scan (by exact
name in .gitleaks.toml) on one condition: every private or secret-shaped
value in them is derived from a stated seed label. This checks that from the
files alone, independently of the generators, so CI enforces it."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VECTORS = Path(__file__).resolve().parents[2] / "apps" / "docs" / "mobile" / "vectors"
E2E_FILES = {
    name: json.loads((VECTORS / name).read_text(encoding="utf-8"))
    for name in ("mobile-e2e-v1.json", "mobile-e2e-settings-v1.json")
}
MASK = json.loads((VECTORS / "mobile-mask-v1.json").read_text(encoding="utf-8"))

#: Recipient names in the e2e cases -> the key holding its public E2E key.
RECIPIENT_PUB = {
    "phone": "phoneEncPub",
    "phone2": "phone2EncPub",
    "desktop": "desktopEncPub",
    "desktop-prev": "desktopPrevEncPub",
}
#: Long hex values that are hashes of public data, not secrets.
PUBLIC_HASH_FIELDS = {"ctSha256"}


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _seed(keys: dict[str, Any], label: str) -> bytes:
    return hashlib.sha256((keys["labelPrefix"] + label).encode("utf-8")).digest()


def _x25519_seed(keys: dict[str, Any], label: str) -> bytes:
    raw = bytearray(_seed(keys, label))
    raw[0] &= 248
    raw[31] &= 127
    raw[31] |= 64
    return bytes(raw)


def _walk(node: Any, path: str, parent: dict[str, Any] | None = None):
    """Yield (path, key, value, the dict holding it) for every leaf."""
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, (dict, list)):
                yield from _walk(value, f"{path}.{key}", node)
            else:
                yield f"{path}.{key}", key, value, node
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _walk(value, f"{path}[{i}]", parent)


@pytest.fixture(params=list(E2E_FILES))
def e2e_file(request) -> dict[str, Any]:
    return E2E_FILES[request.param]


def test_every_key_in_the_e2e_file_comes_from_its_seed_label(e2e_file) -> None:
    keys = e2e_file["keys"]
    checked = 0
    for field, value in keys.items():
        if field.endswith("SeedHex"):
            assert value == _seed(keys, keys[field[: -len("Hex")] + "Label"]).hex(), field
            checked += 1
        elif field.endswith("EncPrivHex"):
            assert value == _x25519_seed(keys, keys[field[: -len("PrivHex")] + "SeedLabel"]).hex(), field
            pub = X25519PrivateKey.from_private_bytes(bytes.fromhex(value)).public_key().public_bytes_raw()
            assert keys[field[: -len("PrivHex")] + "Pub"] == _b64u(pub), field
            checked += 1
        else:
            assert not re.search(r"(Hex|Seed|Priv|Secret|Key)$", field) or field.endswith("Pub"), (
                f"keys.{field}: a private-looking field with no derivation rule"
            )
    assert checked == 7


def _sealed_cases(e2e_file: dict[str, Any]) -> list[dict[str, Any]]:
    """Every sealed copy, top-level or nested (a prompt's per-phone copies)."""
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "ephPrivHex" in node:
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(e2e_file["cases"])
    return found


def test_every_one_time_key_and_its_trace_come_from_seed_labels(e2e_file) -> None:
    keys = e2e_file["keys"]
    cases = _sealed_cases(e2e_file)
    assert cases
    for case in cases:
        name = case["ephSeedLabel"]
        eph = _x25519_seed(keys, case["ephSeedLabel"])
        assert case["ephPrivHex"] == eph.hex(), name
        assert case["nonceB64u"] == _b64u(_seed(keys, case["nonceSeedLabel"])[:12]), name
        trace = case["expect"]
        recipient = _unb64u(keys[RECIPIENT_PUB[case["recipient"]]])
        private = X25519PrivateKey.from_private_bytes(eph)
        shared = private.exchange(X25519PublicKey.from_public_bytes(recipient))
        salt = private.public_key().public_bytes_raw() + recipient
        key = HKDF(hashes.SHA256(), 32, salt, trace["info"].encode("utf-8")).derive(shared)
        assert (trace["sharedHex"], trace["saltHex"], trace["keyHex"]) == (shared.hex(), salt.hex(), key.hex()), name


def test_no_other_secret_shaped_value_in_the_e2e_file(e2e_file) -> None:
    allowed = {"ephPrivHex", "sharedHex", "saltHex", "keyHex"} | PUBLIC_HASH_FIELDS
    sealed = {id(c) for c in _sealed_cases(e2e_file)} | {id(c["expect"]) for c in _sealed_cases(e2e_file)}
    for path, key, value, holder in _walk(e2e_file["cases"], "cases"):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{32,}", value):
            continue
        if len(set(value)) == 1:  # filler such as "aaaa…" that only sets a size
            continue
        assert key in allowed and (key in PUBLIC_HASH_FIELDS or id(holder) in sealed), (
            f"{path}: a long hex value with no derivation rule"
        )
    for path, key, value, _holder in _walk(e2e_file.get("serverChecks", []), "serverChecks"):
        assert not (isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{32,}", value) and len(set(value)) > 1), path


def _stream(label: str, alphabet: str, chars: int) -> str:
    prefix = MASK["fillRule"]["labelPrefix"]
    out = ""
    counter = 0
    while len(out) < chars:
        block = hashlib.sha256(f"{prefix}{label}/{counter}".encode()).digest()
        counter += 1
        text = _b64u(block)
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
        else:
            assert alphabet == "b64url", alphabet
        out += text
    return out[:chars]


def test_every_token_in_the_mask_file_comes_from_its_seed_label() -> None:
    filled = 0
    for case in MASK["cases"] + MASK["cutCases"]:
        if "fills" in case:
            text = case["template"]
            for name, spec in case["fills"].items():
                text = text.replace("{" + name + "}", _stream(spec["seedLabel"], spec["alphabet"], spec["chars"]))
            assert text == case["input"], case["name"]
            filled += 1
        else:
            # Not filled from a seed: then nothing in it may look like a token
            # (16 or more letters and digits in a row, both present).
            for run in re.findall(r"[A-Za-z0-9]{16,}", case["input"]):
                assert not (re.search(r"[0-9]", run) and re.search(r"[A-Za-z]", run)), case["name"]
    assert filled > 30
